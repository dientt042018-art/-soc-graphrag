import json

import pytest
from test_int10e_response_generation import (
    Client,
    fixture,
    generate_response,
    response_context,
    service,
    with_execution,
)

from soc_graphrag.modules.graph_retrieval.models import (
    EvidenceRef,
    ExecutionStatus,
    InvestigationEvidenceSet,
)
from soc_graphrag.modules.graphrag.query_models import Output


def web_fixture(partial=False):
    reasoning = fixture("count")
    initial = reasoning.stages[0].execution.objectives[0]
    ids = [f"event-{i}" for i in range(72)]
    refs = tuple(EvidenceRef(kind="events", key=i) for i in ids)
    events = {
        event: {
            "props": {
                "source_event_type": "http_request",
                "http_method": "GET",
                "request_path": f"/docs/page-{i}?token=fixture-private",
                "request_target": "/not-for-provider?cookie=fixture-private",
                "record_time_ms": 1642723200000 + i * 1000,
                "response_code": 404 if i % 2 else 200,
            }
        }
        for i, event in enumerate(ids)
    }
    events[ids[1]]["props"]["request_path"] = "//example.invalid/unsafe"
    store = InvestigationEvidenceSet(
        events=events,
        provenance={
            event: {"raw_references": [{"raw_record_id": f"raw-{i}"}]}
            for i, event in enumerate(ids)
        },
    )
    status = ExecutionStatus.PARTIAL if partial else ExecutionStatus.COMPLETE
    objective = initial.model_copy(
        update={
            "status": status,
            "output": Output.EVENTS,
            "exact_count": None,
            "evidence": refs,
        }
    )
    return with_execution(
        reasoning.model_copy(update={"status": status}),
        status=status,
        objectives=(objective,),
        evidence_set=store,
    )


def reply(**changes):
    return json.dumps({"answer": "Có bằng chứng HTTP [E1]."} | changes)


def test_inline_citation_bound_is_enforced_locally():
    reasoning = web_fixture()
    context = response_context(reasoning)
    assert context.truncated and len(context.citations) == 48
    overflowing = " ".join(f"[E{n}]" for n in range(1, 18))
    client = Client(reply(answer=overflowing))
    response = generate_response(service(client), reasoning)
    diagnostic = response.generation.validation
    assert response.fallback_reason == "OUTPUT_LIMIT"
    assert (diagnostic.stage, diagnostic.issue, diagnostic.field) == (
        "limits",
        "TOO_MANY_CITATIONS",
        "answer",
    )
    assert diagnostic.limit == 16 and diagnostic.actual == 17
    schema = client.calls[0][2]["properties"]
    assert schema == {"answer": {"type": "string"}}
    # The same truncated input succeeds when the response conforms to the unchanged validator.
    assert generate_response(service(Client(reply())), reasoning).status == "GENERATED"
    assert len(client.calls) == 1


def test_gemini_sdk_passes_bounds_to_http_and_oversize_answer_still_fails_locally():
    import httpx
    from test_int10a_query_understanding import gemini

    def handler(request):
        document = json.loads(request.content)
        assert document["store"] is False
        assert document["response_format"]["schema"]["required"] == ["answer"]
        assert "/docs/page-0" not in document["input"]
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "text", "text": reply(answer="x" * 2401)}],
                    },
                ],
            },
        )

    response = generate_response(service(gemini(handler)), web_fixture())
    assert (
        response.status == "FALLBACK"
        and response.generation.validation.issue == "STRING_TOO_LONG"
    )


@pytest.mark.parametrize(
    ("output", "category", "issue", "field"),
    [
        ('{"broken":', "json", "MALFORMED_JSON", None),
        (
            "{}",
            "schema",
            "MISSING_FIELD",
            "answer",
        ),
        (reply(answer=1), "schema", "WRONG_TYPE", "answer"),
        (reply(answer="HTTP [E999]"), "citation", "UNKNOWN_CITATION", None),
        (reply(answer="H04"), "domain", "UNKNOWN_HYPOTHESIS", None),
        (reply(answer="x" * 2401), "schema", "STRING_TOO_LONG", "answer"),
        (
            '{"answer":"ok [E1]","fixture-private":"secret"}',
            "schema",
            "UNKNOWN_FIELD",
            "*",
        ),
    ],
)
def test_safe_diagnostic(output, category, issue, field):
    response = generate_response(service(Client(output)), web_fixture())
    detail = response.generation.validation
    assert (detail.stage, detail.issue, detail.field) == (category, issue, field)
    assert "fixture-private" not in detail.model_dump_json()


@pytest.mark.parametrize("partial", [True, False])
def test_backend_http_list_uses_distinct_events_and_local_citations_on_fallback(
    partial,
):
    client = Client(reply(answer="HTTP [E999]"))
    response = generate_response(
        service(client, max_input_bytes=2200), web_fixture(partial)
    )
    listing = response.http_activities
    assert response.status == "FALLBACK" and listing.observed_events == 72
    assert response.coverage[0].exact_count is None
    assert listing.rows[0].path == "/docs/page-0" and listing.rows[1].path is None
    assert listing.rows[0].method == "GET" and listing.rows[1].status_code == 404
    assert listing.rows[1].time_ms == 1642723201000 and len(listing.rows) == 20
    assert {row.citation for row in listing.rows} <= {
        c.code for c in response.citations
    }
    assert len({c.code for c in response.citations}) == len(response.citations)
    assert "fixture-private" not in response.model_dump_json()
    if client.calls:
        payload = json.dumps(client.calls[0][1])
        assert "/docs/page-0" not in payload and "fixture-private" not in payload
    assert ("chưa đầy đủ" in response.answer) == partial
