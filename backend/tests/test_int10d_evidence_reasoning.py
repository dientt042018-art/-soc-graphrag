import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_int09c_evidence_retrieval import case as case
from test_int09c_evidence_retrieval import engine as engine
from test_int09c_evidence_retrieval import graph as graph
from test_int09c_evidence_retrieval import service as service
from test_int09c_evidence_retrieval import setup as setup
from test_int09c_evidence_retrieval import valid_report as valid_report

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.modules.evidence_access.retrieval import GetEvent
from soc_graphrag.modules.evidence_reasoning import (
    InvestigationOrchestrator,
    load_catalog,
)
from soc_graphrag.modules.evidence_reasoning.evaluator import Event, evaluate
from soc_graphrag.modules.evidence_reasoning.models import (
    Fact,
    Hypothesis,
    StageEvidenceRef,
)
from soc_graphrag.modules.evidence_reasoning.objective_builder import build
from soc_graphrag.modules.evidence_reasoning.selector import (
    observed,
    requested,
    select_playbook,
)
from soc_graphrag.modules.query_understanding.models import (
    Constraints,
    LiteralSubject,
    Mode,
    Objective,
    Output,
    QueryRequest,
    TimeWindow,
    TrustedContext,
)
from soc_graphrag.modules.query_understanding.service import (
    validate_investigation_objectives,
)
from soc_graphrag.modules.query_understanding.validator import ObjectiveError
from soc_graphrag.modules.retrieval_planning import RetrievalBudget, RetrievalPlanner

IP = LiteralSubject(kind="LITERAL", value_type="IP", value="192.0.2.10")
ACCOUNT = LiteralSubject(kind="LITERAL", value_type="USERNAME", value="analyst")
CATALOG = load_catalog()


def test_default_catalog():
    assert CATALOG.version == "1.0.0"
    assert CATALOG.hypothesis("H01").signature_ids == ("2024364",)
    assert CATALOG.hypothesis("H02").minimum == 10
    assert CATALOG.hypothesis("H03").minimum == 5


@pytest.mark.parametrize(
    "invalid", ["duplicate", "window", "foreign_requirements", "file"]
)
def test_invalid_catalog(tmp_path, invalid):
    root = PROJECT_ROOT / "resources/investigation_playbooks"
    data = json.loads((root / "hypotheses.json").read_text(encoding="utf-8"))
    if invalid == "duplicate":
        data["hypotheses"][1] = data["hypotheses"][0]
    elif invalid == "window":
        data["hypotheses"][1]["window_seconds"] = -1
    elif invalid == "foreign_requirements":
        data["hypotheses"][1]["requirements"] = ["user_auth"]
    else:
        data["playbooks"][0]["document"] = "../secrets"
    (tmp_path / "hypotheses.json").write_text(json.dumps(data))
    with pytest.raises(ValueError):
        load_catalog(tmp_path)


def context(**overrides):
    return TrustedContext.model_validate(
        dict(
            mode=Mode.INVESTIGATION,
            environment_id=uuid4(),
            graph_target_id=uuid4(),
            allow_all_sources=True,
        )
        | overrides
    )


def draft(event_type, subject=IP):
    return Objective(
        objective_id="seed",
        goal="Find target evidence",
        subjects=(subject,),
        constraints=Constraints(source_event_type=event_type),
        depends_on=(),
        expected_output=Output.EVENTS,
    )


def test_builder_preserves_constraints_and_deduplicates():
    source = uuid4()
    req = QueryRequest(
        question=f"Investigate {IP.value}",
        context=context(selected_source_id=source),
        time=TimeWindow(start_ms=100, end_ms=200),
    )
    query = validate_investigation_objectives(req, (draft("alert"),))
    selected = select_playbook(CATALOG, query)
    assert selected[0].id == "PB.01"
    result, notes = build(
        query,
        query.objectives[0],
        IP,
        ("alert", "http_request", "http_request"),
        RetrievalPlanner(),
        include_base=True,
    )
    assert not notes and len(result.objectives) == 2
    assert result.request == req and not result.attempts
    assert result.objectives[-1].constraints == Constraints(
        source_event_type="http_request", source_id=source, start_ms=100, end_ms=200
    )


def test_builder_blocks_unavailable_correlation_and_respects_plan_bound():
    source = uuid4()
    req = QueryRequest(
        question=f"Investigate scanning for {IP.value}",
        context=context(selected_source_id=source),
    )
    query = validate_investigation_objectives(req, (draft("alert"),))
    limited = RetrievalPlanner(RetrievalBudget(max_objectives=1))
    result, notes = build(
        query, query.objectives[0], IP, ("flow",), limited, include_base=True
    )
    assert result == query and notes == ("flow:OBJECTIVE_BUDGET",)
    result, notes = build(
        query,
        query.objectives[0],
        IP,
        ("alert", "alert_flow"),
        RetrievalPlanner(),
        include_base=False,
    )
    assert len(result.objectives) == 1 and notes[0].startswith("alert_flow:")


def test_untrusted_literal_fails_production_validator():
    req = QueryRequest(
        question="Inspect a different subject",
        context=context(selected_source_id=uuid4()),
    )
    with pytest.raises(ObjectiveError, match="UNGROUNDED_LITERAL"):
        validate_investigation_objectives(req, (draft("alert"),))


def test_internal_validation_requires_investigation_mode():
    req = QueryRequest(
        question=f"{IP.value}",
        context=context(mode=Mode.QUERY, selected_source_id=uuid4()),
    )
    with pytest.raises(ObjectiveError, match="INVESTIGATION_MODE_REQUIRED"):
        validate_investigation_objectives(req, (draft("alert"),))


@pytest.mark.parametrize(
    ("pb", "question", "wanted"),
    [
        (0, "Investigate scanning", ("H01",)),
        (0, "Investigate path probing", ("H02",)),
        (1, "Check dò mật khẩu and failure then success", ("H03", "H04")),
        (1, "Review activity", ()),
    ],
)
def test_activation_from_requests(pb, question, wanted):
    assert requested(CATALOG, CATALOG.playbooks[pb], question) == wanted


def row(index, event_type, **overrides):
    data = (
        dict(
            source_event_type=event_type,
            record_time_ms=index * 1000,
            time_kind="activity_reported",
            environment_id="env",
            source_id="source",
            scope_status="VERIFIED_REPLAY_SCOPE",
            host_scope="host",
            account_observation_scope="account-scope",
            service_name="sshd",
            account_label=ACCOUNT.value,
            status_id=2,
            src_ip=IP.value,
            response_code=404,
            request_path=f"/page/{index}",
            audit_serial=str(index),
        )
        | overrides
    )
    return Event(
        StageEvidenceRef(kind="events", key=f"event-{index}", stage=1),
        data,
        frozenset((f"raw-{index}",)),
    )


def assess(hid, events=(), *, complete=True, correlations=()):
    inv = SimpleNamespace(
        checked_alerts={
            row["seed_record_id"] for _, row in correlations if row["rule"] == "EC.01"
        },
        rows=lambda kind: tuple(
            e for e in events if e.props["source_event_type"] == kind
        ),
        complete={"alert", "http_request", "user_auth", "ssh_login_accepted"}
        if complete
        else set(),
        correlations=correlations,
    )
    hypothesis = Hypothesis(
        hypothesis_id="hypothesis-fixture",
        statement="Verify observed activity.",
        anchor_objective_id="seed",
        activation_reason="REQUESTED",
        basis_evidence=(),
        facts=CATALOG.hypothesis(hid).facts,
    )
    return evaluate(
        CATALOG, (hypothesis,), inv, IP if hid in ("H01", "H02") else ACCOUNT
    )[0]


@pytest.mark.parametrize(
    ("rule", "wanted"), [("EC.01", "SUPPORTED"), ("EC.02", "PARTIALLY_SUPPORTED")]
)
def test_h01_signature_requires_exact_computed_correlation(rule, wanted):
    alert = row(1, "alert", analytic_uid="2024364")
    c = {
        "rule": rule,
        "seed_record_id": alert.ref.key,
        "outcome": "IDENTIFIER_MATCH_MS",
        "physical_edge": False,
    }
    result = assess(
        "H01",
        [alert],
        correlations=[(StageEvidenceRef(kind="correlations", key="pair", stage=2), c)],
    )
    assert result.status == wanted
    assert any(ref.stage == 2 for ref in result.supporting_evidence) == (
        rule == "EC.01"
    )


@pytest.mark.parametrize(
    ("overrides", "wanted"),
    [
        ({}, "SUPPORTED"),
        ({"request_path": "/page/1"}, "CONTRADICTED"),
        ({"host_scope": "foreign"}, "CONTRADICTED"),
        ({"record_time_ms": 310_001}, "CONTRADICTED"),
        ({"time_kind": "unknown"}, "INSUFFICIENT_EVIDENCE"),
    ],
)
def test_h02_exact_threshold_and_grouping(overrides, wanted):
    events = [row(i, "http_request") for i in range(1, 10)] + [
        row(10, "http_request", **overrides)
    ]
    assert assess("H02", events).status == wanted


@pytest.mark.parametrize(
    ("change", "wanted"),
    [
        ({}, "SUPPORTED"),
        ({"service_name": "pam"}, "CONTRADICTED"),
        ({"source_id": "other"}, "CONTRADICTED"),
        ({"account_observation_scope": "else"}, "CONTRADICTED"),
        ({"audit_serial": "1"}, "CONTRADICTED"),
        ({"record_time_ms": 301_001}, "CONTRADICTED"),
    ],
)
def test_h03_independence_scope_service_and_time(change, wanted):
    failures = [row(i, "user_auth") for i in range(1, 5)] + [
        row(5, "user_auth", **change)
    ]
    assert assess("H03", failures).status == wanted
    assert assess("H03", failures[:4] + [failures[0]]).status != "SUPPORTED"


@pytest.mark.parametrize(
    ("time", "source", "wanted"),
    [
        (305_000, "source", "SUPPORTED"),
        (305_001, "source", "CONTRADICTED"),
        (5000, "source", "CONTRADICTED"),
        (5001, "another-source", "CONTRADICTED"),
    ],
)
def test_h04_requires_linked_later_success(time, source, wanted):
    events = [row(i, "user_auth") for i in range(1, 6)]
    events.append(
        row(6, "ssh_login_accepted", record_time_ms=time, source_id=source, status_id=1)
    )
    assert assess("H04", events).status == wanted


@pytest.mark.parametrize("hid", ["H01", "H02", "H03", "H04"])
def test_incomplete_retrieval_never_establishes_absence(hid):
    assert assess(hid, complete=False).status == "INSUFFICIENT_EVIDENCE"
    assert assess(hid, complete=True).status == "CONTRADICTED"


def test_observed_activation():
    p = CATALOG.playbooks[0]
    records = [
        row(1, "alert", analytic_uid="2024364"),
        row(2, "http_request"),
        row(3, "http_request", request_path="/page/2"),
        row(4, "http_request"),
        row(5, "alert", analytic_uid="12345"),
    ]
    assert observed(CATALOG, p, records, h03=None) == {
        "H01": (records[0].ref,),
        "H02": (records[1].ref, records[3].ref),
    }
    assert observed(CATALOG, CATALOG.playbooks[1], (), h03=None) == {}


def test_real_executor_query_and_investigation_without_hypothesis(service, graph):
    props = service.retrieve(GetEvent(sorted(graph[4])[0])).data["events"][0]["props"]
    subject = LiteralSubject(
        kind="LITERAL", value_type="USERNAME", value=props["account_label"]
    )
    ctx = context(
        environment_id=service.context["environment_id"],
        graph_target_id=service.context["target_id"],
        allowed_scopes=(props["host_scope"],),
        selected_scope=props["host_scope"],
    )
    auth = draft("ssh_login_accepted", subject)
    req = QueryRequest(question=f"Review activity of {subject.value}", context=ctx)
    result = InvestigationOrchestrator(
        lambda r: validate_investigation_objectives(r, (auth,)), service
    ).run(req)
    assert (
        result.playbook == "PB.02"
        and len(result.stages) == 1
        and result.additional_llm_calls == 0
    )
    assert result.stages[0].execution.evidence_set.events.keys() == graph[4]
    assert not result.hypotheses and not result.assessments
    request = req.model_copy(
        update={"context": ctx.model_copy(update={"mode": Mode.QUERY})}
    )
    original = validate_investigation_objectives(req, (auth,))
    query = original.model_copy(update={"mode": Mode.QUERY, "request": request})
    # Drive QUERY through the same production interpretation boundary.
    from soc_graphrag.modules.query_understanding.business_evaluation import (
        OracleClient,
    )
    from soc_graphrag.modules.query_understanding.models import Interpretation
    from soc_graphrag.modules.query_understanding.service import (
        QueryUnderstandingService,
    )

    client = OracleClient(
        Interpretation(status="READY", objectives=(auth,)).model_dump_json()
    )
    output = InvestigationOrchestrator(
        QueryUnderstandingService(client).understand, service
    ).run(request)
    assert output.stages[0].execution.evidence_set.events.keys() == graph[4]
    assert (
        output.playbook is None
        and not output.hypotheses
        and not output.assessments
        and output.query.request == query.request
    )


@pytest.mark.parametrize(
    ("identifier", "codes"),
    [
        ("H01", ("APPROVED_ALERT_SIGNATURE", "EC01_MATCHING_FLOW")),
        ("H02", ("DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW",)),
        ("H03", ("INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW",)),
        ("H04", ("H03_FAILURE_CHAIN", "LINKED_LATER_SUCCESS")),
    ],
)
def test_template_facts_match_assessment_conditions(identifier, codes):
    template = CATALOG.hypothesis(identifier)
    result = assess(identifier, complete=False)
    assert template.facts == tuple(
        Fact(predicate=code, expected=True) for code in codes
    )
    assert tuple(c.requirement for c in result.conditions) == codes
    assert all(c.met is None for c in result.conditions)
    assert set(template.model_dump()).isdisjoint({"facts", "statement"})


def test_hypothesis_accepts_a_future_identifier_but_requires_observed_basis():
    data = {
        "hypothesis_id": "future-auth-case",
        "statement": "Có đủ lần xác thực thất bại độc lập để kiểm chứng.",
        "anchor_objective_id": "auth",
        "activation_reason": "OBSERVED",
        "basis_evidence": (),
        "facts": CATALOG.hypothesis("H03").facts,
    }
    with pytest.raises(ValueError, match="requires evidence"):
        Hypothesis.model_validate(data)
    requested_case = Hypothesis.model_validate(
        data | {"activation_reason": "REQUESTED"}
    )
    assert requested_case.hypothesis_id == "future-auth-case"


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("failed", [False, True])
def test_initial_failure_skips_generation_even_for_explicit_requests(
    monkeypatch, explicit, failed
):
    from soc_graphrag.modules.evidence_reasoning.models import RetrievalStage
    from soc_graphrag.modules.retrieval_execution.models import (
        BudgetUsage,
        ExecutionResult,
        InvestigationEvidenceSet,
    )

    req = QueryRequest(
        question=f"{'Investigate scanning' if explicit else 'Investigate activity'} for {IP.value}",
        context=context(),
    )
    orchestrator = InvestigationOrchestrator(
        lambda r: validate_investigation_objectives(r, (draft("alert"),)),
        SimpleNamespace(context={"target_id": str(req.context.graph_target_id)}),
    )

    def retrieve(number, query, planner, diagnostics=()):
        execution = None
        if failed:
            signal = row(1, "alert", analytic_uid="2024364", observed_ips=[IP.value])
            execution = ExecutionResult(
                status="FAILED",
                mode=Mode.INVESTIGATION,
                environment_id=str(req.context.environment_id),
                graph_target_id=str(req.context.graph_target_id),
                evidence_set=InvestigationEvidenceSet(
                    events={"event-1": {"props": signal.props}},
                    provenance={
                        "event-1": {"raw_references": [{"raw_record_id": "raw-1"}]}
                    },
                ),
                budget=BudgetUsage(tool_calls=1, max_tool_calls=100),
            )
        return RetrievalStage(number=number, execution=execution)

    monkeypatch.setattr(orchestrator, "_retrieve", retrieve)
    result = orchestrator.run(req)
    assert result.status == ("FAILED" if failed else "BLOCKED")
    assert not result.hypotheses and not result.assessments
    assert result.additional_llm_calls == 0


@pytest.mark.parametrize(
    ("linked", "complete", "expected"),
    [
        (True, True, ("SUPPORTED", "CONTRADICTED")),
        (True, False, ("SUPPORTED", "CONTRADICTED")),
        (False, True, ("CONTRADICTED", "SUPPORTED")),
        (False, False, ("PARTIALLY_SUPPORTED", "PARTIALLY_SUPPORTED")),
    ],
)
def test_auth_alternatives_share_a_witness_and_ach_comparisons(
    linked, complete, expected
):
    events = [row(i, "user_auth") for i in range(1, 6)]
    if linked:
        # A separate valid failure window must not be mixed with the linked window.
        events = [
            row(i, "user_auth", service_name="pam") for i in range(11, 16)
        ] + events
        e = row(6, "ssh_login_accepted", status_id=1, record_time_ms=6000)
        events.append(e._replace(ref=e.ref.model_copy(update={"stage": 2})))
    inv = SimpleNamespace(
        rows=lambda kind: tuple(
            e for e in events if e.props["source_event_type"] == kind
        ),
        complete={"user_auth", "ssh_login_accepted"} if complete else set(),
    )
    facts = (Fact(predicate="H03_FAILURE_CHAIN", expected=True),)
    h = tuple(
        Hypothesis(
            hypothesis_id=f"hypothesis-{i}",
            statement="Verify a linked success.",
            anchor_objective_id="seed",
            activation_reason="REQUESTED",
            basis_evidence=(),
            facts=(*facts, Fact(predicate="LINKED_LATER_SUCCESS", expected=want)),
        )
        for i, want in enumerate((True, False), 1)
    )
    a, b = evaluate(CATALOG, h, inv, ACCOUNT)
    assert (a.status, b.status) == expected
    assert a.conditions[0] == b.conditions[0]
    if linked:
        success = StageEvidenceRef(stage=2, kind="events", key="event-6")
        assert success in a.supporting_evidence and success in b.contradicting_evidence
        assert all(int(ref.key.split("-")[-1]) <= 6 for ref in a.supporting_evidence)
        assert not b.missing_evidence
    elif complete:
        assert a.conditions[1].observed is False and a.conditions[1].met is False
        assert b.conditions[1].observed is False and b.conditions[1].met is True
        assert not a.contradicting_evidence and not a.missing_evidence
    else:
        assert a.conditions[1].observed is b.conditions[1].observed is None
        assert a.missing_evidence == b.missing_evidence == ("LINKED_LATER_SUCCESS",)


@pytest.mark.parametrize(
    ("budget", "conflict", "wanted"),
    [
        (6, False, "COMPLETE"),
        (1, False, "PARTIAL"),
        (6, True, "FAILED"),
    ],
)
def test_two_stage_budget_and_conflict(monkeypatch, budget, conflict, wanted):
    from test_int10d_evidence_planning import network, seeded_alert, stage
    from test_int10d_hypothesis_generation import Mock, reply, service
    from test_int10d_hypothesis_generation import draft as llm_draft

    from soc_graphrag.modules.retrieval_execution.models import ObjectiveResult

    case = network()
    query, anchor, _ = case
    mock = Mock(
        reply(
            llm_draft(("APPROVED_ALERT_SIGNATURE", True), ("EC01_MATCHING_FLOW", True))
        )
    )
    orchestrator = InvestigationOrchestrator(
        lambda _: query,
        SimpleNamespace(
            context={"target_id": str(query.request.context.graph_target_id)}
        ),
        generate_hypotheses=service(mock).generate,
        budget=RetrievalBudget(max_tool_calls=budget),
    )
    calls = []

    def retrieve(number, planned, planner, diagnostics=()):
        calls.append(planner.budget.max_tool_calls)
        event = seeded_alert(case)
        e = (
            event._replace(props=event.props | {"analytic_name": "changed"})
            if number == 2 and conflict
            else event
        )
        flow = row(
            2, "flow", observed_ips=[IP.value], sensor_scope=anchor.constraints.scope
        )
        pairs = (
            {
                "pair": {
                    "rule": "EC.01",
                    "seed_record_id": event.ref.key,
                    "matched_record_id": flow.ref.key,
                    "outcome": "IDENTIFIER_MATCH_MS",
                    "physical_edge": False,
                }
            }
            if number == 2
            else {}
        )
        retrieved = stage(
            planned, events=(e, flow) if number == 2 else (e,), matches=pairs
        )
        results = tuple(
            ObjectiveResult(
                objective_id=s.objective_id,
                step_id=s.step_id,
                output=s.output,
                status="COMPLETE",
                evidence=rs.evidence
                if getattr(s.parameters, "filters", None)
                and s.parameters.filters.source_event_type == "alert"
                or s.output is Output.CORRELATIONS
                else (),
            )
            for s, rs in zip(
                retrieved.plan.steps, retrieved.execution.steps, strict=True
            )
        )
        exe = retrieved.execution.model_copy(update={"objectives": results})
        return retrieved.model_copy(
            update={"number": number, "execution": exe, "diagnostics": diagnostics}
        )

    monkeypatch.setattr(orchestrator, "_retrieve", retrieve)
    result = orchestrator.run(query.request)
    assert result.status == wanted
    assert calls == ([6, 2] if budget == 6 else [1])
    assert result.tool_calls == budget
    assert result.additional_llm_calls == len(mock.calls) == 1
    assert result.hypotheses[0].basis_evidence == (
        StageEvidenceRef(stage=1, kind="events", key="event-1"),
    )
    if conflict:
        assert result.diagnostics == ("CROSS_STAGE_EVIDENCE_CONFLICT",)
        assert not result.assessments
    elif budget == 6:
        assert result.assessments[0].status == "SUPPORTED"
        assert any(ref.stage == 2 for ref in result.assessments[0].supporting_evidence)
    else:
        assert result.assessments[0].status == "PARTIALLY_SUPPORTED"


@pytest.mark.parametrize(
    "missing",
    [{"host_scope": None}, {"record_time_ms": None}, {"scope_status": "MISSING_SCOPE"}],
)
def test_missing_auth_attributes_do_not_confirm_negative(missing):
    events = [row(i, "user_auth") for i in range(1, 5)] + [
        row(5, "user_auth", **missing)
    ]
    inv = SimpleNamespace(
        rows=lambda kind: tuple(
            e for e in events if e.props["source_event_type"] == kind
        ),
        complete={"user_auth", "ssh_login_accepted"},
    )
    h = Hypothesis(
        hypothesis_id="hypothesis-1",
        statement="Test absence of a failure sequence.",
        anchor_objective_id="seed",
        activation_reason="REQUESTED",
        basis_evidence=(),
        facts=(Fact(predicate="H03_FAILURE_CHAIN", expected=False),),
    )
    (result,) = evaluate(CATALOG, (h,), inv, ACCOUNT)
    assert (
        result.status == "INSUFFICIENT_EVIDENCE"
        and result.retrieval_coverage == "LIMITED"
    )
    assert result.conditions[0].observed is None and not result.supporting_evidence


def test_complete_ec01_unmatched_can_support_negative_without_fabricating_citation():
    alert = row(1, "alert", analytic_uid="2024364")
    inv = SimpleNamespace(
        rows=lambda kind: (alert,) if kind == "alert" else (),
        complete={"alert"},
        checked_alerts={alert.ref.key},
        correlations=(),
    )
    h = Hypothesis(
        hypothesis_id="hypothesis-1",
        statement="Test whether alerts lack a matched flow.",
        anchor_objective_id="seed",
        activation_reason="REQUESTED",
        basis_evidence=(),
        facts=(Fact(predicate="EC01_MATCHING_FLOW", expected=False),),
    )
    (result,) = evaluate(CATALOG, (h,), inv, IP)
    assert result.status == "SUPPORTED" and result.conditions[0].observed is False
    assert not result.supporting_evidence and not result.missing_evidence
