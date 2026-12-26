from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_int10f_graphrag_integration import Mock, answer, draft, pipeline
from test_int10f_graphrag_integration import case as case
from test_int10f_graphrag_integration import catalog as catalog
from test_int10f_graphrag_integration import engine as engine
from test_int10f_graphrag_integration import graph as graph
from test_int10f_graphrag_integration import service as service
from test_int10f_graphrag_integration import setup as setup
from test_int10f_graphrag_integration import valid_report as valid_report

from soc_graphrag.api.graphrag import runtime_factory, service_factory, workspace_result
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.llm import ErrorCode, LLMError
from soc_graphrag.main import create_app
from soc_graphrag.modules.graph_retrieval.assembler import EvidenceAssembler
from soc_graphrag.modules.graph_retrieval.retrieval import GetEvent
from soc_graphrag.modules.graphrag import GraphRAGRequest
from soc_graphrag.modules.response_generation.models import Finding

BASE = "/api/v1/graphrag"


def client_for(catalog, service, mock, *, allow=True, peer="127.0.0.1"):
    app = create_app(Settings(graphrag_allow_cloud=allow))
    app.state.infrastructure = SimpleNamespace(sqlite=None)

    @contextmanager
    def runtime(**options):
        yield SimpleNamespace(catalog=catalog[0])

    app.dependency_overrides[runtime_factory] = lambda: runtime
    app.dependency_overrides[service_factory] = lambda: (
        lambda _: pipeline(catalog, service, mock)
    )
    return TestClient(app, base_url="http://127.0.0.1:8000", client=(peer, 31000))


def request(**fields):
    return {
        "question": "Có bao nhiêu sự kiện?",
        "mode": "QUERY",
        "cloud_approved": True,
        **fields,
    }


@pytest.mark.parametrize(("allow", "approved"), [(False, True), (True, False)])
def test_cloud_needs_both_gates(catalog, service, allow, approved):
    mock = Mock()
    client = client_for(catalog, service, mock, allow=allow)
    result = client.post(BASE + "/query", json=request(cloud_approved=approved))
    assert (
        result.status_code == 403
        and result.json()["detail"] == "CLOUD_APPROVAL_REQUIRED"
    )
    assert mock.calls == []


def test_context_is_local_and_exposes_no_settings(catalog, service):
    mock = Mock()
    client = client_for(catalog, service, mock)
    result = client.get(BASE + "/context")
    assert result.headers["cache-control"] == "no-store"
    assert set(result.json()["provider"]) == {
        "name",
        "model",
        "configured",
        "cloud_allowed",
    }
    assert set(result.json()["modes"]) == {"QUERY", "INVESTIGATION"}
    assert (
        client.post(
            BASE + "/query", json=request(), headers={"origin": "https://example.test"}
        ).status_code
        == 403
    )
    assert (
        client_for(catalog, service, mock, peer="192.0.2.9")
        .get(BASE + "/context")
        .status_code
        == 403
    )
    assert mock.calls == []


@pytest.mark.parametrize(
    "extra", [{"source_ids": [str(uuid4())]}, {"scope": "unverified"}]
)
def test_denied_selector_is_rejected_before_provider(catalog, service, extra):
    mock = Mock()
    client = client_for(catalog, service, mock)
    assert client.post(BASE + "/query", json=request(**extra)).status_code == 403
    assert not mock.calls


def test_exact_count_and_workspace_has_no_raw_or_provider_request(
    catalog, service, graph
):
    mock = Mock(draft(count=True))
    client = client_for(catalog, service, mock)
    response = client.post(
        BASE + "/query",
        json=request(source_ids=[str(catalog[1].id)], scope=catalog[1].scopes[0]),
    )
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "COMPLETE"
    assert result["contract_version"] == "soc.graphrag.workspace.v2"
    assert "intent" not in result["interpretation"]
    assert result["response"]["coverage"][0]["exact_count"] == len(graph[4])
    assert result["stages"][0]["plan"]["steps"][0]["operation"] == "AggregateEvents"
    assert (
        result["response"]["citations"][0]["reference"]
        == result["evidence"][0]["reference"]
    )
    assert "request" not in result and "reasoning" not in result
    assert result["response"]["generation"]["llm_status"] == "NOT_RUN"
    assert str(len(graph[4])) in result["response"]["answer"]
    (presentation,) = result["response"]["objective_results"]
    assert presentation["criteria"]["filters"]["scope"] == catalog[1].scopes[0]
    assert len(mock.calls) == 1
    assert (
        result["metrics"]["llm_calls"] == 1 and result["metrics"]["gemini_calls"] == 0
    )


def test_default_authority_keeps_possible_scopes_without_guessing(catalog, service):
    mock = Mock(
        {
            "status": "NEEDS_CLARIFICATION",
            "reason": "TIME_REQUIRED",
            "objectives": [],
        }
    )
    client = client_for(catalog, service, mock)
    result = client.post(BASE + "/query", json=request()).json()
    assert result["status"] == "CLARIFICATION"
    assert result["response"]["status"] == "CLARIFICATION"
    assert result["response"]["retrieval_status"] == "BLOCKED"
    assert (
        result["response"]["answer"]
        == result["interpretation"]["clarification"]
        == "Specify the time bounds and timezone, or omit the time filter."
    )
    assert not result["evidence"] and not any(result["graph"].values())
    assert not result["response"]["citations"]
    assert result["context"]["allow_all_sources"] is True
    assert (
        result["context"]["selected_source_id"] is None
        and result["context"]["selected_scope"] is None
    )
    assert len(mock.calls) == 1


def test_generation_rate_limit_retains_retrieved_evidence(catalog, service):
    mock = Mock(draft(), LLMError(ErrorCode.RATE_LIMIT))
    client = client_for(catalog, service, mock)
    result = client.post(
        BASE + "/query",
        json=request(source_ids=[str(catalog[1].id)], scope=catalog[1].scopes[0]),
    ).json()
    assert result["response"]["status"] == "FALLBACK"
    assert result["response"]["generation"]["error"] == "RATE_LIMIT"
    assert result["graph"]["events"]
    (presentation,) = result["response"]["objective_results"]
    events = [fact for fact in presentation["facts"] if fact["kind"] == "events"]
    assert {row["record_id"] for row in events} == {
        row["props"]["record_id"] for row in result["graph"]["events"]
    }
    assert [row["record_time_ms"] for row in events] == sorted(
        row["record_time_ms"] for row in events
    )
    citations = {item["code"]: item["reference"] for item in result["response"]["citations"]}
    assert all(citations[row["citation"]]["key"] == row["record_id"] for row in events)
    assert len(mock.calls) == 2


@pytest.mark.parametrize(
    ("status", "response_status", "retrieval_status", "visible"),
    [
        ("FAILED", "GENERATED", "COMPLETE", False),
        ("BLOCKED", "GENERATED", "COMPLETE", False),
        ("PARTIAL", "BLOCKED", "PARTIAL", False),
        ("PARTIAL", "FALLBACK", "FAILED", False),
        ("PARTIAL", "FALLBACK", "BLOCKED", False),
        ("PARTIAL", "GENERATED", "PARTIAL", True),
    ],
)
def test_workspace_evidence_requires_usable_result_and_response(
    catalog, service, status, response_status, retrieval_status, visible
):
    result = pipeline(catalog, service, Mock(draft(), answer())).run(
        GraphRAGRequest(
            question="Có những sự kiện nào?",
            allowed_sources=(str(catalog[1].id),),
            allowed_scopes=(catalog[1].scopes[0],),
        )
    )
    stage = result.reasoning.stages[0]
    step = stage.execution.steps[0].model_copy(update={"diagnostics": ("STEP_NOTE",)})
    assert step.evidence
    response = result.response.model_copy(
        update={
            "status": response_status,
            "retrieval_status": retrieval_status,
            "limitations": ("RESPONSE_NOTE",),
            "findings": (Finding(text="Có sự kiện.", citations=("E1",)),),
        }
    )
    assert response.citations and response.findings and response.objective_results
    stage = stage.model_copy(
        update={
            "diagnostics": ("STAGE_NOTE",),
            "execution": stage.execution.model_copy(update={"steps": (step,)}),
        }
    )
    doc = workspace_result(
        result.model_copy(
            update={
                "status": status,
                "diagnostics": ("RUN_NOTE",),
                "response": response,
                "reasoning": result.reasoning.model_copy(update={"stages": (stage,)}),
            }
        )
    )

    assert doc["diagnostics"] == ("RUN_NOTE",)
    assert doc["stages"][0]["diagnostics"] == ("STAGE_NOTE",)
    assert doc["stages"][0]["steps"][0].diagnostics == ("STEP_NOTE",)
    assert doc["response"].limitations == ("RESPONSE_NOTE",)
    if visible:
        assert doc["response"] == response
        assert doc["stages"][0]["steps"][0].evidence == step.evidence
        assert doc["graph"]["events"]
        refs = [item["reference"] for item in doc["evidence"]]
        assert all(c.reference.model_dump() in refs for c in response.citations)
    else:
        assert not doc["evidence"] and not any(doc["graph"].values())
        assert not doc["stages"][0]["steps"][0].evidence
        assert not doc["response"].citations and not doc["response"].findings
        assert not doc["response"].objective_results
        assert "E1" not in doc["response"].answer


def test_evidence_projection_keeps_only_physical_edges_and_drops_payload(
    catalog, service, graph
):
    source = catalog[1]
    result = pipeline(catalog, service, Mock(draft(), answer())).run(
        GraphRAGRequest(
            question="Có những sự kiện nào?",
            allowed_sources=(str(source.id),),
            allowed_scopes=(source.scopes[0],),
        )
    )
    record_id = sorted(graph[4])[0]
    detail = service.retrieve(GetEvent(record_id))
    assembler = EvidenceAssembler()
    assembler.add(detail, "find")
    store = assembler.result()
    store.correlations["computed"] = {
        "seed_record_id": record_id,
        "matched_record_id": record_id,
        "physical_edge": False,
    }
    store.normalized[record_id] = {
        "record_id": record_id,
        "payload_json": "private fixture",
    }
    first = result.reasoning.stages[0]
    stage = first.model_copy(
        update={"execution": first.execution.model_copy(update={"evidence_set": store})}
    )
    mapped = workspace_result(
        result.model_copy(
            update={
                "reasoning": result.reasoning.model_copy(update={"stages": (stage,)}),
            }
        )
    )
    assert mapped["graph"]["relationships"] == detail.data["relationships"]
    assert "private fixture" not in repr(mapped)
    assert any(
        item["reference"]["kind"] == "correlations" for item in mapped["evidence"]
    )


def test_workspace_keeps_contradicting_reference_even_without_response_citation(
    catalog, service, graph, monkeypatch
):
    from soc_graphrag.modules.investigation.models import (
        Assessment,
        Condition,
        StageEvidenceRef,
    )

    result = pipeline(catalog, service, Mock(draft(), answer())).run(
        GraphRAGRequest(
            question="Có những sự kiện nào?",
            allowed_sources=(str(catalog[1].id),),
            allowed_scopes=(catalog[1].scopes[0],),
        )
    )
    first = result.response.citations[0].reference
    other = StageEvidenceRef(
        stage=1,
        kind="events",
        key=next(key for key in sorted(graph[4]) if key != first.key),
    )
    assessment = Assessment(
        hypothesis_id="hypothesis-1",
        activation_reason="OBSERVED",
        status="CONTRADICTED",
        retrieval_coverage="LIMITED",
        conditions=(
            Condition(
                requirement="LINKED_LATER_SUCCESS",
                expected=False,
                observed=True,
                met=False,
            ),
        ),
        supporting_evidence=(),
        contradicting_evidence=(other,),
        missing_evidence=(),
        limitations=(),
    )
    monkeypatch.setattr("soc_graphrag.api.graphrag.DISPLAY_LIMIT", 2)
    doc = workspace_result(
        result.model_copy(
            update={
                "response": result.response.model_copy(
                    update={
                        "assessments": (assessment,),
                        "citations": result.response.citations[:1],
                        "objective_results": (),
                    }
                ),
            }
        )
    )
    assert [item["reference"] for item in doc["evidence"]] == [
        first.model_dump(),
        other.model_dump(),
    ]


def test_workspace_keeps_all_presentation_citations_at_the_display_limit(
    catalog, service, monkeypatch
):
    result = pipeline(catalog, service, Mock(draft(), answer())).run(
        GraphRAGRequest(
            question="Có những sự kiện nào?",
            allowed_sources=(str(catalog[1].id),),
            allowed_scopes=(catalog[1].scopes[0],),
        )
    )
    monkeypatch.setattr("soc_graphrag.api.graphrag.DISPLAY_LIMIT", 1)
    doc = workspace_result(result)
    codes = {
        code for row in result.response.objective_results for code in row.citations
    }
    assert len(codes) > 1
    evidence = [item["reference"] for item in doc["evidence"]]
    citations = {
        citation.code: citation.reference for citation in result.response.citations
    }
    assert all(citations[code].model_dump() in evidence for code in codes)
