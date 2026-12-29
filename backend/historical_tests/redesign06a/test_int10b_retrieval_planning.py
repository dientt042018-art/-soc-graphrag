from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from pydantic import ValidationError
from test_int10a_query_understanding import (
    literal,
    objective,
    ready,
    reference,
    request,
    run,
)

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.modules.graph_retrieval import (
    PlanStatus,
    RetrievalBudget,
    RetrievalPlan,
    RetrievalPlanner,
)
from soc_graphrag.modules.graph_retrieval.retrieval import (
    AggregateEvents,
    CorrelateEvent,
    ExpandEntity,
    FindEntities,
    FindEvents,
    GetEvent,
    InspectEvidence,
)
from soc_graphrag.modules.graphrag.business_evaluation import (
    OracleClient,
    load_corpus,
)
from soc_graphrag.modules.graphrag.query_models import Capability, Mode
from soc_graphrag.modules.graphrag.query_understanding import QueryUnderstandingService

FIXTURE = PROJECT_ROOT / "resources/query_understanding/soc_business_evaluation_v2.json"
PLANNER = RetrievalPlanner()


@pytest.fixture(scope="module")
def cases():
    return {c.case_id: c for c in load_corpus(FIXTURE).cases}


def query(case):
    return QueryUnderstandingService(
        OracleClient(case.oracle.model_dump_json())
    ).understand(case.request)


def plan(case):
    result = PLANNER.plan(query(case))
    assert result.status is PlanStatus.READY, result
    return result.plan


@pytest.mark.parametrize(
    ("case_id", "operation", "limit"),
    [
        ("U01", AggregateEvents, None),
        ("U02", FindEvents, 50),
        ("U03", FindEvents, 1),
        ("U07", CorrelateEvent, None),
        ("U10", AggregateEvents, None),
        ("U15", ExpandEntity, 50),
        ("U28", FindEntities, 50),
        ("U31", GetEvent, None),
    ],
)
def test_operation_mapping_from_approved_objectives(cases, case_id, operation, limit):
    step = plan(cases[case_id]).steps[-1]
    assert step.operation == operation.__name__
    assert step.request_type is operation
    assert step.page_size == limit


@pytest.mark.parametrize(
    ("output", "operation"),
    [
        ("EVENTS", GetEvent),
        ("OBSERVATIONS", GetEvent),
        ("EVIDENCE_DETAILS", InspectEvidence),
    ],
)
def test_unrestricted_literal_event_id(output, operation):
    event_id = str(uuid5(NAMESPACE_URL, "synthetic-event"))
    req = request(f"Inspect {event_id}.")
    doc = ready(objective(expected=output, subjects=[literal(event_id, "EVENT_ID")]))
    result = PLANNER.plan(run(doc, req))
    assert result.status is PlanStatus.READY
    assert result.plan.steps[0].request_type is operation
    assert result.plan.steps[0].parameters.record_id == event_id
    if output == "EVIDENCE_DETAILS":
        assert result.plan.steps[0].parameters.raw_ordinal is None


@pytest.mark.parametrize("output", ["EVENTS", "EXISTS", "COUNT"])
def test_literal_entity_id_is_not_an_observed_value(output):
    eid = "a" * 64
    req = request(f"Use entity {eid}.")
    doc = ready(objective(expected=output, subjects=[literal(eid, "ENTITY_ID")]))
    result = PLANNER.plan(run(doc, req))
    assert result.status is PlanStatus.READY
    step = result.plan.steps[0]
    assert step.parameters.entity_id == eid
    assert step.parameters.filters.observed_ip is None
    assert step.request_type is (AggregateEvents if output == "COUNT" else ExpandEntity)


def test_observed_literal_never_becomes_an_entity_id(cases):
    single = plan(cases["U02"]).steps[0]
    assert (
        single.operation == "FindEvents"
        and single.parameters.filters.observed_ip == "172.19.131.174"
    )
    discovery, alert, http = plan(cases["U15"]).steps
    assert discovery.parameters.value == "172.19.131.174"
    assert discovery.parameters.entity_type == "IPAddress"
    for step in (alert, http):
        binding = step.input_bindings[0]
        assert (
            binding.cardinality == "FOR_EACH"
            and binding.upstream_step_id == discovery.step_id
        )
        assert binding.result_field == "data.entities[].props.entity_id"
        assert (
            step.parameters.entity_id is None
            and step.parameters.pin_to_bound_identity_scope
        )
        assert step.parameters.filters.observed_ip is None
        assert step.max_seed_ids == 50


def test_preserves_auth_time_and_independent_subjects(cases):
    case = cases["U34"]
    result = plan(case)
    assert (
        result.context == case.request.context
        and result.context.mode is Mode.INVESTIGATION
    )
    ssh, audit = result.steps
    assert not ssh.dependencies and not audit.dependencies
    one, two = ssh.parameters.filters, audit.parameters.filters
    assert one.observed_account == "jhall" and two.observed_account is None
    assert two.status_id == 2 and one.status_id is None
    assert (
        one.source_event_type == "ssh_login_accepted"
        and two.source_event_type == "user_auth"
    )
    assert one.scope == two.scope == case.request.context.selected_scope
    assert (two.start_ms, two.end_ms) == (
        case.request.time.start_ms,
        case.request.time.end_ms,
    )
    assert two.start_ms == one.start_ms and two.end_ms == one.end_ms
    source = plan(cases["U04"]).steps[0].parameters
    assert source.filters.source_id == str(
        cases["U04"].request.context.selected_source_id
    )
    assert source.filters.start_ms is None and source.filters.end_ms is None


def test_correlation_requires_same_scope_at_both_endpoints(cases):
    for case_id, required in (
        ("U07", ("sensor_scope",)),
        ("U33", ("host_scope", "account_observation_scope")),
    ):
        case = cases[case_id]
        steps = plan(case).steps
        match = steps[1]
        assert match.parameters.seed_scope_fields == required
        assert (
            match.parameters.verify_both_endpoints and not match.parameters.causal_proof
        )
        assert match.parameters.seed_filter.scope == case.request.context.selected_scope
        assert match.parameters.seed_filter.start_ms == case.request.time.start_ms
        assert match.input_bindings[0].result_field == "data.events[].props.record_id"
    details = steps[-1]
    assert (
        details.operation == "GetEvent"
        and details.parameters.projection == "OBSERVATIONS"
    )
    assert details.dependencies == (steps[0].step_id,)


def test_unprovable_correlation_type_and_source_are_blocked(cases):
    case = cases["U07"]
    role_draft = case.oracle.model_dump(mode="json", exclude_none=True)
    role_draft["objectives"][1]["constraints"]["relationship_role"] = "SOURCE_IP"
    role_query = run(role_draft, case.request)
    assert (
        PLANNER.plan(role_query).reason
        == "CORRELATION_RELATIONSHIP_ROLE_FILTER_UNSUPPORTED"
    )
    draft = case.oracle.model_dump(mode="json", exclude_none=True)
    draft["objectives"][0]["constraints"].clear()
    unknown_type = run(draft, case.request)
    assert PLANNER.plan(unknown_type).reason == "CORRELATION_SEED_TYPE_NOT_PROVEN"
    context = case.request.context.model_copy(update={"selected_source_id": uuid4()})
    constrained = run(
        case.oracle.model_dump(mode="json", exclude_none=True),
        case.request.model_copy(update={"context": context}),
    )
    assert (
        PLANNER.plan(constrained).reason
        == "CORRELATION_CANDIDATE_SOURCE_FILTER_UNSUPPORTED"
    )


def test_correlation_wont_use_unrelated_identity_scope(cases):
    case = cases["U07"]
    host = cases["U34"].request.context.selected_scope
    context = case.request.context.model_copy(
        update={"allowed_scopes": (host,), "selected_scope": host}
    )
    result = run(
        case.oracle.model_dump(mode="json", exclude_none=True),
        case.request.model_copy(update={"context": context}),
    )
    assert (
        PLANNER.plan(result).reason
        == "CORRELATION_CANNOT_GUARANTEE_BOTH_ENDPOINT_SCOPES"
    )


def test_scope_partitions_for_entities_and_single_aggregate_for_scope_union(cases):
    case = cases["U28"]
    host_a = cases["U22"].request.context.selected_scope
    host_b = cases["U24"].request.context.selected_scope
    scopes = tuple(
        scope.replace(":host:", ":host-account-label:") for scope in (host_a, host_b)
    )
    context = case.request.context.model_copy(update={"allowed_scopes": scopes})
    request_ = case.request.model_copy(update={"context": context})
    discovery = run(
        case.oracle.model_dump(mode="json", exclude_none=True), request_
    )
    assert PLANNER.plan(discovery).plan.steps[0].parameters.scopes == scopes
    mixed = context.model_copy(update={"allowed_scopes": (*scopes, host_a)})
    mixed_request = case.request.model_copy(update={"context": mixed})
    mixed_discovery = run(
        case.oracle.model_dump(mode="json", exclude_none=True), mixed_request
    )
    assert PLANNER.plan(mixed_discovery).plan.steps[0].parameters.scopes == scopes
    assert (
        RetrievalPlanner(RetrievalBudget(max_tool_calls=1)).plan(discovery).reason
        == "RETRIEVAL_CALL_BUDGET_EXCEEDED"
    )
    counted = run(ready(objective(expected="COUNT")), request_)
    (step,) = PLANNER.plan(counted).plan.steps
    assert step.operation == "AggregateEvents"
    assert step.parameters.filters.scopes == scopes
    assert step.parameters.filters.scope is None
    unrelated = case.request.context.model_copy(
        update={"allowed_scopes": (host_a,), "selected_scope": host_a}
    )
    mismatch = run(
        case.oracle.model_dump(mode="json", exclude_none=True),
        case.request.model_copy(update={"context": unrelated}),
    )
    assert (
        PLANNER.plan(mismatch).reason == "ENTITY_TYPE_AND_IDENTITY_SCOPE_NOT_COMPATIBLE"
    )


def test_source_allowlist_cannot_be_widened():
    one, two = uuid4(), uuid4()
    doc = ready(objective(fields={"source_event_type": "dns"}))
    single = request(allow_all_sources=False, allowed_source_ids=(one,))
    assert PLANNER.plan(run(doc, single)).plan.steps[
        0
    ].parameters.filters.source_id == str(one)
    multi = request(allow_all_sources=False, allowed_source_ids=(one, two))
    (step,) = PLANNER.plan(run(doc, multi)).plan.steps
    assert step.parameters.filters.source_ids == (str(one), str(two))
    assert step.parameters.filters.source_id is None


def test_scope_from_another_environment_is_blocked(cases):
    case = cases["U22"]
    context = case.request.context.model_copy(update={"environment_id": uuid4()})
    candidate = run(
        case.oracle.model_dump(mode="json", exclude_none=True),
        case.request.model_copy(update={"context": context}),
    )
    assert PLANNER.plan(candidate).reason == "UNVERIFIED_OR_FOREIGN_SCOPE"


def test_filtered_direct_event_lookup_and_missing_capability_block():
    event_id = str(uuid5(NAMESPACE_URL, "test-fixture"))
    draft = ready(
        objective(expected="EVENTS", subjects=[literal(event_id, "EVENT_ID")])
    )
    constrained = request(f"Read {event_id}", selected_source_id=uuid4())
    assert (
        PLANNER.plan(run(draft, constrained)).reason
        == "LITERAL_EVENT_LOOKUP_CANNOT_ENFORCE_FILTERS"
    )
    denied = request(
        f"Read {event_id}", capabilities=frozenset({Capability.FIND_EVENTS})
    )
    assert (
        PLANNER.plan(run(draft, denied)).reason == "REQUIRED_OPERATION_NOT_AUTHORIZED"
    )
    allowed = request(
        f"Read {event_id}", capabilities=frozenset({Capability.GET_EVENT})
    )
    result = run(draft, allowed)
    assert result.status == "READY"
    assert PLANNER.plan(result).plan.steps[0].operation == "GetEvent"


def test_event_reference_uses_get_event_even_without_find_events_permission():
    event_id = str(uuid5(NAMESPACE_URL, "detail-seed"))
    req = request(
        f"Read {event_id} and retrieve its detail.",
        capabilities=frozenset({Capability.GET_EVENT}),
    )
    result = run(
        ready(
            objective("detail", subjects=[reference("seed")]),
            objective("seed", subjects=[literal(event_id, "EVENT_ID")]),
        ),
        req,
    )
    planned = PLANNER.plan(result)
    assert planned.status is PlanStatus.READY
    seed, detail = planned.plan.steps
    assert seed.operation == detail.operation == "GetEvent"
    assert detail.dependencies == ("seed",)
    assert detail.input_bindings[0].upstream_step_id == "seed"


def test_planner_preserves_observed_hostname_as_an_entity_filter():
    draft = ready(objective(subjects=[literal("node.example", "HOSTNAME")]))
    result = run(draft, request("Find events observing node.example."))
    assert result.status == "READY"
    plan = PLANNER.plan(result).plan
    condition, = plan.steps[0].parameters.filters.entity_filters
    assert (condition.entity_type, condition.value, condition.role) == (
        "Device", "node.example", None,
    )


def test_observed_username_needs_neither_time_nor_physical_role():
    req = request("Find authentication events recording account dana.")
    subject = literal("dana", "USERNAME")
    draft = objective(fields={"class_uid": 3002}, subjects=[subject])
    planned = PLANNER.plan(run(ready(draft), req))
    assert planned.status is PlanStatus.READY
    filters = planned.plan.steps[0].parameters.filters
    assert filters.observed_account == "dana"
    assert filters.class_uid == 3002 and filters.source_event_type is None
    assert filters.start_ms is None and filters.end_ms is None
    assert not filters.entity_filters

    qualified = subject | {"relationship_role": "ACTOR_ACCOUNT"}
    draft = objective(fields={"class_uid": 3002}, subjects=[qualified])
    actor_plan = PLANNER.plan(run(ready(draft), request("Find events with dana as actor.")))
    assert actor_plan.status is PlanStatus.READY
    actor_filter = actor_plan.plan.steps[0].parameters.filters
    assert actor_filter.observed_account is None
    assert actor_filter.entity_filters[0].role == "ACTOR_ACCOUNT"


def test_redundant_bound_entity_type_preserves_the_existing_operation():
    req = request("Find accounts and their events.")
    seed = objective("account", fields={"entity_type": "Account"}, expected="ENTITIES")
    consumer = objective("activity", subjects=[reference("account")])
    baseline = PLANNER.plan(run(ready(seed, consumer), req))
    assert baseline.status is PlanStatus.READY
    consumer["constraints"] = {}
    consumer["constraints"]["entity_type"] = "Account"
    assert PLANNER.plan(run(ready(seed, consumer), req)) == baseline
    consumer["constraints"]["entity_type"] = "Device"
    assert (
        PLANNER.plan(run(ready(seed, consumer), req)).reason
        == "ENTITY_SEED_TYPE_MISMATCH"
    )
    consumer["subjects"] = []
    assert (
        PLANNER.plan(run(ready(seed, consumer), req)).reason
        == "EVENT_ENTITY_TYPE_FILTER_UNSUPPORTED"
    )


def test_distinct_typed_dependencies_still_require_single_binding():
    result = run(
        ready(
            objective("alerts", fields={"source_event_type": "alert"}),
            objective("dns", fields={"source_event_type": "dns"}),
            objective("detail", subjects=[reference("dns"), reference("alerts")]),
        )
    )
    assert result.status == "INVALID_OUTPUT"
    assert result.reason == "DEPENDENCY_REQUIRES_SINGLE_TYPED_REFERENCE"


def test_exact_aggregate_never_sums_over_multiple_bound_entities(cases):
    case = cases["U37"]
    draft = case.oracle.model_dump(mode="json", exclude_none=True)
    draft["objectives"][1]["expected_output"] = "COUNT"
    result = run(draft, case.request)
    assert result.status == "UNSUPPORTED"
    assert result.reason == "UNSUPPORTED_CAPABILITY"
    grouped = plan(cases["U10"]).steps[0].parameters
    assert grouped.group_by == "source_event_type" and grouped.max_events == 1000
    assert grouped.filters.class_uid is None and grouped.filters.source_event_type is None


def test_invalid_ready_result_order_normalization_and_plan_tampering(cases):
    result = query(cases["U07"])
    forged = result.model_copy(update={"contract_version": "soc.untrusted"})
    assert PLANNER.plan(forged).reason == "INVALID_QUERY_CONTRACT"
    stale = result.model_copy(
        update={"execution_order": tuple(reversed(result.execution_order))}
    )
    assert PLANNER.plan(stale).status is PlanStatus.INVALID_PLAN
    case = cases["U34"]
    result = query(case)
    wrong = result.model_copy(
        update={
            "request": result.request.model_copy(
                update={
                    "time": result.request.time.model_copy(
                        update={"end_ms": result.request.time.end_ms + 1},
                    )
                }
            )
        }
    )
    assert PLANNER.plan(wrong).reason == "TIME_OUTSIDE_REQUEST"
    original = plan(case)
    decoded = RetrievalPlan.model_validate_json(original.model_dump_json())
    assert PLANNER.verify_plan(decoded, result).status is PlanStatus.READY
    changed = decoded.model_copy(
        update={
            "context": decoded.context.model_copy(update={"graph_target_id": uuid4()})
        }
    )
    assert PLANNER.verify_plan(changed, result).status is PlanStatus.INVALID_PLAN


def test_forward_or_invalid_type_binding_rejected_in_serialized_plan(cases):
    original = plan(cases["U07"])
    data = original.model_dump(mode="json")
    data["steps"].reverse()
    with pytest.raises(ValidationError, match="cyclic"):
        RetrievalPlan.model_validate(data)
    data = original.model_dump(mode="json")
    data["steps"][1]["input_bindings"][0]["argument"] = "entity_id"
    with pytest.raises(ValidationError, match="Binding argument"):
        RetrievalPlan.model_validate(data)


def test_budget_is_bound_to_read_sizes_and_incomplete_policy(cases):
    budget = RetrievalBudget(
        page_size=7, max_seed_ids=3, max_tool_calls=8, max_aggregate_events=35
    )
    planner = RetrievalPlanner(budget)
    p = planner.plan(query(cases["U07"])).plan
    assert p.budget.max_llm_calls == 0
    assert p.budget.on_budget_exhausted == "INCOMPLETE_NO_NEGATIVE_CONCLUSION"
    assert p.steps[0].page_size == 7 and p.steps[1].max_seed_ids == 3
    agg = planner.plan(query(cases["U01"])).plan.steps[0]
    assert agg.parameters.max_events == 35
    small = RetrievalPlanner(RetrievalBudget(max_objectives=1))
    assert (
        small.plan(query(cases["U07"])).reason == "RETRIEVAL_OBJECTIVE_BUDGET_EXCEEDED"
    )


@pytest.mark.parametrize("case_id", [f"U{i:02}" for i in range(1, 51)])
def test_full_business_corpus_typed_retrieval_coverage(cases, case_id):
    case = cases[case_id]
    input_result = query(case)
    result = PLANNER.plan(input_result)
    if case.oracle.status == "READY":
        assert result.status is PlanStatus.READY
        assert len(result.plan.steps) == len(case.oracle.objectives)
        assert PLANNER.verify_plan(result.plan, input_result).status is PlanStatus.READY
    else:
        assert result.status is PlanStatus.BLOCKED
        assert result.reason == case.oracle.reason and result.plan is None
