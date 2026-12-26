import json
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from test_int09c_evidence_retrieval import case as case
from test_int09c_evidence_retrieval import engine as engine
from test_int09c_evidence_retrieval import graph as graph
from test_int09c_evidence_retrieval import service as service
from test_int09c_evidence_retrieval import setup as setup
from test_int09c_evidence_retrieval import valid_report as valid_report

from soc_graphrag.infrastructure.llm import (
    ErrorCode,
    LLMError,
    StructuredResponse,
    TokenUsage,
)
from soc_graphrag.modules.graph_retrieval import RetrievalBudget, RetrievalPlanner
from soc_graphrag.modules.graph_retrieval.retrieval import GetEvent
from soc_graphrag.modules.graph_retrieval.service import RetrievalService
from soc_graphrag.modules.graphrag.context import (
    ContextCatalog,
    ContextError,
    EnvironmentChoice,
    SourceChoice,
)
from soc_graphrag.modules.graphrag.models import GraphRAGRequest
from soc_graphrag.modules.graphrag.query_models import Mode, TimeWindow
from soc_graphrag.modules.graphrag.service import GraphRAGService


class Mock:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.calls = []

    def generate(self, system, text, schema):
        self.calls.append((system, text, schema))
        output = next(self.replies)
        if isinstance(output, LLMError):
            raise output
        return StructuredResponse(json.dumps(output), TokenUsage(7, 3, 10))


def answer(*, investigation=False):
    return {"answer": "Đã kiểm tra phạm vi được chọn [E1]."} | (
        {"findings": []} if investigation else {}
    )


def draft(*, subject=None, count=False):
    return {
        "status": "READY",
        "objectives": [
            {
                "objective_id": "find",
                "constraints": {"source_event_type": "ssh_login_accepted"},
                "subjects": [
                    {"kind": "LITERAL", "value_type": "USERNAME", "value": subject}
                ]
                if subject
                else [],
                "expected_output": "COUNT" if count else "EVENTS",
            }
        ],
    }


@pytest.fixture
def catalog(service, graph):
    rid = sorted(graph[4])[0]
    props = service.retrieve(GetEvent(rid)).data["events"][0]["props"]
    env = UUID(service.context["environment_id"])
    source = SourceChoice(
        UUID(props["source_id"]),
        "Authentication",
        "ssh",
        (props["host_scope"], props["account_observation_scope"]),
    )
    foreign = SourceChoice(
        uuid4(), "Other source", "other", (f"ds02:{env}:{'a' * 64}:host:other",)
    )
    book = ContextCatalog(
        UUID(service.context["target_id"]),
        "neo4j",
        (EnvironmentChoice(env, "Development", (source, foreign)),),
    )
    return book, source, props["account_label"]


def request(catalog, **fields):
    _, source, _ = catalog
    return GraphRAGRequest(
        **(
            {
                "question": "Có gì trong phạm vi đã chọn?",
                "allowed_sources": ("ssh",),
                "allowed_scopes": (source.scopes[0],),
            }
            | fields
        )
    )


def pipeline(catalog, service, mock, **kwargs):
    return GraphRAGService(
        catalog[0],
        lambda _: service,
        mock,
        **({"provider": "mock", "model": "fixture"} | kwargs),
    )


def test_context_resolves_names_and_aliases(catalog):
    context = catalog[0].resolve(
        request(catalog, environment="development", target="neo4j")
    )
    assert context.selected_source_id == catalog[1].id and not context.allow_all_sources
    assert context.selected_scope == catalog[1].scopes[0]


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"allowed_sources": ()}, "AUTHORIZE_SOURCES"),
        ({"allowed_scopes": ()}, "AUTHORIZE_SCOPES"),
        ({"target": "outside"}, "GRAPH_TARGET_NOT_AVAILABLE"),
        ({"environment": "outside"}, "SELECT_ENVIRONMENT"),
        ({"source": "other"}, "SOURCE_OUTSIDE_AUTHORITY"),
        ({"scope": "host:other"}, "SCOPE_OUTSIDE_AUTHORITY"),
        ({"allowed_scopes": ("host:other",)}, "SCOPE_NOT_AVAILABLE"),
        (
            {"budget": RetrievalBudget(max_tool_calls=101)},
            "RETRIEVAL_BUDGET_EXCEEDS_MAXIMUM",
        ),
    ],
)
def test_context_failure_precedes_provider(catalog, service, changes, code):
    mock = Mock()
    result = pipeline(catalog, service, mock).run(request(catalog, **changes))
    assert (
        result.status == "CLARIFICATION"
        and result.diagnostics == (code,)
        and not mock.calls
    )


def test_all_sources_explicit_and_no_disabled_escalation(catalog):
    book, _, _ = catalog
    args = request(catalog, allowed_sources=(), allow_all_sources=True)
    assert book.resolve(args).allow_all_sources
    blocked = replace(
        book, environments=(replace(book.environments[0], has_inactive_sources=True),)
    )
    with pytest.raises(ContextError, match="ALL_SOURCES_NOT_AVAILABLE"):
        blocked.resolve(args)


@pytest.fixture
def planner_calls(monkeypatch):
    calls = []
    original = RetrievalPlanner.plan

    def spy(self, query):
        calls.append((query, self.budget))
        return original(self, query)

    monkeypatch.setattr(RetrievalPlanner, "plan", spy)
    return calls


@pytest.fixture
def retrieval_calls(monkeypatch):
    calls = []
    original = RetrievalService.execute

    def spy(self, query, *, budget):
        calls.append((query, budget))
        return original(self, query, budget=budget)

    monkeypatch.setattr(RetrievalService, "execute", spy)
    return calls


@pytest.mark.parametrize("scenario", ("rejected", "dependency", "ambiguous_playbook"))
def test_planner_call_scenarios(catalog, service, planner_calls, scenario):
    interpretation = draft()
    fields = {}
    if scenario == "rejected":
        fields["budget"] = RetrievalBudget(max_objectives=1)
        interpretation["objectives"].append(
            draft(count=True)["objectives"][0] | {"objective_id": "count"}
        )
    elif scenario == "dependency":
        interpretation["objectives"].append(
            {
                "objective_id": "detail",
                "subjects": [
                    {
                        "kind": "OBJECTIVE",
                        "objective_id": "find",
                    }
                ],
                "constraints": {},
                "expected_output": "EVIDENCE_DETAILS",
            }
        )
    else:
        account = catalog[2]
        fields.update(
            mode=Mode.INVESTIGATION,
            question=f"Điều tra hoạt động của {account} và 192.0.2.1.",
        )
        interpretation = draft(subject=account)
        interpretation["objectives"].append(
            draft()["objectives"][0]
            | {
                "objective_id": "network",
                "subjects": [
                    {"kind": "LITERAL", "value_type": "IP", "value": "192.0.2.1"}
                ],
                "constraints": {"source_event_type": "flow"},
            }
        )
    result = pipeline(
        catalog, service, Mock(interpretation, answer(investigation=True))
    ).run(request(catalog, **fields))
    assert (
        len(planner_calls)
        == {"rejected": 1, "dependency": 2, "ambiguous_playbook": 3}[scenario]
    )
    if scenario == "rejected":
        assert result.reasoning.diagnostics == ("RETRIEVAL_OBJECTIVE_BUDGET_EXCEEDED",)
        assert not result.reasoning.stages
        assert result.metrics.retrieval_tool_calls == 0
    else:
        assert result.reasoning.stages
        if scenario == "dependency":
            assert result.reasoning.stages[0].plan.steps[1].dependencies == ("find",)
        else:
            assert result.reasoning.diagnostics == ("AMBIGUOUS_PLAYBOOK_ANCHOR",)


def test_query_pipeline_exact_count_and_citation(
    catalog, service, graph, planner_calls, monkeypatch
):
    from soc_graphrag.modules.graph_retrieval.service import RetrievalService
    from soc_graphrag.modules.graphrag import service as graphrag_module
    from soc_graphrag.modules.investigation import service as investigation_service

    def forbidden(*args, **kwargs):
        pytest.fail("Query entered the Investigation workflow")

    for module, names in (
        (graphrag_module, ("InvestigationOrchestrator", "HypothesisGenerationService")),
        (
            investigation_service,
            (
                "load_catalog",
                "select_playbook",
                "build",
                "evaluate",
                "plan_supplementary",
            ),
        ),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)
    calls = []
    execute = RetrievalService.execute

    def retrieve(self, query, *, budget):
        calls.append((query, budget))
        return execute(self, query, budget=budget)

    monkeypatch.setattr(RetrievalService, "execute", retrieve)
    mock = Mock(draft(count=True))
    result = pipeline(catalog, service, mock).run(request(catalog))
    assert result.status == "COMPLETE" and result.response.status == "GENERATED"
    assert result.reasoning.playbook is None and not result.response.assessments
    assert result.response.coverage[0].exact_count == len(graph[4])
    assert result.response.generation.llm_status == "NOT_RUN"
    assert result.metrics.llm_calls == 1 and result.metrics.gemini_calls == 0
    assert (
        result.metrics.total_tokens == 10 and result.metrics.retrieval_tool_calls == 1
    )
    ref = result.response.citations[0].reference
    stage = next(s for s in result.reasoning.stages if s.number == ref.stage)
    assert ref.key in stage.execution.evidence_set.aggregations
    assert len(planner_calls) == 2
    assert calls == [(result.reasoning.query, result.request.budget)]


def test_investigation_real_orchestrator_without_hypothesis(
    catalog, service, planner_calls, retrieval_calls
):
    account = catalog[2]
    mock = Mock(draft(subject=account), {"hypotheses": []}, answer(investigation=True))
    result = pipeline(catalog, service, mock).run(
        request(
            catalog,
            mode=Mode.INVESTIGATION,
            question=f"Điều tra hoạt động của tài khoản {account}.",
        )
    )
    assert len(planner_calls) == 6
    assert len(retrieval_calls) == len(result.reasoning.stages) == 1
    assert result.reasoning.playbook == "PB.02"
    assert result.response.status == "GENERATED" and not result.response.assessments
    assert result.metrics.llm_calls == 3 and result.metrics.total_tokens == 30
    assert (
        len(result.reasoning.stages) == 1 and result.reasoning.additional_llm_calls == 1
    )
    assert "fact_catalog" in json.loads(mock.calls[1][1])
    assert all(
        ref.reference.key in result.reasoning.stages[0].execution.evidence_set.events
        for ref in result.response.citations
    )


@pytest.mark.parametrize(
    ("first", "status"),
    [
        (LLMError(ErrorCode.RATE_LIMIT), "FAILED"),
        (
            {
                "status": "NEEDS_CLARIFICATION",
                "reason": "TIME_REQUIRED",
                "objectives": [],
            },
            "CLARIFICATION",
        ),
    ],
)
def test_upstream_failure_or_clarification_calls_only_int10a(
    catalog, service, first, status
):
    mock = Mock(first)
    result = pipeline(catalog, service, mock).run(request(catalog))
    assert result.status == status and result.metrics.retrieval_tool_calls == 0
    assert result.metrics.llm_calls == 1 and len(mock.calls) == 1


def test_query_with_specific_evidence_does_not_activate_playbook(
    catalog, service, graph
):
    account = catalog[2]
    mixed_question = (
        f"Liệt kê đăng nhập SSH của {account}, rồi điều tra hành vi của tài khoản."
    )
    mock = Mock(draft(subject=account), answer())
    result = pipeline(catalog, service, mock).run(
        request(catalog, question=mixed_question)
    )
    assert result.status == "COMPLETE" and result.response.mode is Mode.QUERY
    assert result.reasoning.playbook is None and not result.reasoning.assessments
    (stage,) = result.reasoning.stages
    assert tuple(step.objective_id for step in stage.plan.steps) == ("find",)
    assert set(stage.execution.evidence_set.events) == graph[4]
    assert "trusted_mode" in mock.calls[0][1]
    assert json.loads(mock.calls[0][1])["trusted_mode"] == "QUERY"
    assert mock.calls[1][2]["required"] == ["answer"]


def test_query_only_playbook_request_gets_mode_guidance(catalog, service):
    mock = Mock(
        {
            "status": "NEEDS_CLARIFICATION",
            "reason": "INVESTIGATION_MODE_REQUIRED",
            "objectives": [],
        }
    )
    result = pipeline(catalog, service, mock).run(
        request(catalog, question=f"Chạy Playbook điều tra tài khoản {catalog[2]}.")
    )
    assert result.status == "CLARIFICATION" and result.context.mode is Mode.QUERY
    assert result.reasoning.query.reason == "INVESTIGATION_MODE_REQUIRED"
    assert (
        result.response.status == "CLARIFICATION"
        and "Investigation" in result.response.answer
    )
    assert not result.reasoning.stages and not result.reasoning.playbook
    assert result.metrics.retrieval_tool_calls == 0 and len(mock.calls) == 1


def test_query_validator_rejection_does_not_retrieve(catalog, service, planner_calls):
    interpretation = draft(subject="unmentioned_account")
    mock = Mock(interpretation)
    result = pipeline(catalog, service, mock).run(request(catalog))
    assert result.reasoning.query.reason == "UNGROUNDED_LITERAL"
    assert not result.reasoning.stages and not planner_calls
    assert result.metrics.llm_calls == len(mock.calls) == 1


def test_query_retrieval_failure_keeps_stage_diagnostics(catalog, service, monkeypatch):
    from soc_graphrag.modules.graph_retrieval.service import RetrievalService

    original = RetrievalService.execute

    def fail(self, query, *, budget):
        plan, execution = original(self, query, budget=budget)
        return plan, execution.model_copy(
            update={"status": "FAILED", "diagnostics": ("TEST_RETRIEVAL_FAILED",)}
        )

    monkeypatch.setattr(RetrievalService, "execute", fail)
    mock = Mock(draft())
    result = pipeline(catalog, service, mock).run(request(catalog))
    assert result.status == "FAILED" and result.response.status == "BLOCKED"
    assert result.reasoning.stages[0].execution.diagnostics == (
        "TEST_RETRIEVAL_FAILED",
    )
    assert not result.response.citations
    assert result.metrics.llm_calls == len(mock.calls) == 1


def test_response_timeout_preserves_backend(catalog, service):
    mock = Mock(draft(), LLMError(ErrorCode.TIMEOUT))
    result = pipeline(catalog, service, mock).run(request(catalog))
    assert (
        result.response.status == "FALLBACK"
        and result.response.fallback_reason == "TIMEOUT"
    )
    assert result.response.objective_results[0].facts
    assert result.response.citations
    assert len(mock.calls) == 2


def test_page_budget_keeps_partial(catalog, service):
    mock = Mock(draft(), answer())
    result = pipeline(catalog, service, mock).run(
        request(
            catalog,
            budget=RetrievalBudget(page_size=1, max_tool_calls=1),
        )
    )
    assert result.status == "PARTIAL" and result.metrics.retrieval_tool_calls == 1
    assert result.response.coverage[0].exact_count is None


def test_time_bound_is_forwarded(catalog, service):
    mock = Mock(draft(count=True))
    result = pipeline(catalog, service, mock).run(
        request(catalog, time=TimeWindow(start_ms=1, end_ms=2))
    )
    assert result.reasoning.stages[0].plan.steps[0].parameters.filters.start_ms == 1
    assert result.response.coverage[0].exact_count == 0 and len(mock.calls) == 1


@pytest.mark.parametrize(
    ("approved", "question", "code"),
    [
        (False, "Kiểm tra log", "CLOUD_APPROVAL_REQUIRED"),
        (True, "password=placeholder", "QUESTION_WITHHELD"),
    ],
)
def test_cloud_gate_applies_before_query_understanding(
    catalog, service, approved, question, code
):
    mock = Mock()
    result = pipeline(
        catalog, service, mock, provider="gemini", cloud_approved=approved
    ).run(request(catalog, question=question))
    assert (
        result.diagnostics == (code,)
        and result.metrics.gemini_calls == 0
        and not mock.calls
    )


def test_wrong_target_does_not_call_provider(catalog, service):
    mock = Mock()
    bad = replace(catalog[0], target_id=uuid4())
    result = pipeline((bad, *catalog[1:]), service, mock).run(request(catalog))
    assert result.status == "BLOCKED" and result.diagnostics == (
        "TARGET_CONTEXT_MISMATCH",
    )
    assert not mock.calls


def test_unresolved_response_citation_is_withheld_with_metrics(
    catalog, service, monkeypatch
):
    client = Mock(draft(), answer(), draft())
    app = pipeline(catalog, service, client)
    baseline = app.run(request(catalog))
    citation = baseline.response.citations[0]
    bad = citation.model_copy(
        update={"reference": citation.reference.model_copy(update={"stage": 2})}
    )
    monkeypatch.setattr(
        app.response,
        "generate",
        lambda *_args, **_kwargs: baseline.response.model_copy(
            update={"citations": (bad,)}
        ),
    )
    result = app.run(request(catalog))
    assert result.status == "FAILED" and result.response is None
    assert result.metrics.llm_calls == 2 and result.diagnostics == (
        "UNRESOLVED_RESPONSE_CITATION",
    )


@pytest.mark.parametrize(
    "failed", [LLMError(ErrorCode.TIMEOUT, TokenUsage(4, 0, 4)), {"hypotheses": [{}]}]
)
def test_hypothesis_failure_preserves_initial_evidence_and_metrics(
    catalog, service, failed
):
    account = catalog[2]
    mock = Mock(draft(subject=account), failed, answer(investigation=True))
    result = pipeline(catalog, service, mock).run(
        request(
            catalog,
            mode=Mode.INVESTIGATION,
            question=f"Điều tra hoạt động của {account}.",
        )
    )
    assert result.status == "PARTIAL" and len(result.reasoning.stages) == 1
    assert result.response.status == "GENERATED" and result.response.citations
    assert not result.reasoning.hypotheses and not result.response.assessments
    assert result.metrics.llm_calls == len(mock.calls) == 3
    assert result.metrics.hypothesis_latency_ms is not None
    assert result.metrics.total_tokens == (24 if isinstance(failed, LLMError) else 30)
    assert (
        "HYPOTHESIS_GENERATION:TIMEOUT" in result.diagnostics
        or "HYPOTHESIS_GENERATION:INVALID_STRUCTURE" in result.diagnostics
    )


def test_investigation_runs_r2_r3_and_assesses_with_two_real_retrieval_stages(
    catalog, service, monkeypatch, planner_calls, retrieval_calls
):
    from soc_graphrag.modules.investigation import service as reasoning_module
    from soc_graphrag.modules.investigation.playbooks import load_catalog

    policy = load_catalog()
    network, authentication = policy.playbooks
    # Start with SSH only so testing a USER_AUTH fact needs a new actual read.
    monkeypatch.setattr(
        reasoning_module,
        "load_catalog",
        lambda: policy.model_copy(
            update={
                "playbooks": (
                    network,
                    authentication.model_copy(
                        update={"survey": ("ssh_login_accepted",)}
                    ),
                ),
            }
        ),
    )
    proposals = {
        "hypotheses": [
            {
                "statement": text,
                "basis_evidence": ["E1"],
                "facts": [
                    {
                        "predicate": "INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW",
                        "expected": expected,
                    }
                ],
            }
            for expected, text in [
                (True, "Có chuỗi lỗi xác thực."),
                (False, "Có thể không có chuỗi lỗi xác thực."),
            ]
        ]
    }
    response = answer() | {
        "findings": [
            {
                "text": "Kết quả kiểm tra chuỗi xác thực.",
                "citations": ["E1"],
                "hypothesis": "hypothesis-1",
            }
        ]
    }
    account = catalog[2]
    mock = Mock(draft(subject=account), proposals, response)
    result = pipeline(catalog, service, mock).run(
        request(
            catalog,
            mode=Mode.INVESTIGATION,
            question=f"Điều tra hoạt động của {account}.",
        )
    )
    assert result.status == "COMPLETE" and result.response.status == "GENERATED"
    assert result.metrics.llm_calls == 3 and result.metrics.total_tokens == 30
    assert [s.number for s in result.reasoning.stages] == [1, 2]
    assert len(retrieval_calls) == len(result.reasoning.stages) == 2
    assert [budget.max_tool_calls for _, budget in planner_calls] == [100] * 4 + [
        99
    ] * 4
    assert (
        result.reasoning.stages[1].plan.steps[0].parameters.filters.source_event_type
        == "user_auth"
    )
    assert result.reasoning.stages[1].execution.budget.tool_calls > 0
    assert [a.status for a in result.reasoning.assessments] == [
        "CONTRADICTED",
        "SUPPORTED",
    ]
    assert "fact_catalog" in json.loads(mock.calls[1][1])
    assert [h["id"] for h in json.loads(mock.calls[2][1])["hypotheses"]] == [
        "hypothesis-1",
        "hypothesis-2",
    ]


@pytest.mark.parametrize("fallback", ("catalog_unavailable", "ambiguous_anchor"))
def test_investigation_retrieval_only_fallback_call_counts(
    catalog, service, monkeypatch, planner_calls, retrieval_calls, fallback
):
    from soc_graphrag.modules.investigation import service as investigation_module

    account = catalog[2]
    interpretation = draft(subject=account)
    if fallback == "catalog_unavailable":

        def unavailable():
            raise FileNotFoundError("catalog fixture unavailable")

        monkeypatch.setattr(investigation_module, "load_catalog", unavailable)
    else:
        other = draft(subject="second-account")["objectives"][0] | {
            "objective_id": "second-account"
        }
        interpretation["objectives"].append(other)

    mock = Mock(interpretation, answer(investigation=True))
    result = pipeline(catalog, service, mock).run(
        request(
            catalog,
            mode=Mode.INVESTIGATION,
            question=f"Điều tra hoạt động của tài khoản {account} và second-account.",
        )
    )

    expected_diagnostic = (
        "PLAYBOOK_CATALOG_UNAVAILABLE"
        if fallback == "catalog_unavailable"
        else "AMBIGUOUS_PLAYBOOK_ANCHOR"
    )
    assert result.reasoning.diagnostics == (expected_diagnostic,)
    assert result.reasoning.status == "PARTIAL"
    assert len(result.reasoning.stages) == len(retrieval_calls) == 1
    assert len(planner_calls) == 3
    assert len(mock.calls) == result.metrics.llm_calls == 2
    assert result.reasoning.additional_llm_calls == 0
    assert not result.reasoning.hypotheses and not result.reasoning.assessments
