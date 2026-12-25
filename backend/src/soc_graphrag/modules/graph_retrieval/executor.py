"""Run an authorized RetrievalPlan sequentially on a pinned INT.09C service."""

from dataclasses import replace
from typing import Protocol

from soc_graphrag.modules.graph_retrieval.graph import EventFilter
from soc_graphrag.modules.graph_retrieval.models import (
    AggregateEventsParameters,
    CorrelateEventParameters,
    ExpandEntityParameters,
    FindEntitiesParameters,
    FindEventsParameters,
    GetEventParameters,
    InspectEvidenceParameters,
    RetrievalStep,
)
from soc_graphrag.modules.graph_retrieval.retrieval import (
    AggregateEvents,
    CorrelateEvent,
    EvidenceBundle,
    ExpandEntity,
    FindEntities,
    FindEvents,
    GetEvent,
    InspectEvidence,
    ObservationSelection,
    Request,
    RetrievalStatus,
)
from soc_graphrag.modules.graphrag.query_models import (
    Output,
    QueryResult,
    TrustedContext,
)
from soc_graphrag.modules.graphrag.validator import RULE_SEEDS
from soc_graphrag.modules.knowledge_graph.schema_v21 import SchemaV21Error

from .assembler import EvidenceAssembler, EvidenceConflict
from .models import (
    BudgetUsage,
    CorrelationSeedResult,
    EvidenceRef,
    ExecutionResult,
    ExecutionStatus,
    Existence,
    ObjectiveResult,
    PlanStatus,
    RetrievalBudget,
    RetrievalPlan,
    StepResult,
)
from .planner import RetrievalPlanner
from .validator import (
    PAGED,
    InvalidEvidence,
    check_target,
    event_allowed,
    event_scopes,
    matches_event,
    require,
    scopes_allowed,
    source_allowed,
    validate_bundle,
)


class EvidenceService(Protocol):
    context: dict

    def retrieve(self, req: Request) -> EvidenceBundle: ...


class _Blocked(ValueError):
    pass


def _unrestricted_sources(context: TrustedContext) -> bool:
    return context.allow_all_sources and context.selected_source_id is None


def _check_filter_authority(filters: EventFilter, context: TrustedContext):
    sources = filters.source_ids + ((filters.source_id,) if filters.source_id else ())
    requested_scopes = set(filters.scopes)
    if filters.scope is not None:
        requested_scopes.add(filters.scope)
    scopes = scopes_allowed(context)
    if (not sources and not _unrestricted_sources(context)) or any(
        not source_allowed(context, source) for source in sources
    ):
        raise _Blocked("REQUEST_SOURCE_AUTHORITY_UNENFORCEABLE")
    if scopes and (not requested_scopes or not requested_scopes <= scopes):
        raise _Blocked("REQUEST_SCOPE_AUTHORITY_UNENFORCEABLE")


def _request(
    step: RetrievalStep,
    context: TrustedContext,
    seed: dict | None,
    partition: str | None,
) -> Request:
    p = step.parameters
    scopes = scopes_allowed(context)
    if isinstance(p, FindEntitiesParameters):
        if not _unrestricted_sources(context) or (scopes and partition not in scopes):
            raise _Blocked("ENTITY_DISCOVERY_AUTHORITY_UNENFORCEABLE")
        return FindEntities(p.entity_type, p.value, partition, step.page_size)
    if isinstance(p, FindEventsParameters):
        _check_filter_authority(p.filters, context)
        return FindEvents(p.filters, step.page_size)
    if isinstance(p, ExpandEntityParameters):
        filters, entity_id = p.filters, p.entity_id
        seed_scope = None
        if seed is not None:
            entity_id = seed["entity_id"]
            scope = seed["identity_scope"]
            require(
                seed["environment_id"] == str(context.environment_id)
                and (not scopes or scope in scopes),
                "ENTITY_SEED_OUTSIDE_AUTHORITY",
            )
            if filters.scope not in (None, scope) or (
                filters.scopes and scope not in filters.scopes
            ):
                raise _Blocked("ENTITY_SCOPE_INTERSECTION_UNENFORCEABLE")
            if filters.entity_filters:
                # Keep the verified seed's scope pin separate from the authority
                # for other related Entities on the same Event.
                seed_scope = scope
            else:
                filters = replace(filters, scope=scope, scopes=())
        elif scopes or not _unrestricted_sources(context):
            raise _Blocked("LITERAL_ENTITY_AUTHORITY_UNENFORCEABLE")
        _check_filter_authority(filters, context)
        return ExpandEntity(entity_id, p.role, filters, step.page_size, seed_scope=seed_scope)
    if isinstance(p, AggregateEventsParameters):
        if seed is not None or (
            p.entity_id is not None and (scopes or not _unrestricted_sources(context))
        ):
            raise _Blocked("EXACT_AGGREGATE_AUTHORITY_UNENFORCEABLE")
        _check_filter_authority(p.filters, context)
        return AggregateEvents(
            filters=p.filters, group_by=p.group_by, entity_id=p.entity_id, role=p.role,
            max_events=p.max_events, operation=p.function, field=p.field,
            metric_role=p.metric_role, group_role=p.group_role, group_order=p.group_order,
            group_limit=p.group_limit, metric_entity_type=p.metric_entity_type,
            group_entity_type=p.group_entity_type, include_entity_seeds=p.include_entity_seeds,
        )

    if p.seed_filter.property_filters or p.seed_filter.entity_filters:
        raise _Blocked("EXTENDED_FILTERS_REQUIRE_FIND_EVENTS")
    if seed is not None:
        require(event_allowed(context, seed), "EVENT_SEED_OUTSIDE_AUTHORITY")
        if not matches_event(seed, p.seed_filter):
            raise _Blocked("EVENT_SEED_GUARD_NOT_SATISFIED")
    elif scopes or not _unrestricted_sources(context) or p.seed_filter != EventFilter():
        raise _Blocked("LITERAL_EVENT_AUTHORITY_UNENFORCEABLE")
    if isinstance(p, CorrelateEventParameters):
        if (
            not _unrestricted_sources(context)
            or seed is None
            or p.seed_filter.source_id is not None
        ):
            raise _Blocked("CORRELATION_SOURCE_AUTHORITY_UNENFORCEABLE")
        if (
            seed["source_event_type"] != RULE_SEEDS[p.rule]
            or seed["scope_status"] != "VERIFIED_REPLAY_SCOPE"
            or not all(seed.get(field) for field in p.seed_scope_fields)
        ):
            raise _Blocked("UNVERIFIED_CORRELATION_SEED")
        requested = (
            {p.seed_filter.scope}
            if p.seed_filter.scope
            else set(p.seed_filter.scopes)
        )
        if requested and requested.isdisjoint(
            seed[field] for field in p.seed_scope_fields
        ):
            raise _Blocked("CORRELATION_ENDPOINT_AUTHORITY_UNENFORCEABLE")
        return CorrelateEvent(seed["record_id"], p.rule)
    if (
        isinstance(p, GetEventParameters)
        and p.projection == "OBSERVATIONS"
        and seed is not None
        and (scopes or p.seed_filter.scope)
    ):
        scope = p.seed_filter.scope or (
            next(iter(scopes)) if len(scopes) == 1 else None
        )
        if (
            scope is None
            or (scopes and scope not in scopes)
            or scope not in event_scopes(seed)
            or seed["scope_status"] != "VERIFIED_REPLAY_SCOPE"
        ):
            raise _Blocked("OBSERVATION_SCOPE_NOT_PROVEN")
        return GetEvent(
            seed["record_id"],
            ObservationSelection(
                scope, seed["source_id"], seed["projection_fingerprint"]
            ),
        )

    # A full detail operation reads every linked Entity. The schema proves its identity
    # scope comes from the event, but INT.09C cannot select a subset before lookup.
    if (
        seed is not None
        and event_scopes(seed)
        and (
            (scopes and not event_scopes(seed) <= scopes)
            or not _unrestricted_sources(context)
        )
    ):
        raise _Blocked("EVENT_DETAIL_LINKED_ENTITY_AUTHORITY_UNENFORCEABLE")
    record_id = seed["record_id"] if seed is not None else p.record_id
    if isinstance(p, InspectEvidenceParameters):
        return InspectEvidence(record_id)
    if isinstance(p, GetEventParameters):
        return GetEvent(record_id)
    raise InvalidEvidence("UNSUPPORTED_REQUEST_TEMPLATE")


class _Execution:
    def __init__(
        self, service: EvidenceService, context: TrustedContext, budget: RetrievalBudget
    ):
        self.service, self.context, self.budget = service, context, budget
        self.pin = service.context.copy()
        self.assembler = EvidenceAssembler()
        self.calls = 0

    def _call(self, req: Request, step: RetrievalStep) -> EvidenceBundle:
        if self.calls >= self.budget.max_tool_calls:
            raise _Blocked("TOOL_CALL_BUDGET_EXHAUSTED")
        require(self.service.context == self.pin, "SERVICE_TARGET_CHANGED")
        self.calls += 1
        b = self.service.retrieve(req)
        require(self.service.context == self.pin, "SERVICE_TARGET_CHANGED")
        p = step.parameters
        validate_bundle(
            b,
            req,
            self.pin,
            self.context,
            correlation=p if isinstance(p, CorrelateEventParameters) else None,
        )
        if b.status in (
            RetrievalStatus.ERROR,
            RetrievalStatus.UNAVAILABLE,
        ) and b.metadata.get("reason") in {
            "GRAPH_CONTRACT_OR_INTEGRITY_ERROR",
            "ARCHIVE_INTEGRITY_ERROR",
            "STORAGE_OR_SYNC_ERROR",
            "SYNC_OR_TARGET_BLOCKED",
        }:
            raise InvalidEvidence("RETRIEVAL_TARGET_OR_INTEGRITY_FAILURE")
        return b

    def step(
        self, step: RetrievalStep, upstream: StepResult | None
    ) -> tuple[StepResult, ObjectiveResult, str | None]:
        start = self.calls
        diagnostics = []
        refs: dict[tuple[str, str], EvidenceRef] = {}
        correlations = {}
        known = []
        uncovered = 0
        exists = Existence.UNKNOWN if step.output is Output.EXISTS else None
        exact_count = None
        fatal = None
        completed_reads = 0
        failures = 0
        blocked = 0
        incomplete = False
        observation_scope = None

        if upstream is not None and upstream.status not in (
            ExecutionStatus.COMPLETE,
            ExecutionStatus.PARTIAL,
        ):
            status = ExecutionStatus.SKIPPED
            diagnostics.append("DEPENDENCY_UNAVAILABLE")
        else:
            if upstream is not None:
                binding = step.input_bindings[0]
                kind = "events" if binding.result_type == "EVENTS" else "entities"
                known = [
                    self.assembler.props(ref)
                    for ref in upstream.evidence
                    if ref.kind == kind
                ]
                if binding.result_type == "AGGREGATION":
                    known = self.assembler.aggregate_entity_seeds(upstream.evidence)
                if binding.result_type == "CORRELATIONS":
                    known = self.assembler.correlation_event_seeds(upstream.evidence)
                if binding.result_type == "OBSERVATIONS":
                    known = self.assembler.observation_entity_seeds(
                        upstream.evidence, binding.source_role
                    )
                    # Scoped observation responses intentionally omit graph entities.
                    # Never reconstruct a seed or infer absence from that projection.
                    if upstream.observation_scope is not None:
                        incomplete = True
                        diagnostics.append("OBSERVATION_ENTITY_SEEDS_NOT_AVAILABLE")
                if upstream.status is ExecutionStatus.PARTIAL:
                    incomplete = True
                    diagnostics.append("DEPENDENCY_PARTIAL")
            seeds = known if upstream is not None else [None]
            if step.max_seed_ids is not None and len(seeds) > step.max_seed_ids:
                incomplete = True
                diagnostics.append("SEED_BUDGET_EXHAUSTED")
                seeds = seeds[: step.max_seed_ids]
            p = step.parameters
            if isinstance(p, CorrelateEventParameters):
                correlations = {
                    s["record_id"]: CorrelationSeedResult(
                        record_id=s["record_id"],
                        rule=p.rule,
                        status="UNCHECKED",
                        complete=False,
                    )
                    for s in known
                }
            partitions = (
                p.scopes
                if isinstance(p, FindEntitiesParameters) and p.scopes
                else (None,)
            )
            handled = 0
            for seed in seeds:
                if fatal or exists is Existence.TRUE:
                    break
                if self.calls >= self.budget.max_tool_calls:
                    diagnostics.append("TOOL_CALL_BUDGET_EXHAUSTED")
                    blocked += 1
                    break
                seed_start = self.calls
                for partition in partitions:
                    try:
                        req = _request(step, self.context, seed, partition)
                        page_ids = set()
                        while True:
                            b = self._call(req, step)
                            if b.status in (
                                RetrievalStatus.ERROR,
                                RetrievalStatus.UNAVAILABLE,
                            ):
                                if (
                                    b.metadata.get("reason")
                                    == "SCOPED_OBSERVATIONS_NOT_AVAILABLE"
                                ):
                                    diagnostics.append(
                                        "SCOPED_OBSERVATIONS_NOT_AVAILABLE"
                                    )
                                else:
                                    diagnostics.append(
                                        "TOOL_ERROR"
                                        if b.status == RetrievalStatus.ERROR
                                        else "TOOL_UNAVAILABLE"
                                    )
                                failures += b.status == RetrievalStatus.ERROR
                                blocked += b.status == RetrievalStatus.UNAVAILABLE
                                break
                            count_result = isinstance(req, AggregateEvents)
                            if (
                                isinstance(req, GetEvent)
                                and req.observations is not None
                            ):
                                observation_scope = req.observations.scope
                            for ref in self.assembler.add(
                                b, step.step_id, include_aggregate=count_result
                            ):
                                refs[ref.kind, ref.key] = ref
                            if isinstance(req, PAGED):
                                kind, key = (
                                    ("entities", "entity_id")
                                    if isinstance(req, FindEntities)
                                    else ("events", "record_id")
                                )
                                members = {row["props"][key] for row in b.data[kind]}
                                if page_ids & members:
                                    incomplete = True
                                    diagnostics.append("DUPLICATE_ACROSS_PAGES")
                                page_ids.update(members)
                            completed_reads += 1
                            if count_result:
                                exact_count = b.data["aggregate"]["count"]
                            if isinstance(req, CorrelateEvent):
                                complete = b.metadata["complete"]
                                match = bool(b.data["correlations"])
                                correlations[req.record_id] = CorrelationSeedResult(
                                    record_id=req.record_id,
                                    rule=req.rule,
                                    complete=complete,
                                    status="MATCHED"
                                    if match
                                    else "UNMATCHED"
                                    if complete
                                    else "UNCHECKED",
                                )
                            if step.output is Output.EXISTS and b.data["events"]:
                                exists = Existence.TRUE
                                break
                            offset = b.metadata["next_offset"]
                            if offset is None:
                                if b.status == RetrievalStatus.PARTIAL:
                                    incomplete = True
                                    diagnostics.append("TOOL_RETURNED_PARTIAL_EVIDENCE")
                                break
                            require(isinstance(req, PAGED), "INVALID_PAGE_REQUEST")
                            req = replace(req, offset=offset)
                    except _Blocked as exc:
                        diagnostics.append(str(exc))
                        blocked += 1
                        if str(exc) == "TOOL_CALL_BUDGET_EXHAUSTED":
                            break
                    except InvalidEvidence as exc:
                        fatal = str(exc)
                        diagnostics.append(fatal)
                        break
                    except EvidenceConflict:
                        fatal = "CONFLICTING_EVIDENCE"
                        diagnostics.append(fatal)
                        break
                    except OSError:
                        failures += 1
                        diagnostics.append("TOOL_IO_ERROR")
                    if exists is Existence.TRUE:
                        break
                handled += self.calls > seed_start
            uncovered = len(known) - handled if upstream is not None else 0
            if fatal:
                status = ExecutionStatus.FAILED
            elif incomplete or failures or blocked:
                status = (
                    ExecutionStatus.PARTIAL
                    if completed_reads or incomplete
                    else ExecutionStatus.FAILED
                    if failures
                    else ExecutionStatus.BLOCKED
                )
            else:
                status = ExecutionStatus.COMPLETE
            if exists is Existence.UNKNOWN and status is ExecutionStatus.COMPLETE:
                exists = Existence.FALSE
        evidence = tuple(refs.values())
        step_result = StepResult(
            step_id=step.step_id,
            objective_id=step.objective_id,
            operation=step.operation,
            status=status,
            evidence=evidence,
            diagnostics=tuple(dict.fromkeys(diagnostics)),
            tool_calls=self.calls - start,
            uncovered_seeds=uncovered,
            correlation_seeds=tuple(correlations.values()),
            observation_scope=observation_scope,
        )
        objective = ObjectiveResult(
            objective_id=step.objective_id,
            step_id=step.step_id,
            output=step.output,
            status=status,
            evidence=evidence,
            exists=exists,
            exact_count=exact_count if status is ExecutionStatus.COMPLETE else None,
        )
        return step_result, objective, fatal


class RetrievalExecutor:
    def __init__(
        self, service: EvidenceService, *, budget: RetrievalBudget | None = None
    ):
        self.service = service
        self.budget = budget or RetrievalBudget()
        if self.budget.max_tool_calls > 100:
            raise ValueError("INT.10C allows at most 100 tool calls")

    def execute(self, plan: RetrievalPlan, query: QueryResult) -> ExecutionResult:
        context = query.request.context
        run = _Execution(self.service, context, self.budget)
        steps = {}
        objectives = []
        diagnostics = []

        def finish(status):
            return ExecutionResult(
                status=status,
                mode=context.mode,
                environment_id=str(context.environment_id),
                graph_target_id=str(context.graph_target_id),
                evidence_set=run.assembler.result(),
                steps=tuple(steps.values()),
                objectives=tuple(objectives),
                diagnostics=tuple(diagnostics),
                budget=BudgetUsage(
                    tool_calls=run.calls, max_tool_calls=run.budget.max_tool_calls
                ),
            )

        if (
            RetrievalPlanner(self.budget).verify_plan(plan, query).status
            is not PlanStatus.READY
        ):
            diagnostics.append("PLAN_VERIFICATION_FAILED")
            return finish(ExecutionStatus.BLOCKED)
        try:
            check_target(run.pin, context)
        except (InvalidEvidence, SchemaV21Error):
            diagnostics.append("TARGET_CONTEXT_MISMATCH")
            return finish(ExecutionStatus.BLOCKED)

        fatal = None
        for step in plan.steps:
            if fatal:
                result = StepResult(
                    step_id=step.step_id,
                    objective_id=step.objective_id,
                    operation=step.operation,
                    status=ExecutionStatus.SKIPPED,
                    diagnostics=("EXECUTION_HALTED",),
                )
                objective = ObjectiveResult(
                    objective_id=step.objective_id,
                    step_id=step.step_id,
                    output=step.output,
                    status=result.status,
                    exists=Existence.UNKNOWN if step.output is Output.EXISTS else None,
                )
            else:
                upstream = steps[step.dependencies[0]] if step.dependencies else None
                result, objective, fatal = run.step(step, upstream)
            steps[step.step_id] = result
            objectives.append(objective)
        if fatal:
            diagnostics.append(fatal)
            return finish(ExecutionStatus.FAILED)
        statuses = {step.status for step in steps.values()}
        return finish(
            ExecutionStatus.COMPLETE
            if statuses == {ExecutionStatus.COMPLETE}
            else ExecutionStatus.PARTIAL
            if statuses & {ExecutionStatus.COMPLETE, ExecutionStatus.PARTIAL}
            else ExecutionStatus.FAILED
            if ExecutionStatus.FAILED in statuses
            else ExecutionStatus.BLOCKED
        )
