"""Retrieval planning contracts and execution results."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    BeforeValidator,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

from soc_graphrag.modules.graph_retrieval.graph import (
    _AGGREGATE_FIELDS,
    AGGREGATE_SCAN_LIMIT,
    MAX_AGGREGATE_EVENTS,
    EventFilter,
)
from soc_graphrag.modules.graph_retrieval.retrieval import (
    AggregateEvents,
    CorrelateEvent,
    ExpandEntity,
    FindEntities,
    FindEvents,
    GetEvent,
    InspectEvidence,
    Request,
)
from soc_graphrag.modules.graphrag.query_models import (
    MAX_OBJECTIVES,
    EntityType,
    Mode,
    Model,
    ObjectiveID,
    RelationshipRole,
    Output,
    Scope,
    TrustedContext,
)
from soc_graphrag.modules.knowledge_graph.retrieval_v21 import MAX_PAGE

AggregateField = Literal[tuple(sorted(_AGGREGATE_FIELDS | {"entity_id", "entity_value"}))]
ResultOutput = Annotated[Output, BeforeValidator(
    lambda value: Output.AGGREGATION if value in ("COUNT", "GROUPED_COUNTS") else Output(value)
)]

Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
RecordID = Annotated[
    str,
    StringConstraints(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
    ),
]
ScopeField = Literal["sensor_scope", "host_scope", "account_observation_scope"]
_REQUEST_TYPES = {
    cls.__name__: cls
    for cls in (
        FindEvents,
        FindEntities,
        GetEvent,
        ExpandEntity,
        CorrelateEvent,
        AggregateEvents,
        InspectEvidence,
    )
}


class PlanStatus(StrEnum):
    READY = "READY"
    BLOCKED = "BLOCKED"
    INVALID_PLAN = "INVALID_PLAN"


class RetrievalBudget(Model):
    max_objectives: int = Field(
        default=MAX_OBJECTIVES, ge=1, le=MAX_OBJECTIVES, strict=True
    )
    page_size: int = Field(default=MAX_PAGE, ge=1, le=MAX_PAGE, strict=True)
    max_tool_calls: int = Field(default=100, ge=1, strict=True)
    max_seed_ids: int = Field(default=50, ge=1, le=50, strict=True)
    max_aggregate_events: int = Field(
        default=MAX_AGGREGATE_EVENTS, ge=1, le=AGGREGATE_SCAN_LIMIT, strict=True
    )
    max_llm_calls: Literal[0] = 0
    on_budget_exhausted: Literal["INCOMPLETE_NO_NEGATIVE_CONCLUSION"] = (
        "INCOMPLETE_NO_NEGATIVE_CONCLUSION"
    )


class InputBinding(Model):
    upstream_step_id: ObjectiveID
    result_type: Literal["EVENTS", "ENTITIES", "OBSERVATIONS", "CORRELATIONS", "AGGREGATION"]
    source_role: RelationshipRole | None = None
    argument: Literal["record_id", "entity_id"]
    result_field: Literal[
        "data.events[].props.record_id", "data.entities[].props.entity_id",
        "data.relationships[].entity_id", "data.correlations[].matched_record_id", "data.aggregate.groups[].entity_seeds[].entity_id"
    ]
    cardinality: Literal["FOR_EACH"] = "FOR_EACH"

    @model_validator(mode="after")
    def check_type(self):
        if (self.source_role is not None) != (self.result_type == "OBSERVATIONS"):
            raise ValueError("Observation binding requires exactly its source role")
        if self.result_type == "OBSERVATIONS":
            if (self.argument, self.result_field) != ("entity_id", "data.relationships[].entity_id"):
                raise ValueError("Invalid observation binding")
            return self
        if self.result_type == "CORRELATIONS":
            if (self.argument, self.result_field) != ("record_id", "data.correlations[].matched_record_id"):
                raise ValueError("Invalid correlation binding")
            return self
        if self.result_type == "AGGREGATION":
            if (self.argument, self.result_field) != ("entity_id", "data.aggregate.groups[].entity_seeds[].entity_id"):
                raise ValueError("Invalid aggregation binding")
            return self
        expected = (
            ("record_id", "data.events[].props.record_id")
            if self.result_type == "EVENTS"
            else (
                "entity_id",
                "data.entities[].props.entity_id",
            )
        )
        if (self.argument, self.result_field) != expected:
            raise ValueError("Binding argument or result path does not match its type")
        return self


class FindEventsParameters(Model):
    operation: Literal["FindEvents"] = "FindEvents"
    filters: EventFilter


class FindEntitiesParameters(Model):
    operation: Literal["FindEntities"] = "FindEntities"
    entity_type: EntityType
    value: str | None = None
    # One request stream per scope, using the existing scalar scope argument.
    scopes: tuple[Scope, ...] = Field(default=(), max_length=128)


class ExpandEntityParameters(Model):
    operation: Literal["ExpandEntity"] = "ExpandEntity"
    entity_id: Digest | None = None
    role: str | None = None
    filters: EventFilter
    pin_to_bound_identity_scope: bool = False


class AggregateEventsParameters(Model):
    operation: Literal["AggregateEvents"] = "AggregateEvents"
    entity_id: Digest | None = None
    role: str | None = None
    filters: EventFilter
    group_by: AggregateField | None = None
    max_events: int = Field(ge=1, le=AGGREGATE_SCAN_LIMIT, strict=True)
    function: Literal["COUNT", "COUNT_DISTINCT", "SUM", "AVG", "MIN", "MAX"] = "COUNT"
    field: AggregateField | None = None
    metric_role: str | None = None
    group_role: str | None = None
    metric_entity_type: EntityType | None = None
    group_entity_type: EntityType | None = None
    include_entity_seeds: bool = False
    group_order: Literal["KEY_ASC", "KEY_DESC", "VALUE_ASC", "VALUE_DESC"] = "KEY_ASC"
    group_limit: int | None = Field(default=None, ge=1, le=AGGREGATE_SCAN_LIMIT, strict=True)


class GetEventParameters(Model):
    operation: Literal["GetEvent"] = "GetEvent"
    record_id: RecordID | None = None
    # Preconditions on verified upstream evidence before ID lookup, not request arguments.
    seed_filter: EventFilter
    projection: Literal["EVENTS", "OBSERVATIONS"]


class InspectEvidenceParameters(Model):
    operation: Literal["InspectEvidence"] = "InspectEvidence"
    record_id: RecordID | None = None
    seed_filter: EventFilter
    raw_ordinal: None = None


class CorrelateEventParameters(Model):
    operation: Literal["CorrelateEvent"] = "CorrelateEvent"
    rule: Literal["EC.01", "EC.02", "EC.03-O"]
    seed_filter: EventFilter
    seed_scope_fields: tuple[ScopeField, ...]
    # INT.09C must prove the candidate shares the rule scopes and trusted environment.
    verify_both_endpoints: Literal[True] = True
    causal_proof: Literal[False] = False


Parameters = Annotated[
    FindEventsParameters
    | FindEntitiesParameters
    | ExpandEntityParameters
    | AggregateEventsParameters
    | GetEventParameters
    | InspectEvidenceParameters
    | CorrelateEventParameters,
    Field(discriminator="operation"),
]


class RetrievalStep(Model):
    step_id: ObjectiveID
    objective_id: ObjectiveID
    output: ResultOutput
    parameters: Parameters
    dependencies: tuple[ObjectiveID, ...] = ()
    input_bindings: tuple[InputBinding, ...] = Field(default=(), max_length=1)
    page_size: int | None = Field(default=None, ge=1, le=MAX_PAGE, strict=True)
    max_seed_ids: int | None = Field(default=None, ge=1, le=50, strict=True)

    @property
    def operation(self) -> str:
        return self.parameters.operation

    @property
    def request_type(self) -> type[Request]:
        return _REQUEST_TYPES[self.operation]

    @model_validator(mode="after")
    def check_shape(self):
        params = self.parameters
        paged = isinstance(
            params,
            FindEventsParameters | FindEntitiesParameters | ExpandEntityParameters,
        )
        if paged != (self.page_size is not None):
            raise ValueError("Page size does not match operation")
        if bool(self.input_bindings) != (self.max_seed_ids is not None):
            raise ValueError("Seed cap does not match bindings")
        if self.input_bindings:
            binding = self.input_bindings[0]
            if self.dependencies != (binding.upstream_step_id,):
                raise ValueError("Binding requires exactly its typed dependency")
        elif self.dependencies:
            raise ValueError("Dependency has no typed consumer")
        record = isinstance(
            params,
            GetEventParameters | InspectEvidenceParameters | CorrelateEventParameters,
        )
        entity = isinstance(params, ExpandEntityParameters | AggregateEventsParameters)
        literal = (
            getattr(params, "record_id", None)
            if record
            else getattr(params, "entity_id", None)
        )
        if self.input_bindings and (
            not (record or entity)
            or literal is not None
            or self.input_bindings[0].argument
            != ("record_id" if record else "entity_id")
        ):
            raise ValueError("Binding cannot supply this operation")
        if isinstance(
            params,
            GetEventParameters | InspectEvidenceParameters | ExpandEntityParameters,
        ):
            if literal is None and not self.input_bindings:
                raise ValueError("Operation requires an ID or binding")
        if isinstance(params, CorrelateEventParameters) and not self.input_bindings:
            raise ValueError("Correlation requires a verified Event binding")
        outputs = {
            "FindEvents": (Output.EVENTS, Output.EXISTS),
            "FindEntities": (Output.ENTITIES,),
            "ExpandEntity": (Output.EVENTS, Output.EXISTS),
            "GetEvent": (Output(params.projection),)
            if isinstance(params, GetEventParameters)
            else (),
            "InspectEvidence": (Output.EVIDENCE_DETAILS,),
            "CorrelateEvent": (Output.CORRELATIONS,),
            "AggregateEvents": (Output.AGGREGATION,),
        }
        if self.output not in outputs[self.operation]:
            raise ValueError("Operation cannot supply the stated output")
        if isinstance(
            params, ExpandEntityParameters
        ) and params.pin_to_bound_identity_scope != bool(self.input_bindings):
            raise ValueError(
                "Expansion must preserve the identity scope of a bound Entity"
            )
        return self


class RetrievalPlan(Model):
    contract_version: Literal["soc.retrieval-plan.v1"] = "soc.retrieval-plan.v1"
    context: TrustedContext
    budget: RetrievalBudget
    # Steps are serialized in topological order.
    steps: tuple[RetrievalStep, ...] = Field(min_length=1, max_length=MAX_OBJECTIVES)

    @model_validator(mode="after")
    def check_dag_and_budget(self):
        seen: dict[str, RetrievalStep] = {}
        objective_ids = set()
        minimum_calls = 0
        for step in self.steps:
            if step.step_id in seen or step.objective_id in objective_ids:
                raise ValueError("Duplicate step or objective")
            for binding in step.input_bindings:
                source = seen.get(binding.upstream_step_id)
                if source is None or source.output != binding.result_type:
                    raise ValueError(
                        "Unresolved, forward, cyclic or incorrectly typed binding"
                    )
                if binding.result_type == "AGGREGATION" and (
                    not isinstance(source.parameters, AggregateEventsParameters)
                    or not source.parameters.include_entity_seeds
                    or source.parameters.group_by not in {"entity_id", "entity_value"}
                ):
                    raise ValueError("Invalid aggregation source")
            if (step.page_size or 0) > self.budget.page_size or (
                step.max_seed_ids or 0
            ) > self.budget.max_seed_ids:
                raise ValueError("Step exceeds plan limits")
            if isinstance(step.parameters, AggregateEventsParameters):
                if step.parameters.max_events > self.budget.max_aggregate_events:
                    raise ValueError("Aggregation exceeds plan limits")
            partitions = (
                step.parameters.scopes
                if isinstance(step.parameters, FindEntitiesParameters)
                else ()
            )
            minimum_calls += 0 if step.input_bindings else max(1, len(partitions))
            seen[step.step_id] = step
            objective_ids.add(step.objective_id)
        if (
            len(self.steps) > self.budget.max_objectives
            or minimum_calls > self.budget.max_tool_calls
        ):
            raise ValueError("Plan exceeds its minimum call or objective budget")
        return self


class PlanResult(Model):
    status: PlanStatus
    plan: RetrievalPlan | None = None
    reason: str | None = None
    objective_id: ObjectiveID | None = None

    @model_validator(mode="after")
    def check_result(self):
        if self.status is PlanStatus.READY:
            if (
                self.plan is None
                or self.reason is not None
                or self.objective_id is not None
            ):
                raise ValueError("READY requires a plan")
        elif self.plan is not None or not self.reason:
            raise ValueError("Non-READY results require a reason")
        return self


EvidenceKind = Literal[
    "events",
    "entities",
    "relationships",
    "observations",
    "correlations",
    "aggregations",
    "normalized",
    "provenance",
]
Row = dict[str, JsonValue]


class ExecutionStatus(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    SKIPPED = "SKIPPED"


class Existence(StrEnum):
    TRUE = "TRUE"
    FALSE = "FALSE"
    UNKNOWN = "UNKNOWN"


class EvidenceRef(Model):
    kind: EvidenceKind
    key: str


class CorrelationSeedResult(Model):
    record_id: str
    rule: str
    status: Literal["MATCHED", "UNMATCHED", "UNCHECKED"]
    complete: bool


class StepResult(Model):
    step_id: str
    objective_id: str
    operation: str
    status: ExecutionStatus
    evidence: tuple[EvidenceRef, ...] = ()
    diagnostics: tuple[str, ...] = ()
    tool_calls: int = 0
    uncovered_seeds: int = 0
    correlation_seeds: tuple[CorrelationSeedResult, ...] = ()
    observation_scope: str | None = None


class ObjectiveResult(Model):
    objective_id: str
    step_id: str
    output: ResultOutput
    status: ExecutionStatus
    evidence: tuple[EvidenceRef, ...] = ()
    exists: Existence | None = None
    exact_count: int | None = None


class InvestigationEvidenceSet(Model):
    events: dict[str, Row] = Field(default_factory=dict)
    entities: dict[str, Row] = Field(default_factory=dict)
    relationships: dict[str, Row] = Field(default_factory=dict)
    observations: dict[str, Row] = Field(default_factory=dict)
    correlations: dict[str, Row] = Field(default_factory=dict)
    aggregations: dict[str, Row] = Field(default_factory=dict)
    normalized: dict[str, Row] = Field(default_factory=dict)
    provenance: dict[str, Row] = Field(default_factory=dict)
    session_snapshot: Literal[False] = False
    causal_proof: Literal[False] = False


class BudgetUsage(Model):
    tool_calls: int
    max_tool_calls: int
    llm_calls: Literal[0] = 0


class ExecutionResult(Model):
    contract_version: Literal["soc.retrieval-execution.v1"] = (
        "soc.retrieval-execution.v1"
    )
    status: ExecutionStatus
    mode: Mode
    environment_id: str
    graph_target_id: str
    evidence_set: InvestigationEvidenceSet
    steps: tuple[StepResult, ...] = ()
    objectives: tuple[ObjectiveResult, ...] = ()
    budget: BudgetUsage
    diagnostics: tuple[str, ...] = ()
