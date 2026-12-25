"""Compile a validated QueryResult into an INT.09C retrieval plan, without I/O."""

from collections import defaultdict

from pydantic import ValidationError

from soc_graphrag.modules.graph_retrieval.graph import (
    EventEntityFilter,
    EventFilter,
    EventPropertyFilter,
)
from soc_graphrag.modules.graphrag.query_models import (
    SUBJECT_ENTITY_TYPES,
    Capability,
    LiteralSubject,
    Objective,
    ObjectiveSubject,
    Output,
    QueryResult,
    State,
    TrustedContext,
)
from soc_graphrag.modules.graphrag.validator import (
    ENTITY_VALUE_TYPES,
    EVENT_TYPES,
    RULE_SEEDS,
    ObjectiveError,
    validate,
)
from soc_graphrag.modules.knowledge_graph.mapping_v21 import normalize
from soc_graphrag.modules.knowledge_graph.schema_v21 import (
    OBSERVED_SCOPE_KINDS,
    RELATIONSHIP_TARGETS,
    SchemaV21Error,
    _replay_token,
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
    {Output.EVENTS, Output.EXISTS, Output.AGGREGATION}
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
_IDENTITY_NORMALIZATION = {
    "IP": "ip", "USERNAME": "label", "HOSTNAME": "hostname", "DOMAIN": "domain", "URL": "url"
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


def _filters(objective: Objective, context: TrustedContext, literals, entity_filters=()) -> EventFilter:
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
        property_filters=tuple(
            EventPropertyFilter(f.property, f.operator, f.value) for f in c.property_filters or ()
        ),
        entity_filters=tuple(entity_filters),
    )


def _permits_literals(literals, *kinds):
    if set(literals) - set(kinds):
        raise _Blocked("LITERAL_TYPE_NOT_SUPPORTED_BY_OPERATION")


def _binding(objective: Objective, by_id: dict[str, Objective]) -> InputBinding | None:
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
    if by_id[ref.objective_id].expected_output is Output.EVENTS:
        return InputBinding(
            upstream_step_id=ref.objective_id,
            result_type="EVENTS",
            argument="record_id",
            result_field="data.events[].props.record_id",
        )
    if by_id[ref.objective_id].expected_output is Output.AGGREGATION:
        return InputBinding(upstream_step_id=ref.objective_id, result_type="AGGREGATION",
                            argument="entity_id", result_field="data.aggregate.groups[].entity_seeds[].entity_id")
    if by_id[ref.objective_id].expected_output is Output.CORRELATIONS:
        return InputBinding(
            upstream_step_id=ref.objective_id,
            result_type="CORRELATIONS",
            argument="record_id",
            result_field="data.correlations[].matched_record_id",
        )
    if by_id[ref.objective_id].expected_output is Output.OBSERVATIONS:
        return InputBinding(
            upstream_step_id=ref.objective_id,
            result_type="OBSERVATIONS",
            argument="entity_id",
            result_field="data.relationships[].entity_id",
            source_role=ref.source_role,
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
        scope
        for scope in allowed_scopes
        if _scope_kind(scope, context) in identity_kinds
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
        if isinstance(subject, LiteralSubject) and (
            subject.relationship_role is None or subject.value_type == "ENTITY_ID"
        ):
            literals[subject.value_type].add(subject.value)
    if out is Output.ENTITIES:
        return _entity_parameters(objective, context, literals, binding)
    seed_role = c.relationship_role
    entity_filters = []
    if out in _EVENT_OUTPUTS:
        for subject in objective.subjects:
            role = subject.relationship_role
            if isinstance(subject, ObjectiveSubject) or subject.value_type == "ENTITY_ID":
                if role is not None:
                    if seed_role not in (None, role):
                        raise _Blocked("ENTITY_SEED_ROLE_CONFLICT")
                    seed_role = role
                continue
            kind = subject.value_type
            if kind in SUBJECT_ENTITY_TYPES and (
                role is not None or kind not in ("IP", "USERNAME") or len(literals[kind]) > 1
            ):
                try:
                    value = normalize(subject.value, _IDENTITY_NORMALIZATION[kind])
                except ValueError:
                    raise _Blocked("UNSUPPORTED_ENTITY_FILTER_VALUE") from None
                entity_filters.append(EventEntityFilter(SUBJECT_ENTITY_TYPES[kind], value, role))
        for kind in tuple(literals):
            if any(f.entity_type == SUBJECT_ENTITY_TYPES.get(kind) and f.role is None for f in entity_filters):
                del literals[kind]
    if c.entity_type is not None:
        # Only accept a redundant qualifier when the plan already proves it.
        if isinstance(getattr(parent, "parameters", None), FindEntitiesParameters):
            if c.entity_type != parent.parameters.entity_type:
                raise _Blocked("ENTITY_SEED_TYPE_MISMATCH")
        elif binding and binding.result_type == "AGGREGATION" and parent.parameters.group_entity_type == c.entity_type:
            pass
        elif binding and binding.result_type == "OBSERVATIONS" and RELATIONSHIP_TARGETS.get(binding.source_role) == {c.entity_type}:
            pass
        elif not (
            RELATIONSHIP_TARGETS.get(seed_role) == {c.entity_type}
            or entity_filters and all(f.entity_type == c.entity_type for f in entity_filters)
            and not literals and binding is None
        ):
            raise _Blocked("EVENT_ENTITY_TYPE_FILTER_UNSUPPORTED")

    event_id = next(iter(literals.get("EVENT_ID", ())), None)
    entity_id = next(iter(literals.get("ENTITY_ID", ())), None)
    on_entity = binding is not None and binding.argument == "entity_id"
    if len(literals.get("EVENT_ID", ())) > 1 or len(literals.get("ENTITY_ID", ())) > 1:
        raise _Blocked("MULTIPLE_LITERAL_IDS_UNSUPPORTED")
    if binding and (event_id or entity_id):
        raise _Blocked("MIXED_LITERAL_ID_AND_RESULT_BINDING")
    if event_id and entity_id:
        raise _Blocked("MIXED_EVENT_AND_ENTITY_IDS")

    filters = _filters(objective, context, literals, entity_filters)
    if out is Output.CORRELATIONS:
        _permits_literals(literals, "IP", "USERNAME", "EVENT_ID")
        return _correlation_parameters(objective, context, binding, parent, filters)

    detail = out in {Output.OBSERVATIONS, Output.EVIDENCE_DETAILS} or (
        out is Output.EVENTS and (event_id or (binding and not on_entity))
    )
    if detail:
        if filters.property_filters or filters.entity_filters:
            raise _Blocked("EVENT_DETAIL_EXTENDED_FILTER_UNSUPPORTED")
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
    if event_id:
        raise _Blocked("LITERAL_EVENT_ID_FILTER_UNSUPPORTED")
    _permits_literals(literals, "IP", "USERNAME", "ENTITY_ID")
    if binding and not on_entity:
        raise _Blocked("OPERATION_CANNOT_CONSUME_EVENT_SET")
    if entity_id and (
        context.allowed_scopes or not context.allow_all_sources or filters.source_id
    ):
        raise _Blocked("LITERAL_ENTITY_LOOKUP_CANNOT_ENFORCE_AUTHORITY")
    if out is Output.AGGREGATION:
        if on_entity:
            raise _Blocked("EXACT_AGGREGATION_OVERLAPPING_SEEDS_UNSUPPORTED")
        aggregation = objective.aggregation
        group = aggregation.group_by
        return AggregateEventsParameters(
            filters=filters,
            group_by=(group.property or group.target.lower()) if group else None,
            entity_id=entity_id,
            role=seed_role,
            max_events=budget.max_aggregate_events,
            function=aggregation.operation,
            field=aggregation.property or (aggregation.target.lower() if aggregation.target != "EVENT" else None),
            metric_role=aggregation.relationship_role,
            group_role=group.relationship_role if group else None,
            metric_entity_type=aggregation.entity_type,
            group_entity_type=group.entity_type if group else None,
            group_order=aggregation.order,
            group_limit=aggregation.limit,
        )
    if on_entity or entity_id:
        return ExpandEntityParameters(
            entity_id=entity_id,
            role=seed_role,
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
            effective, order = validate(
                query.objectives,
                query.request,
                supplementary_time=query.supplementary_time,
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
                binding = _binding(objective, by_id)
                parent = steps[binding.upstream_step_id] if binding else None
                params = _parameters(objective, context, self.budget, binding, parent)
                if isinstance(params, AggregateEventsParameters) and any(
                    key in o.referenced_objective_ids for o in effective
                ):
                    params = params.model_copy(update={"include_entity_seeds": True})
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
                    dependencies=objective.referenced_objective_ids,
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
