import json
from uuid import uuid4

import pytest
from test_int10a_query_understanding import (
    FakeClient,
    literal,
    objective,
    ready,
    reference,
    request,
)

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.modules.query_understanding import business_evaluation as ev
from soc_graphrag.modules.query_understanding.models import TimeWindow
from soc_graphrag.modules.query_understanding.prompts import SYSTEM
from soc_graphrag.modules.query_understanding.service import QueryUnderstandingService

RESOURCES = PROJECT_ROOT / "resources/query_understanding"


@pytest.fixture(scope="module")
def cases():
    corpus = ev.load_corpus(RESOURCES / "soc_business_evaluation_v2.json")
    return {case.case_id: case for case in corpus.cases}


def test_prompt_contract_and_independent_examples(cases):
    assert "Time is optional for Event objectives" in SYSTEM
    assert "search across the authorized data" in SYSTEM
    assert "A searchable seed set does not need analyst-provided Event IDs" in SYSTEM
    assert "Ask for SEED_REQUIRED when a particular referenced Event" in SYSTEM
    assert "ask for SCOPE_REQUIRED" in SYSTEM
    assert "Synthetic examples:" in SYSTEM and "198.51.100.31" in SYSTEM
    technical = json.loads((RESOURCES / "evaluation.json").read_bytes())["cases"]
    questions = [c["question"] for c in technical] + [
        case.request.question for case in cases.values()
    ]
    assert all(question.casefold() not in SYSTEM.casefold() for question in questions)
    assert all(
        case.case_id not in SYSTEM and case.required_semantics not in SYSTEM
        for case in cases.values()
    )


@pytest.mark.parametrize("bounded", [False, True])
def test_dns_count_respects_missing_or_one_sided_trusted_bounds(bounded):
    sid = uuid4()
    query = request(
        "How many resolver requests mentioned 203.0.113.12?", selected_source_id=sid
    )
    if bounded:
        query = query.model_copy(
            update={"time": TimeWindow(start_ms=1_700_000_000_000)}
        )
    client = FakeClient(
        ready(
            objective(
                fields={"source_event_type": "dns"},
                subjects=[literal("203.0.113.12", "IP")],
                expected="COUNT",
            ),
            intent="COUNT",
        )
    )
    result = QueryUnderstandingService(client).understand(query)
    assert result.status == "READY"
    assert result.objectives[0].constraints.end_ms is None
    assert result.objectives[0].constraints.start_ms == (
        query.time.start_ms if bounded else None
    )
    assert result.objectives[0].constraints.source_id == sid
    _, text, _ = client.calls[0]
    sent = json.loads(text)
    assert sent["trusted_bounds"] == (query.time.model_dump() if bounded else None)
    assert sent["selection"]["has_source"] and str(sid) not in text


def test_evidence_question_uses_a_searchable_seed_and_preserves_scope():
    scope = "synthetic-sensor-scope"
    query = request(
        "Which observations would justify matching the collected DNS activity to flow records?",
        allowed_scopes=(scope,),
        selected_scope=scope,
    )
    query = query.model_copy(update={"time": TimeWindow(start_ms=1000, end_ms=2000)})
    seed = objective("dns", fields={"source_event_type": "dns"})
    matching = objective(
        "grounds",
        fields={"correlation_rule": "EC.02"},
        depends=["dns"],
        subjects=[reference("dns")],
        expected="CORRELATIONS",
    )
    result = QueryUnderstandingService(FakeClient(ready(matching, seed))).understand(
        query
    )
    assert result.status == "READY" and result.execution_order == ("dns", "grounds")
    for item in result.objectives:
        c = item.constraints
        assert (c.scope, c.start_ms, c.end_ms) == (scope, 1000, 2000)
    correlation = result.objectives[0]
    assert correlation.subjects[0].result_type == "EVENTS"
    assert correlation.subjects[0].objective_id == "dns"


@pytest.mark.parametrize(
    ("question", "draft", "reason"),
    [
        (
            "Summarize resolver queries yesterday.",
            ready(objective(fields={"source_event_type": "dns"})),
            "TIME_REQUIRED",
        ),
        (
            "Show resolver queries that contain 203.0.113.12.",
            ready(
                objective(
                    fields={"source_event_type": "dns"},
                    subjects=[literal("203.0.113.12", "IP")],
                )
            ),
            "SCOPE_REQUIRED",
        ),
        (
            "What could link traffic to that particular resolver entry?",
            ready(
                objective(
                    fields={"correlation_rule": "EC.02"},
                    expected="CORRELATIONS",
                )
            ),
            "SEED_REQUIRED",
        ),
    ],
)
def test_validator_still_requires_missing_information(question, draft, reason):
    result = QueryUnderstandingService(FakeClient(draft)).understand(request(question))
    assert result.status == "NEEDS_CLARIFICATION" and result.reason == reason
    assert not result.objectives


@pytest.mark.parametrize(
    ("case_id", "old_reason"),
    [
        ("U04", "TIME_REQUIRED"),
        ("U07", "AMBIGUOUS_REQUEST"),
    ],
)
def test_smoke_outcomes_replayed_and_scored_without_gemini(cases, case_id, old_reason):
    case = cases[case_id]
    old_response = {
        "status": "NEEDS_CLARIFICATION",
        "intent": "UNKNOWN",
        "reason": old_reason,
        "objectives": [],
    }
    client = FakeClient(old_response, case.oracle.model_dump_json())
    service = QueryUnderstandingService(client)
    old_result = ev.evaluate(case, service.understand(case.request))
    assert (
        old_result["criteria"]["C01"] == "FAIL"
        and old_result["criteria"]["C02"] == "PASS"
    )
    assert old_result["error_family"] == "MODEL_ERROR"
    result = service.understand(case.request)
    assert result.status == "READY"
    assert ev.evaluate(case, result)["outcome"] == (
        "PENDING_REVIEW" if case.manual_review else "PASS"
    )
    for system, text, schema in client.calls:
        assert (
            system == SYSTEM and json.loads(text)["question"] == case.request.question
        )
        assert case.case_id not in system + text
        assert case.required_semantics not in system + text
        assert "oracle" not in schema["properties"]
