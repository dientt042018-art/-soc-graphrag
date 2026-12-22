"""Compile a validated QueryResult into an INT.09C retrieval plan, without I/O."""

from collections import defaultdict

from pydantic import ValidationError

from soc_graphrag.modules.evidence_access.graph import EventFilter
from soc_graphrag.modules.knowledge_graph.schema_v21 import (
    OBSERVED_SCOPE_KINDS,
    RELATIONSHIP_TARGETS,
    SchemaV21Error,
    _replay_token,
)
from soc_graphrag.modules.query_understanding.models import (
    Capability,
    Interpretation,
    LiteralSubject,
    Objective,
    ObjectiveSubject,
    Output,
    QueryResult,
    State,
    TrustedContext,
)
from soc_graphrag.modules.query_understanding.validator import (
    ENTITY_VALUE_TYPES,
    EVENT_TYPES,
    RULE_SEEDS,
    ObjectiveError,
    validate,
)

from .models import (
    AggregateEventsParameters,
    CorrelateEventParameters,
    ExpandEntityParameters,
    FindEntitiesParameters,
    FindEventsParameters,
    GetEventParameters,
    InputBinding,
    InspectEvidenceParameters,
    PlanResult,
    PlanStatus,
    RetrievalBudget,
    RetrievalPlan,
    RetrievalStep,
)

_EVENT_OUTPUTS = frozenset(
    {Output.EVENTS, Output.EXISTS, Output.COUNT, Output.GROUPED_COUNTS}
)
_RULE_SCOPE_FIELDS = {
    "EC.01": ("sensor_scope",),
    "EC.02": ("sensor_scope",),
    "EC.03-O": ("host_scope", "account_observation_scope"),
}
_SCOPE_FIELDS = {
    "sensor": "sensor_scope",
    "host": "host_scope",
    "host-account-label": "account_observation_scope",
}


class _Blocked(ValueError):
    pass


def _scope_kind(scope: str, context: TrustedContext) -> str:
    try:
        kind, _, _ = _replay_token(scope, str(context.environment_id))
    except SchemaV21Error:
        raise _Blocked("UNVERIFIED_OR_FOREIGN_SCOPE") from None
    return kind


def _scopes(objective: Objective, context: TrustedContext) -> tuple[str, ...]:
    selected = objective.constraints.scope
    scopes = (selected,) if selected else tuple(dict.fromkeys(context.allowed_scopes))
    for scope in scopes:
        _scope_kind(scope, context)
    return scopes


def _filters(objective: Objective, context: TrustedContext, literals) -> EventFilter:
    c = objective.constraints
    sources = (
        (str(c.source_id),)
        if c.source_id
        else tuple(dict.fromkeys(map(str, context.allowed_source_ids)))
        if not context.allow_all_sources
        else ()
    )
    scopes = _scopes(objective, context)
    if any(len(literals[k]) > 1 for k in ("IP", "USERNAME")):
        raise _Blocked("MULTIPLE_OBSERVED_VALUES_UNSUPPORTED")
    return EventFilter(
        class_uid=c.class_uid,
        source_event_type=c.source_event_type,
        status_id=c.status_id,
        source_id=sources[0] if len(sources) == 1 else None,
        scope=scopes[0] if len(scopes) == 1 else None,
        start_ms=c.start_ms,
        end_ms=c.end_ms,
        observed_ip=next(iter(literals["IP"]), None),
        observed_account=next(iter(literals["USERNAME"]), None),
        source_ids=sources if len(sources) > 1 else (),
        scopes=scopes if len(scopes) > 1 else (),
    )


def _permits_literals(literals, *kinds):
    if set(literals) - set(kinds):
        raise _Blocked("LITERAL_TYPE_NOT_SUPPORTED_BY_OPERATION")


def _binding(objective: Objective) -> InputBinding | None:
    refs = [
        subject
        for subject in objective.subjects
        if isinstance(subject, ObjectiveSubject)
    ]
    if not refs:
        return None
    if len(refs) != 1:
        raise _Blocked("DEPENDENCY_REQUIRES_SINGLE_TYPED_REFERENCE")
    ref = refs[0]
    if ref.result_type == "EVENTS":
        return InputBinding(
            upstream_step_id=ref.objective_id,
            result_type="EVENTS",
            argument="record_id",
            result_field="data.events[].props.record_id",
        )
    return InputBinding(
        upstream_step_id=ref.objective_id,
        result_type="ENTITIES",
        argument="entity_id",
        result_field="data.entities[].props.entity_id",
    )


def _entity_parameters(
    objective: Objective, context: TrustedContext, literals, binding
):
    c = objective.constraints
    entity_type = c.entity_type
    if binding or not entity_type or not context.allow_all_sources or c.source_id:
        raise _Blocked("ENTITY_DISCOVERY_REQUIRES_UNSCOPED_SOURCE_ACCESS")
    kind = ENTITY_VALUE_TYPES[entity_type]
    _permits_literals(literals, kind)
    allowed_scopes = _scopes(objective, context)
    identity_kinds = OBSERVED_SCOPE_KINDS[entity_type]
    scopes = tuple(
        scope for scope in allowed_scopes if _scope_kind(scope, context) in identity_kinds
    )
    if not identity_kinds or (allowed_scopes and not scopes):
        raise _Blocked("ENTITY_TYPE_AND_IDENTITY_SCOPE_NOT_COMPATIBLE")
    return FindEntitiesParameters(
        entity_type=entity_type,
        value=next(iter(literals[kind]), None),
        scopes=scopes,
    )


def _correlation_parameters(objective, context, binding, parent, filters):
    c = objective.constraints
    rule = c.correlation_rule
    if rule not in _RULE_SCOPE_FIELDS or not binding or binding.result_type != "EVENTS":
        raise _Blocked("CORRELATION_REQUIRES_TYPED_EVENT_SEEDS")
    if c.relationship_role is not None:
        raise _Blocked("CORRELATION_RELATIONSHIP_ROLE_FILTER_UNSUPPORTED")
    if not context.allow_all_sources or filters.source_id:
        raise _Blocked("CORRELATION_CANDIDATE_SOURCE_FILTER_UNSUPPORTED")
    fields = _RULE_SCOPE_FIELDS[rule]
    if (
        filters.scope
        and _SCOPE_FIELDS[_scope_kind(filters.scope, context)] not in fields
    ):
        raise _Blocked("CORRELATION_CANNOT_GUARANTEE_BOTH_ENDPOINT_SCOPES")
    # The typed producer must establish the seed type before calling the rule.
    if not isinstance(parent.parameters, FindEventsParameters | ExpandEntityParameters):
        raise _Blocked("CORRELATION_SEED_TYPE_NOT_PROVEN")
    seed = parent.parameters.filters
    expected = RULE_SEEDS[rule]
    if seed.source_event_type != expected and (
        seed.source_event_type is not None
        or seed.class_uid != EVENT_TYPES[expected]
        or sum(uid == seed.class_uid for uid in EVENT_TYPES.values()) != 1
    ):
        raise _Blocked("CORRELATION_SEED_TYPE_NOT_PROVEN")
    return CorrelateEventParameters(
        rule=rule, seed_filter=filters, seed_scope_fields=fields
    )


def _parameters(objective, context, budget, binding, parent):
    c = objective.constraints
    out = objective.expected_output
    literals = defaultdict(set)
    for subject in objective.subjects:
        if isinstance(subject, LiteralSubject):
            literals[subject.value_type].add(subject.value)
    if out is Output.ENTITIES:
        return _entity_parameters(objective, context, literals, binding)
    if c.entity_type is not None:
        # Only accept a redundant qualifier when the plan already proves it.
        if isinstance(getattr(parent, "parameters", None), FindEntitiesParameters):
            if c.entity_type != parent.parameters.entity_type:
                raise _Blocked("ENTITY_SEED_TYPE_MISMATCH")
        elif RELATIONSHIP_TARGETS.get(c.relationship_role) != {c.entity_type}:
            raise _Blocked("EVENT_ENTITY_TYPE_FILTER_UNSUPPORTED")

    event_id = next(iter(literals.get("EVENT_ID", ())), None)
    entity_id = next(iter(literals.get("ENTITY_ID", ())), None)
    on_entity = binding is not None and binding.result_type == "ENTITIES"
    if len(literals.get("EVENT_ID", ())) > 1 or len(literals.get("ENTITY_ID", ())) > 1:
        raise _Blocked("MULTIPLE_LITERAL_IDS_UNSUPPORTED")
    if binding and (event_id or entity_id):
        raise _Blocked("MIXED_LITERAL_ID_AND_RESULT_BINDING")
    if event_id and entity_id:
        raise _Blocked("MIXED_EVENT_AND_ENTITY_IDS")

    filters = _filters(objective, context, literals)
    if out is Output.CORRELATIONS:
        _permits_literals(literals, "IP", "USERNAME", "EVENT_ID")
        return _correlation_parameters(objective, context, binding, parent, filters)

    detail = out in {Output.OBSERVATIONS, Output.EVIDENCE_DETAILS} or (
        out is Output.EVENTS and (event_id or (binding and not on_entity))
    )
    if detail:
        _permits_literals(literals, "EVENT_ID", "IP", "USERNAME")
        if on_entity or c.relationship_role or not (event_id or binding):
            raise _Blocked("EVENT_DETAIL_REQUIRES_EVENT_ID")
        if event_id and filters != EventFilter():
            raise _Blocked("LITERAL_EVENT_LOOKUP_CANNOT_ENFORCE_FILTERS")
        if out is Output.EVIDENCE_DETAILS:
            return InspectEvidenceParameters(record_id=event_id, seed_filter=filters)
        return GetEventParameters(
            record_id=event_id, seed_filter=filters, projection=out
        )

    if out not in _EVENT_OUTPUTS:
        raise _Blocked("UNSUPPORTED_OUTPUT")
    _permits_literals(literals, "IP", "USERNAME", "ENTITY_ID")
    if binding and not on_entity:
        raise _Blocked("OPERATION_CANNOT_CONSUME_EVENT_SET")
    if entity_id and (
        context.allowed_scopes or not context.allow_all_sources or filters.source_id
    ):
        raise _Blocked("LITERAL_ENTITY_LOOKUP_CANNOT_ENFORCE_AUTHORITY")
    if out in {Output.COUNT, Output.GROUPED_COUNTS}:
        if on_entity:
            raise _Blocked("EXACT_AGGREGATION_OVERLAPPING_SEEDS_UNSUPPORTED")
        return AggregateEventsParameters(
            filters=filters,
            group_by=c.group_by,
            entity_id=entity_id,
            role=c.relationship_role,
            max_events=budget.max_aggregate_events,
        )
    if on_entity or entity_id:
        return ExpandEntityParameters(
            entity_id=entity_id,
            role=c.relationship_role,
            filters=filters,
            pin_to_bound_identity_scope=on_entity,
        )
    return FindEventsParameters(filters=filters)


class RetrievalPlanner:
    def __init__(self, budget: RetrievalBudget | None = None):
        self.budget = budget if budget is not None else RetrievalBudget()

    def plan(self, query: QueryResult) -> PlanResult:
        if query.status is not State.READY:
            return PlanResult(
                status=PlanStatus.BLOCKED,
                reason=query.provider_error or query.reason or "QUERY_NOT_READY",
            )
        try:
            query = QueryResult.model_validate(
                query.model_dump(warnings=False), strict=True
            )
            if (
                query.provider_error
                or query.provider_diagnostic is not None
                or query.clarification is not None
                or query.mode != query.request.context.mode
            ):
                return PlanResult(
                    status=PlanStatus.INVALID_PLAN, reason="INVALID_READY_QUERY_RESULT"
                )
            draft = Interpretation(
                status="READY",
                objectives=query.objectives,
                reason=query.reason,
            )
            effective, order = validate(
                draft, query.request, supplementary_time=query.supplementary_time
            )
        except ObjectiveError as exc:
            return PlanResult(status=PlanStatus.INVALID_PLAN, reason=str(exc.code))
        except ValidationError:
            return PlanResult(
                status=PlanStatus.INVALID_PLAN, reason="INVALID_QUERY_CONTRACT"
            )
        if effective != query.objectives or order != query.execution_order:
            return PlanResult(
                status=PlanStatus.INVALID_PLAN,
                reason="QUERY_BINDING_OR_EXECUTION_ORDER_MISMATCH",
            )
        if len(effective) > self.budget.max_objectives:
            return PlanResult(
                status=PlanStatus.BLOCKED, reason="RETRIEVAL_OBJECTIVE_BUDGET_EXCEEDED"
            )

        context = query.request.context
        by_id = {o.objective_id: o for o in effective}
        steps: dict[str, RetrievalStep] = {}
        for key in order:
            objective = by_id[key]
            try:
                binding = _binding(objective)
                parent = steps[binding.upstream_step_id] if binding else None
                params = _parameters(objective, context, self.budget, binding, parent)
                if Capability(params.operation) not in context.capabilities:
                    raise _Blocked("REQUIRED_OPERATION_NOT_AUTHORIZED")
                paged = isinstance(
                    params,
                    FindEventsParameters
                    | FindEntitiesParameters
                    | ExpandEntityParameters,
                )
                steps[key] = RetrievalStep(
                    step_id=key,
                    objective_id=key,
                    output=objective.expected_output,
                    parameters=params,
                    dependencies=objective.depends_on,
                    input_bindings=(binding,) if binding else (),
                    page_size=(
                        1
                        if objective.expected_output is Output.EXISTS
                        else self.budget.page_size
                    )
                    if paged
                    else None,
                    max_seed_ids=self.budget.max_seed_ids if binding else None,
                )
            except _Blocked as exc:
                return PlanResult(
                    status=PlanStatus.BLOCKED, reason=str(exc), objective_id=key
                )
            except ValidationError:
                return PlanResult(
                    status=PlanStatus.INVALID_PLAN,
                    reason="INVALID_RETRIEVAL_STEP",
                    objective_id=key,
                )

        minimum_calls = sum(
            max(1, len(step.parameters.scopes))
            if isinstance(step.parameters, FindEntitiesParameters)
            else 1
            for step in steps.values()
            if not step.input_bindings
        )
        if minimum_calls > self.budget.max_tool_calls:
            return PlanResult(
                status=PlanStatus.BLOCKED, reason="RETRIEVAL_CALL_BUDGET_EXCEEDED"
            )
        return PlanResult(
            status=PlanStatus.READY,
            plan=RetrievalPlan(
                context=context,
                budget=self.budget,
                steps=tuple(steps.values()),
            ),
        )

    def verify_plan(self, plan: RetrievalPlan, query: QueryResult) -> PlanResult:
        """Check an untrusted serialized plan against its authoritative QueryResult."""
        expected = self.plan(query)
        if expected.plan != plan:
            return PlanResult(
                status=PlanStatus.INVALID_PLAN,
                reason="PLAN_DIFFERS_FROM_AUTHORIZED_QUERY",
            )
        return expected
