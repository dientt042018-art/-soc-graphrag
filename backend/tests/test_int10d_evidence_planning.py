from uuid import uuid4

import pytest
from test_int10d_evidence_reasoning import ACCOUNT, CATALOG, IP, context, draft, row

from soc_graphrag.modules.evidence_reasoning.models import (
    Fact,
    Hypothesis,
    RetrievalStage,
)
from soc_graphrag.modules.evidence_reasoning.objective_builder import (
    build,
    plan_supplementary,
)
from soc_graphrag.modules.evidence_reasoning.playbooks import FACT_CATALOG, FACT_TASKS
from soc_graphrag.modules.query_understanding.models import (
    Capability,
    Mode,
    QueryRequest,
)
from soc_graphrag.modules.query_understanding.service import (
    validate_investigation_objectives,
)
from soc_graphrag.modules.retrieval_execution.models import (
    BudgetUsage,
    CorrelationSeedResult,
    EvidenceRef,
    ExecutionResult,
    InvestigationEvidenceSet,
    StepResult,
)
from soc_graphrag.modules.retrieval_planning import RetrievalBudget, RetrievalPlanner

AUTH_CHAIN = "H03_FAILURE_CHAIN"
SUCCESS = "LINKED_LATER_SUCCESS"
FLOW = "EC01_MATCHING_FLOW"


def setup(subject=ACCOUNT, **authority):
    kind = "alert" if subject == IP else "user_auth"
    req = QueryRequest(
        question=f"Review observed activity for {subject.value} and other-account.",
        context=context(**authority),
    )
    query = validate_investigation_objectives(req, (draft(kind, subject),))
    return query, query.objectives[0], subject


def hypothesis(anchor, *facts, name="generated-alternative"):
    return Hypothesis(
        hypothesis_id=name,
        statement="A testable observation requiring evidence.",
        anchor_objective_id=anchor.objective_id,
        activation_reason="REQUESTED",
        basis_evidence=(),
        facts=tuple(
            Fact(predicate=predicate, expected=expected)
            for predicate, expected in facts
        ),
    )


def supplementary(case, facts, stages=(), budget=None):
    query, anchor, subject = case
    return plan_supplementary(
        query, anchor, subject, facts, stages, RetrievalPlanner(budget), catalog=CATALOG
    )


def stage(
    query, *, events=(), statuses=None, seeds=(), matches=None, **execution_overrides
):
    plan = RetrievalPlanner().plan(query).plan
    matched = matches or {}
    refs = tuple(
        EvidenceRef(kind="events", key=e.ref.key)
        for e in events
        if e.props["source_event_type"] != "flow"
    )
    steps = tuple(
        StepResult(
            step_id=step.step_id,
            objective_id=step.objective_id,
            operation=step.parameters.operation,
            status=value,
            tool_calls=1,
            evidence=refs
            if step.parameters.operation == "FindEvents"
            else tuple(EvidenceRef(kind="correlations", key=key) for key in matched),
            correlation_seeds=seeds
            if step.parameters.operation == "CorrelateEvent"
            else (),
        )
        for step, value in zip(
            plan.steps, statuses or ["COMPLETE"] * len(plan.steps), strict=True
        )
    )
    trust = query.request.context
    return RetrievalStage(
        number=1,
        plan=plan,
        execution=ExecutionResult(
            **(
                {
                    "status": "PARTIAL"
                    if any(s.status == "PARTIAL" for s in steps)
                    else "COMPLETE",
                    "mode": trust.mode,
                    "environment_id": str(trust.environment_id),
                    "graph_target_id": str(trust.graph_target_id),
                    "evidence_set": InvestigationEvidenceSet(
                        events={e.ref.key: {"props": e.props} for e in events},
                        provenance={
                            e.ref.key: {
                                "raw_references": [{"raw_record_id": next(iter(e.raw))}]
                            }
                            for e in events
                        },
                        correlations=matched,
                    ),
                    "steps": steps,
                    "budget": BudgetUsage(tool_calls=len(steps), max_tool_calls=100),
                }
                | execution_overrides
            )
        ),
    )


def assert_find(query, *types):
    plan = RetrievalPlanner().plan(query).plan
    assert [step.parameters.filters.source_event_type for step in plan.steps] == list(
        types
    )
    return plan


def test_catalog_mapping_and_alternative_hypotheses_deduplicate_with_real_plan():
    assert FACT_TASKS == {
        "APPROVED_ALERT_SIGNATURE": ("alert",),
        FLOW: ("alert", "alert_flow"),
        "DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW": ("http_request",),
        "INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW": ("user_auth",),
        AUTH_CHAIN: ("user_auth",),
        SUCCESS: ("user_auth", "ssh_login_accepted"),
    }
    assert FACT_TASKS.keys() == FACT_CATALOG.keys()
    case = setup()
    query, anchor, _ = case
    facts = (
        hypothesis(
            anchor, (AUTH_CHAIN, True), (SUCCESS, True), name="positive-variant"
        ),
        hypothesis(
            anchor, (AUTH_CHAIN, True), (SUCCESS, False), name="negative-variant"
        ),
    )
    new, notes = supplementary(case, facts)
    assert not notes and new.request == query.request
    assert_find(new, "user_auth", "ssh_login_accepted")
    assert facts[1].facts[1].expected is False
    new, notes = supplementary(case, facts, (stage(query),))
    assert not notes
    assert_find(new, "ssh_login_accepted")


@pytest.mark.parametrize(
    "difference", ["source", "scope", "subject", "time", "status", "target"]
)
def test_previous_read_must_match_effective_authority_and_all_statuses(difference):
    env, source, other_source = uuid4(), uuid4(), uuid4()
    prefix = f"ds02:{env}:{'a' * 64}:host:"
    scope, other_scope = prefix + "one", prefix + "two"
    case = setup(environment_id=env, allowed_scopes=(scope, other_scope))
    query, anchor, subject = case
    request = query.request.model_copy(
        update={
            "question": f"Review {subject.value} and other-account, sources {source} and {other_source}, "
            f"scopes {scope} and {other_scope}, from 1970-01-01T00:00:00.100Z.",
        }
    )
    constraints = anchor.constraints.model_copy(
        update={"source_id": source, "scope": scope, "start_ms": 100}
    )
    query = validate_investigation_objectives(
        request, (anchor.model_copy(update={"constraints": constraints}),)
    )
    anchor = query.objectives[0]
    changed = {
        "source": {"source_id": other_source},
        "scope": {"scope": other_scope},
        "time": {"start_ms": 200},
        "status": {"status_id": 2},
    }.get(difference, {})
    subjects = (
        (subject.model_copy(update={"value": "other-account"}),)
        if difference == "subject"
        else (subject,)
    )
    old_objective = anchor.model_copy(
        update={
            "constraints": constraints.model_copy(update=changed),
            "subjects": subjects,
        }
    )
    prior_request = (
        query.request.model_copy(
            update={"question": query.request.question.replace(".100Z", ".200Z")}
        )
        if difference == "time"
        else query.request
    )
    prior = validate_investigation_objectives(prior_request, (old_objective,))
    pins = {"graph_target_id": str(uuid4())} if difference == "target" else {}
    new, notes = supplementary(
        (query, anchor, subject),
        (hypothesis(anchor, (AUTH_CHAIN, True)),),
        (stage(prior, **pins),),
    )
    assert not notes
    actual = assert_find(new, "user_auth").steps[0].parameters.filters
    assert (actual.source_id, actual.scope, actual.start_ms, actual.status_id) == (
        str(source),
        scope,
        100,
        None,
    )
    assert actual.observed_account == subject.value


def test_partial_equivalent_read_does_not_repeat_and_preserves_other_tasks():
    case = setup()
    query, anchor, _ = case
    prior = stage(query, statuses=["PARTIAL"], events=[row(1, "user_auth")])
    planned, notes = supplementary(
        case, (hypothesis(anchor, (SUCCESS, False)),), (prior,)
    )
    assert notes == ("user_auth:RETRIEVAL_INCOMPLETE",)
    assert_find(planned, "ssh_login_accepted")
    assert supplementary(case, (hypothesis(anchor, (AUTH_CHAIN, True)),), (prior,)) == (
        None,
        ("user_auth:RETRIEVAL_INCOMPLETE",),
    )
    assert supplementary(
        case, (hypothesis(anchor, (AUTH_CHAIN, False)),), (stage(query),)
    ) == (None, ())
    assert supplementary(case, ()) == (None, ())


def network(**context_options):
    env = uuid4()
    scope = f"ds02:{env}:{'b' * 64}:sensor:test"
    return setup(
        IP,
        environment_id=env,
        selected_scope=scope,
        allowed_scopes=(scope,),
        **context_options,
    )


def seeded_alert(case, uid="2024364"):
    return row(
        1,
        "alert",
        analytic_uid=uid,
        observed_ips=[IP.value],
        sensor_scope=case[1].constraints.scope,
    )


def test_ec01_typed_binding_rebuilds_seed_inside_current_plan():
    case = network()
    query, anchor, _ = case
    prior = stage(query, events=[seeded_alert(case)])
    planned, notes = supplementary(case, (hypothesis(anchor, (FLOW, True)),), (prior,))
    assert not notes
    seed, correlate = RetrievalPlanner().plan(planned).plan.steps
    assert seed.parameters.filters.source_event_type == "alert"
    assert correlate.parameters.rule == "EC.01"
    assert correlate.dependencies == (seed.step_id,)
    binding = correlate.input_bindings[0]
    assert (binding.result_type, binding.argument, binding.upstream_step_id) == (
        "EVENTS",
        "record_id",
        seed.step_id,
    )
    assert correlate.parameters.seed_filter.scope == anchor.constraints.scope


@pytest.mark.parametrize(
    "outcome", ["UNMATCHED", "MATCHED", "UNCHECKED", "MISSING_MATCH"]
)
def test_ec01_completion_depends_on_verified_seed_and_pair_not_only_event_presence(
    outcome,
):
    case = network()
    query, anchor, subject = case
    old, _ = build(
        query,
        anchor,
        subject,
        ("alert", "alert_flow"),
        RetrievalPlanner(),
        include_base=False,
    )
    alert = seeded_alert(case)
    flow = row(
        2, "flow", observed_ips=[IP.value], sensor_scope=anchor.constraints.scope
    )
    seeds = (
        CorrelationSeedResult(
            record_id=alert.ref.key,
            rule="EC.01",
            status="MATCHED" if outcome == "MISSING_MATCH" else outcome,
            complete=outcome != "UNCHECKED",
        ),
    )
    matches = (
        {
            "pair": {
                "rule": "EC.01",
                "outcome": "IDENTIFIER_MATCH_MS",
                "seed_record_id": alert.ref.key,
                "matched_record_id": flow.ref.key,
                "physical_edge": False,
            }
        }
        if outcome == "MATCHED"
        else {}
    )
    old_stage = stage(
        old,
        events=[alert, flow],
        seeds=seeds,
        matches=matches,
        statuses=["COMPLETE", "PARTIAL" if outcome == "UNCHECKED" else "COMPLETE"],
    )
    expected = (
        ()
        if outcome in ("UNMATCHED", "MATCHED")
        else ("alert_flow:RETRIEVAL_INCOMPLETE",)
    )
    assert supplementary(case, (hypothesis(anchor, (FLOW, False)),), (old_stage,)) == (
        None,
        expected,
    )


def test_no_seed_respects_verified_empty_or_missing_signature():
    case = network()
    query, anchor, _ = case
    h = (hypothesis(anchor, (FLOW, True)),)
    assert supplementary(case, h, (stage(query),)) == (
        None,
        ("alert_flow:SEED_REQUIRED",),
    )
    prior = stage(query, events=[seeded_alert(case, uid=None)])
    assert supplementary(case, h, (prior,)) == (
        None,
        ("alert_flow:SEED_SIGNATURE_UNAVAILABLE", "alert_flow:SEED_REQUIRED"),
    )


def test_planner_denies_ec01_without_correlation_capability_and_keeps_useful_alert():
    case = network(capabilities=frozenset({Capability.FIND_EVENTS}))
    query, anchor, _ = case
    h = (hypothesis(anchor, (FLOW, True)),)
    planned, notes = supplementary(case, h)
    assert_find(planned, "alert")
    assert notes == ("alert_flow:REQUIRED_OPERATION_NOT_AUTHORIZED",)
    prior = stage(query, events=[seeded_alert(case)])
    assert supplementary(case, h, (prior,)) == (None, notes)


def test_source_limited_ec01_does_not_expand_authority():
    source = uuid4()
    case = network(selected_source_id=source)
    _, anchor, _ = case
    planned, notes = supplementary(case, (hypothesis(anchor, (FLOW, True)),))
    assert_find(planned, "alert")
    assert planned.objectives[0].constraints.source_id == source
    assert notes == ("alert_flow:CORRELATION_CANDIDATE_SOURCE_FILTER_UNSUPPORTED",)


@pytest.mark.parametrize(
    ("budget", "diagnostic"),
    [
        (RetrievalBudget(max_objectives=1), "alert_flow:OBJECTIVE_BUDGET"),
        (
            RetrievalBudget(max_tool_calls=1),
            "alert_flow:RETRIEVAL_CALL_BUDGET_EXCEEDED",
        ),
    ],
)
def test_budget_keeps_only_useful_partial_work(budget, diagnostic):
    case = network()
    query, anchor, _ = case
    h = (hypothesis(anchor, (FLOW, True)),)
    planned, notes = supplementary(case, h, budget=budget)
    assert notes == (diagnostic,)
    assert_find(planned, "alert")
    assert supplementary(
        case, h, (stage(query, events=[seeded_alert(case)]),), budget
    ) == (None, notes)


def test_conflicting_anchor_or_subject_does_not_contaminate_valid_plan():
    case = setup()
    query, anchor, subject = case
    wrong = hypothesis(
        anchor.model_copy(update={"objective_id": "foreign"}), (AUTH_CHAIN, True)
    )
    mismatched = hypothesis(anchor, (FLOW, True))
    good = hypothesis(anchor, (AUTH_CHAIN, True))
    planned, notes = supplementary(case, (wrong, mismatched, good))
    assert notes == ("HYPOTHESIS_ANCHOR_MISMATCH", "HYPOTHESIS_SUBJECT_MISMATCH")
    assert_find(planned, "user_auth")
    assert plan_supplementary(
        query.model_copy(update={"mode": Mode.QUERY}),
        anchor,
        subject,
        (good,),
        (),
        RetrievalPlanner(),
    ) == (
        None,
        ("INVESTIGATION_MODE_REQUIRED",),
    )


def test_equivalent_completed_read_with_missing_attributes_is_a_limit_not_a_retry():
    case = setup()
    query, anchor, _ = case
    old = stage(query, events=[row(1, "user_auth", status_id=None)])
    assert supplementary(case, (hypothesis(anchor, (AUTH_CHAIN, True)),), (old,)) == (
        None,
        ("user_auth:EVIDENCE_FIELDS_MISSING",),
    )


def test_evidence_planning_performs_no_execution_evaluation_or_llm_call(monkeypatch):
    from soc_graphrag.infrastructure.llm import GeminiClient
    from soc_graphrag.modules.evidence_reasoning import evaluator
    from soc_graphrag.modules.retrieval_execution import RetrievalExecutor

    def unexpected(*args, **kwargs):
        pytest.fail("Planning invoked a side-effecting stage")

    monkeypatch.setattr(GeminiClient, "generate", unexpected)
    monkeypatch.setattr(RetrievalExecutor, "execute", unexpected)
    monkeypatch.setattr(evaluator, "evaluate", unexpected)
    case = setup()
    _, anchor, _ = case
    planned, notes = supplementary(case, (hypothesis(anchor, (SUCCESS, True)),))
    assert (
        not notes
        and assert_find(planned, "user_auth", "ssh_login_accepted").budget.max_llm_calls
        == 0
    )


def test_different_time_in_another_objective_is_not_copied_or_silently_removed():
    query, seed, subject = setup()
    request = query.request.model_copy(
        update={
            "question": (
                "Review analyst from 1970-01-01T00:00:00.100Z to 1970-01-01T00:00:00.150Z "
                "and from 1970-01-01T00:00:00.200Z to 1970-01-01T00:00:00.250Z."
            ),
        }
    )
    anchor = seed.model_copy(
        update={
            "constraints": seed.constraints.model_copy(
                update={"start_ms": 100, "end_ms": 150}
            ),
        }
    )
    other = seed.model_copy(
        update={
            "objective_id": "other-auth",
            "constraints": seed.constraints.model_copy(
                update={"start_ms": 200, "end_ms": 250}
            ),
        }
    )
    query = validate_investigation_objectives(request, (anchor, other))
    anchor = query.objectives[0]
    planned, notes = supplementary(
        (query, anchor, subject), (hypothesis(anchor, (AUTH_CHAIN, True)),)
    )
    assert planned is not None and not notes
    plan = assert_find(planned, "user_auth")
    filters = plan.steps[0].parameters.filters
    assert (filters.start_ms, filters.end_ms) == (100, 150)
    independent = query.objectives[1].constraints
    assert (independent.start_ms, independent.end_ms) == (200, 250)
    assert RetrievalPlanner().verify_plan(plan, planned).status == "READY"


def test_observed_basis_must_come_from_initial_anchor_result():
    from soc_graphrag.modules.evidence_reasoning.models import StageEvidenceRef
    from soc_graphrag.modules.retrieval_execution.models import ObjectiveResult

    case = setup()
    query, anchor, _ = case
    event = row(1, "user_auth")
    prior = stage(query, events=[event])
    result = ObjectiveResult(
        objective_id=anchor.objective_id,
        step_id=prior.plan.steps[0].step_id,
        output="EVENTS",
        status="COMPLETE",
        evidence=(EvidenceRef(kind="events", key=event.ref.key),),
    )
    prior = prior.model_copy(
        update={
            "execution": prior.execution.model_copy(update={"objectives": (result,)})
        }
    )

    def observed(key):
        original = hypothesis(anchor, (AUTH_CHAIN, True))
        return Hypothesis.model_validate(
            original.model_dump()
            | {
                "activation_reason": "OBSERVED",
                "basis_evidence": (StageEvidenceRef(stage=1, kind="events", key=key),),
            }
        )

    assert supplementary(case, (observed(event.ref.key),), (prior,)) == (None, ())
    assert supplementary(case, (observed("other-anchor-event"),), (prior,)) == (
        None,
        ("HYPOTHESIS_BASIS_OUTSIDE_ANCHOR",),
    )
    other_subject = ACCOUNT.model_copy(update={"value": "other-account"})
    other_query = validate_investigation_objectives(
        query.request, (anchor.model_copy(update={"subjects": (other_subject,)}),)
    )
    reused_id = prior.model_copy(
        update={"plan": RetrievalPlanner().plan(other_query).plan}
    )
    assert supplementary(case, (observed(event.ref.key),), (reused_id,)) == (
        None,
        ("HYPOTHESIS_BASIS_OUTSIDE_ANCHOR",),
    )
