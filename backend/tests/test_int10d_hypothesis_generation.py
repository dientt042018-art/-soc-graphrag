import json
from uuid import uuid4

import httpx
import pytest
from test_int10a_query_understanding import gemini

from soc_graphrag.infrastructure.llm import (
    ErrorCode,
    LLMError,
    StructuredResponse,
    TokenUsage,
)
from soc_graphrag.modules.graph_retrieval.models import (
    BudgetUsage,
    EvidenceRef,
    ExecutionResult,
    InvestigationEvidenceSet,
    ObjectiveResult,
)
from soc_graphrag.modules.graphrag.query_models import (
    Constraints,
    LiteralSubject,
    Mode,
    Objective,
    QueryRequest,
    QueryResult,
    TrustedContext,
)
from soc_graphrag.modules.investigation.hypothesis_generation import (
    HypothesisGenerationService,
)
from soc_graphrag.modules.investigation.hypothesis_prompts import (
    SYSTEM_PROMPT,
    request_bytes,
)
from soc_graphrag.modules.investigation.models import (
    ReasoningResult,
    RetrievalStage,
    StageEvidenceRef,
)
from soc_graphrag.modules.investigation.playbooks import FACT_CATALOG
from soc_graphrag.modules.response_generation.context_builder import build_context

CHAIN = "INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW"
SUCCESS = "LINKED_LATER_SUCCESS"


def case(
    question="Điều tra chuỗi xác thực của tài khoản kiểm thử.",
    *,
    mode=Mode.INVESTIGATION,
):
    subject = LiteralSubject(
        kind="LITERAL", value_type="USERNAME", value="private-account-label"
    )
    objective = Objective(
        objective_id="internal-auth-anchor",
        subjects=(subject,),
        constraints=Constraints(source_event_type="user_auth"),
        expected_output="EVENTS",
    )
    request = QueryRequest(
        question=question,
        context=TrustedContext(
            mode=mode,
            environment_id=uuid4(),
            graph_target_id=uuid4(),
            allow_all_sources=True,
        ),
    )
    query = QueryResult(
        request=request, mode=mode, status="READY", objectives=(objective,)
    )
    rows = {
        f"internal-event-{i}": {
            "props": {
                "source_event_type": "user_auth",
                "status_id": 2,
                "record_time_ms": 1000 + i,
                "account_label": subject.value,
                "host_scope": "private-scope",
                "message": "password=private-secret",
                "source_id": "private-source",
            }
        }
        for i in (1, 2)
    }
    execution = ExecutionResult(
        status="COMPLETE",
        mode=mode,
        environment_id=str(request.context.environment_id),
        graph_target_id=str(request.context.graph_target_id),
        evidence_set=InvestigationEvidenceSet(
            events=rows
            | {
                "unrelated-event": {
                    "props": {"source_event_type": "flow", "protocol_num": 99}
                }
            },
            normalized={"internal-event-1": {"payload_json": "never-send-normalized"}},
        ),
        objectives=(
            ObjectiveResult(
                objective_id=objective.objective_id,
                step_id="initial",
                output="EVENTS",
                status="COMPLETE",
                evidence=tuple(EvidenceRef(kind="events", key=key) for key in rows)
                + (EvidenceRef(kind="normalized", key="internal-event-1"),),
            ),
            ObjectiveResult(
                objective_id="unrelated",
                step_id="unrelated",
                output="EVENTS",
                status="COMPLETE",
                evidence=(EvidenceRef(kind="events", key="unrelated-event"),),
            ),
        ),
        budget=BudgetUsage(tool_calls=1, max_tool_calls=5),
    )
    stage = RetrievalStage(number=1, execution=execution)
    return (
        ReasoningResult(
            catalog_version="1.0.0",
            query=query,
            subject=subject,
            status="COMPLETE",
            stages=(stage, stage.model_copy(update={"number": 2})),
        ),
        objective,
        subject,
    )


def draft(*facts, basis=("E1",)):
    return {
        "statement": "Có thể có một chuỗi xác thực thất bại cần kiểm chứng.",
        "basis_evidence": list(basis),
        "facts": [
            {"predicate": predicate, "expected": value} for predicate, value in facts
        ],
    }


class Mock:
    def __init__(self, output):
        self.output = output
        self.calls = []

    def generate(self, system, text, schema):
        self.calls.append((system, text, schema))
        if isinstance(self.output, LLMError):
            raise self.output
        return StructuredResponse(self.output, TokenUsage(100, 25, 125))


def service(mock, *, cloud_approved=True, **limits):
    return HypothesisGenerationService(
        mock, project=build_context, cloud_approved=cloud_approved, **limits
    )


def reply(*drafts):
    return json.dumps({"hypotheses": drafts})


def test_alternative_hypotheses_keep_bool_and_resolve_only_initial_aliases():
    mock = Mock(
        reply(
            draft((CHAIN, True), (SUCCESS, True), basis=("E2", "E1")),
            draft((CHAIN, True), (SUCCESS, False), basis=("E1", "E2")),
        )
    )
    reasoning, objective, subject = case()
    before = reasoning.model_dump_json()
    result = service(mock).generate(reasoning, objective, subject)
    assert result.status == "GENERATED"
    assert result.calls == len(mock.calls) == 1
    assert result.attempt.total_tokens == 125 and result.attempt.latency_ms >= 0
    first, second = result.hypotheses
    assert first.hypothesis_id != second.hypothesis_id
    assert all(
        h.hypothesis_id not in {"H01", "H02", "H03", "H04"} for h in result.hypotheses
    )
    assert (
        first.anchor_objective_id
        == second.anchor_objective_id
        == objective.objective_id
    )
    assert first.facts[-1].expected is True and second.facts[-1].expected is False
    assert first.basis_evidence == (
        StageEvidenceRef(stage=1, kind="events", key="internal-event-2"),
        StageEvidenceRef(stage=1, kind="events", key="internal-event-1"),
    )
    assert reasoning.model_dump_json() == before
    system, wire, schema = mock.calls[0]
    assert system == SYSTEM_PROMPT
    hypothesis_schema = schema["properties"]["hypotheses"]["items"]["properties"]
    assert "activation_reason" not in hypothesis_schema
    assert hypothesis_schema["basis_evidence"]["minItems"] == 1
    assert "REQUESTED" not in SYSTEM_PROMPT
    payload = json.loads(wire)
    assert payload["objective_context"] == {
        "question": reasoning.query.request.question,
        "expected_output": "EVENTS",
        "criteria": {"event_type": "user_auth"},
        "subject": {"type": "USERNAME"},
    }
    assert "explicitly_requested" not in wire
    assert set(payload["initial_evidence"]) == {"E1", "E2"}
    assert payload["coverage"]["retrieved_evidence"] == {"events": 2, "normalized": 1}
    assert payload["coverage"]["cloud_evidence"] == {"events": 2}
    assert payload["semantic_catalog"]["event_types"]["user_auth"]["meaning"]
    assert all(
        item["applicable_subjects"] == ["USERNAME"] for item in payload["fact_catalog"]
    )
    assert {
        key for key, (_, subjects, _) in FACT_CATALOG.items() if "USERNAME" in subjects
    } == set(
        schema["properties"]["hypotheses"]["items"]["properties"]["facts"]["items"][
            "properties"
        ]["predicate"]["enum"]
    )
    for private in (
        "internal-event",
        "unrelated-event",
        "internal-auth-anchor",
        "private-account-label",
        "private-scope",
        "private-secret",
        "private-source",
        "never-send-normalized",
        "private provider objective text",
    ):
        assert private not in wire


@pytest.mark.parametrize(
    ("output", "issue"),
    [
        (reply(draft(("UNKNOWN", True))), "INVALID_STRUCTURE"),
        (reply(draft((CHAIN, "true"))), "INVALID_STRUCTURE"),
        (
            reply(draft((CHAIN, True)) | {"activation_reason": "OBSERVED"}),
            "INVALID_STRUCTURE",
        ),
        (reply(draft()), "INVALID_STRUCTURE"),
        (reply(draft((CHAIN, True), basis=("E3",))), "UNKNOWN_BASIS"),
        (reply(draft((CHAIN, True), basis=("internal-event-1",))), "UNKNOWN_BASIS"),
        (reply(draft((CHAIN, True), basis=())), "MISSING_BASIS_EVIDENCE"),
        (reply(draft((CHAIN, True), (CHAIN, False))), "CONTRADICTORY_FACTS"),
        (reply(draft(("EC01_MATCHING_FLOW", True))), "INAPPLICABLE_FACT"),
        ('{"hypotheses":{}', "INVALID_STRUCTURE"),
        ('{"hypotheses":[],"hypotheses":[]}', "INVALID_STRUCTURE"),
    ],
)
def test_invalid_model_outputs_fail_closed_without_retry(output, issue):
    mock = Mock(output)
    result = service(mock).generate(*case())
    assert (result.status, result.diagnostic, result.hypotheses) == (
        "INVALID_OUTPUT",
        issue,
        (),
    )
    assert len(mock.calls) == result.calls == 1


def test_hypotheses_require_initial_evidence_and_empty_is_success():
    ungrounded = Mock(reply(draft((CHAIN, True), basis=())))
    result = service(ungrounded).generate(*case())
    assert (result.status, result.diagnostic, result.hypotheses) == (
        "INVALID_OUTPUT",
        "MISSING_BASIS_EVIDENCE",
        (),
    )
    assert len(ungrounded.calls) == 1
    empty = service(Mock(reply())).generate(*case())
    assert empty.status == "GENERATED" and empty.hypotheses == ()


def test_provider_failure_and_byte_limit_are_handled_without_retry():
    provider = Mock(LLMError(ErrorCode.TIMEOUT, TokenUsage(70)))
    result = service(provider).generate(*case())
    assert (result.status, result.diagnostic) == ("PROVIDER_ERROR", "TIMEOUT")
    assert result.attempt.input_tokens == 70 and len(provider.calls) == 1
    big = Mock(reply(draft((CHAIN, True))))
    output = service(big, max_output_bytes=5).generate(*case())
    assert (output.status, output.diagnostic) == ("INVALID_OUTPUT", "OUTPUT_LIMIT")
    assert len(big.calls) == 1


def test_no_call_when_approval_mode_anchor_or_question_is_invalid():
    mock = Mock(reply())
    reasoning, objective, subject = case()
    assert (
        service(mock, cloud_approved=False)
        .generate(reasoning, objective, subject)
        .diagnostic
        == "CLOUD_APPROVAL_REQUIRED"
    )
    assert (
        service(mock).generate(*case(mode=Mode.QUERY)).diagnostic
        == "INVESTIGATION_REQUIRED"
    )
    other = objective.model_copy(update={"objective_id": "unknown-anchor"})
    assert (
        service(mock).generate(reasoning, other, subject).diagnostic == "INVALID_ANCHOR"
    )
    assert (
        service(mock).generate(*case("Điều tra password=never-send-this")).diagnostic
        == "QUESTION_WITHHELD"
    )
    assert not mock.calls


def test_full_provider_budget_trims_rows_and_rejects_unsent_aliases():
    mock = Mock(reply())
    args = case()
    assert service(mock).generate(*args).status == "GENERATED"
    _, text, schema = mock.calls[0]
    original = json.loads(text)
    budget = request_bytes(text, schema) - 10
    limited = Mock(reply(draft((CHAIN, True), basis=("E2",))))
    output = service(limited, max_input_bytes=budget).generate(*args)
    assert output.status == "INVALID_OUTPUT" and output.diagnostic == "UNKNOWN_BASIS"
    _, trimmed, shape = limited.calls[0]
    assert request_bytes(trimmed, shape) <= budget
    smaller = json.loads(trimmed)
    assert (
        smaller["coverage"]["retrieved_evidence"]
        == original["coverage"]["retrieved_evidence"]
    )
    assert smaller["coverage"]["cloud_evidence"] == {"events": 1}
    assert smaller["coverage"]["context_truncated"]
    blocked = Mock(reply())
    result = service(blocked, max_input_bytes=len(text.encode("utf-8"))).generate(*args)
    assert (
        result.status == "BLOCKED"
        and result.diagnostic == "INPUT_LIMIT"
        and not blocked.calls
    )


def test_existing_gemini_sdk_stateless_structured_http_mock():
    calls = []

    def handler(req):
        doc = json.loads(req.content)
        calls.append(doc)
        assert doc["store"] is False and doc["tools"] == []
        assert doc["response_format"]["mime_type"] == "application/json"
        assert doc["system_instruction"] == SYSTEM_PROMPT
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {"type": "text", "text": reply(draft((CHAIN, True)))}
                        ],
                    }
                ],
                "usage": {"total_tokens": 39},
            },
        )

    result = HypothesisGenerationService(
        gemini(handler),
        project=build_context,
        cloud_approved=True,
    ).generate(*case())
    assert result.status == "GENERATED" and len(result.hypotheses) == len(calls) == 1
    assert result.attempt.total_tokens == 39


def test_scope_pin_and_incomplete_coverage_survive_projection():
    reasoning, objective, subject = case()
    stage = reasoning.stages[0]
    execution = stage.execution.model_copy(update={"status": "PARTIAL"})
    partial = reasoning.model_copy(
        update={"stages": (stage.model_copy(update={"execution": execution}),)}
    )
    mock = Mock(reply(draft((SUCCESS, False))))
    out = service(mock).generate(partial, objective, subject)
    assert out.status == "GENERATED" and out.hypotheses[0].facts[0].expected is False
    coverage = json.loads(mock.calls[0][1])["coverage"]
    assert (
        coverage["retrieval_status"] == "PARTIAL"
        and "RETRIEVAL_INCOMPLETE" in coverage["limitations"]
    )

    wrong = execution.model_copy(update={"graph_target_id": str(uuid4())})
    mismatched = partial.model_copy(
        update={"stages": (stage.model_copy(update={"execution": wrong}),)}
    )
    fresh = Mock(reply())
    out = service(fresh).generate(mismatched, objective, subject)
    assert (out.status, out.diagnostic) == ("BLOCKED", "INVALID_EVIDENCE_CONTEXT")
    assert not fresh.calls


def test_ip_catalog_supports_fact_combination_outside_r1_templates():
    reasoning, former_objective, _ = case()
    ip = LiteralSubject(kind="LITERAL", value_type="IP", value="192.0.2.4")
    objective = former_objective.model_copy(
        update={
            "subjects": (ip,),
            "constraints": Constraints(source_event_type="alert"),
        }
    )
    query = reasoning.query.model_copy(update={"objectives": (objective,)})
    stage = reasoning.stages[0]
    evidence = stage.execution.evidence_set.model_copy(
        update={
            "events": {
                key: {
                    "props": {"source_event_type": "alert", "analytic_uid": "2024364"}
                }
                for key in ("internal-event-1", "internal-event-2")
            }
        }
    )
    execution = stage.execution.model_copy(update={"evidence_set": evidence})
    scoped = reasoning.model_copy(
        update={
            "query": query,
            "subject": ip,
            "stages": (stage.model_copy(update={"execution": execution}),),
        }
    )
    proposed = draft(
        ("APPROVED_ALERT_SIGNATURE", True),
        ("DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW", True),
    )
    proposed["statement"] = (
        "Có thể quan sát được cảnh báo mang chữ ký đã duyệt và nhiều yêu cầu HTTP 404."
    )
    mock = Mock(reply(proposed))
    result = service(mock).generate(scoped, objective, ip)
    assert result.status == "GENERATED"
    assert len(result.hypotheses) == 1 and len(result.hypotheses[0].facts) == 2
    payload = json.loads(mock.calls[0][1])
    assert "EC.01" in payload["semantic_catalog"]["correlation_rules"]
    assert {item["predicate"] for item in payload["fact_catalog"]} == {
        "APPROVED_ALERT_SIGNATURE",
        "EC01_MATCHING_FLOW",
        "DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW",
    }


def test_r4_projection_includes_anchored_survey_excludes_independent_objectives():
    reasoning, objective, subject = case()
    first, second = reasoning.stages
    execution = first.execution
    survey = ObjectiveResult(
        objective_id="account-survey",
        step_id="account-survey",
        output="EVENTS",
        status="COMPLETE",
        evidence=(EvidenceRef(kind="events", key="survey-account"),),
    )
    store = execution.evidence_set.model_copy(
        update={
            "events": execution.evidence_set.events
            | {
                "survey-account": {
                    "props": {"source_event_type": "user_acct", "status_id": 1}
                },
            },
        }
    )
    first = first.model_copy(
        update={
            "survey_anchor_id": objective.objective_id,
            "survey_objective_ids": ("account-survey",),
            "execution": execution.model_copy(
                update={
                    "objectives": (*execution.objectives, survey),
                    "evidence_set": store,
                }
            ),
        }
    )
    mock = Mock(reply(draft((CHAIN, True), basis=("E3",))))
    out = service(mock).generate(
        reasoning.model_copy(update={"stages": (first, second)}), objective, subject
    )
    wire = json.loads(mock.calls[0][1])
    assert {row["event_type"] for row in wire["initial_evidence"].values()} == {
        "user_auth",
        "user_acct",
    }
    assert wire["coverage"]["cloud_evidence"] == {"events": 3}
    assert out.hypotheses[0].basis_evidence == (
        StageEvidenceRef(stage=1, kind="events", key="survey-account"),
    )
