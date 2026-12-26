import json
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
    TypeAdapter,
    ValidationInfo,
    model_validator,
)

from soc_graphrag.infrastructure.llm import ProviderDiagnostic
from soc_graphrag.modules.graph_retrieval.graph import (
    _AGGREGATE_FIELDS,
    _AGGREGATE_NUMERIC_FIELDS,
    _COMPARISONS,
    _NUMERIC_PROPERTIES,
    _TEXT_PROPERTIES,
    AGGREGATE_SCAN_LIMIT,
)
from soc_graphrag.modules.knowledge_graph.schema_v21 import RELATIONSHIP_TARGETS

CONTRACT = "soc.query-understanding.v2"
MAX_OBJECTIVES = 8
ObjectiveID = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
]
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)
]
Scope = Annotated[str, StringConstraints(min_length=1, max_length=512)]
Timestamp = Annotated[int, Field(ge=-8640000000000000, le=8640000000000000)]
ClassUID = Literal[2004, 3002, 4001, 4002, 4003]
EntityType = Literal["Account", "Device", "IPAddress", "Domain", "URL"]
Rule = Literal["EC.01", "EC.02", "EC.03-O"]
RelationshipRole = Literal[tuple(sorted(RELATIONSHIP_TARGETS))]
SUBJECT_ENTITY_TYPES = {
    "IP": "IPAddress",
    "USERNAME": "Account",
    "HOSTNAME": "Device",
    "DOMAIN": "Domain",
    "URL": "URL",
}


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Mode(StrEnum):
    QUERY = "QUERY"
    INVESTIGATION = "INVESTIGATION"


class Capability(StrEnum):
    FIND_EVENTS = "FindEvents"
    FIND_ENTITIES = "FindEntities"
    GET_EVENT = "GetEvent"
    EXPAND_ENTITY = "ExpandEntity"
    CORRELATE = "CorrelateEvent"
    AGGREGATE = "AggregateEvents"
    INSPECT = "InspectEvidence"


class State(StrEnum):
    READY = "READY"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    UNSUPPORTED = "UNSUPPORTED"
    INVALID_OUTPUT = "INVALID_OUTPUT"


class Output(StrEnum):
    EVENTS = "EVENTS"
    ENTITIES = "ENTITIES"
    OBSERVATIONS = "OBSERVATIONS"
    CORRELATIONS = "CORRELATIONS"
    AGGREGATION = "AGGREGATION"
    EXISTS = "EXISTS"
    EVIDENCE_DETAILS = "EVIDENCE_DETAILS"


class Reason(StrEnum):
    AMBIGUOUS_REQUEST = "AMBIGUOUS_REQUEST"
    SCOPE_REQUIRED = "SCOPE_REQUIRED"
    TIME_REQUIRED = "TIME_REQUIRED"
    SEED_REQUIRED = "SEED_REQUIRED"
    INVESTIGATION_MODE_REQUIRED = "INVESTIGATION_MODE_REQUIRED"
    UNSUPPORTED_DATA = "UNSUPPORTED_DATA"
    UNSUPPORTED_CAPABILITY = "UNSUPPORTED_CAPABILITY"
    BLOCKED_CORRELATION = "BLOCKED_CORRELATION"


class TrustedContext(Model):
    mode: Mode
    environment_id: UUID
    graph_target_id: UUID
    allow_all_sources: bool = False
    allowed_source_ids: tuple[UUID, ...] = Field(default=(), max_length=128)
    allowed_scopes: tuple[Scope, ...] = Field(default=(), max_length=128)
    selected_source_id: UUID | None = None
    selected_scope: Scope | None = None
    capabilities: frozenset[Capability] = frozenset(Capability)

    @model_validator(mode="after")
    def check_authority(self):
        if any(
            identifier.version != 4
            for identifier in (
                self.environment_id,
                self.graph_target_id,
                *self.allowed_source_ids,
                *([self.selected_source_id] if self.selected_source_id else []),
            )
        ):
            raise ValueError("Trusted runtime identifiers must be UUIDv4")
        if not (self.allow_all_sources or self.allowed_source_ids):
            raise ValueError("Trusted source access must be explicit")
        if self.selected_source_id and not self.permits_source(self.selected_source_id):
            raise ValueError("Selected source is not authorized")
        if self.selected_scope and self.selected_scope not in self.allowed_scopes:
            raise ValueError("Selected scope is not authorized")
        return self

    def permits_source(self, value: UUID) -> bool:
        return self.allow_all_sources or value in self.allowed_source_ids


class TimeWindow(Model):
    start_ms: Timestamp | None = None
    end_ms: Timestamp | None = None

    @model_validator(mode="after")
    def check_order(self):
        if (
            self.start_ms is not None
            and self.end_ms is not None
            and self.start_ms > self.end_ms
        ):
            raise ValueError("Start exceeds end")
        return self


class QueryRequest(Model):
    question: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    context: TrustedContext
    time: TimeWindow | None = None

    @model_validator(mode="after")
    def check_question(self):
        if not self.question.strip():
            raise ValueError("Question must contain text")
        return self


class LiteralSubject(Model):
    kind: Literal["LITERAL"] = "LITERAL"
    value_type: Literal[
        "IP", "USERNAME", "HOSTNAME", "EVENT_ID", "ENTITY_ID", "DOMAIN", "URL"
    ]
    value: Text
    relationship_role: RelationshipRole | None = None

    @model_validator(mode="after")
    def validate_role(self):
        if self.relationship_role is not None and self.value_type != "ENTITY_ID":
            if (
                SUBJECT_ENTITY_TYPES.get(self.value_type)
                not in RELATIONSHIP_TARGETS[self.relationship_role]
            ):
                raise ValueError("Relationship role does not match subject type")
        return self


class ObjectiveSubject(Model):
    kind: Literal["OBJECTIVE"] = "OBJECTIVE"
    objective_id: ObjectiveID
    source_role: RelationshipRole | None = None
    relationship_role: RelationshipRole | None = None


_SUBJECTS = TypeAdapter(tuple[LiteralSubject | ObjectiveSubject, ...])


class PropertyFilter(Model):
    property: Literal[tuple(sorted(_NUMERIC_PROPERTIES.keys() | _TEXT_PROPERTIES))]
    operator: Literal[tuple(_COMPARISONS)]
    value: StrictInt | Text

    @model_validator(mode="after")
    def validate_comparison(self):
        if self.property in _NUMERIC_PROPERTIES:
            if (
                type(self.value) is not int
                or not 0 <= self.value <= _NUMERIC_PROPERTIES[self.property]
            ):
                raise ValueError("Invalid integer property value")
        elif not isinstance(self.value, str) or self.operator not in ("=", "<>"):
            raise ValueError("Invalid text property comparison")
        return self


class AggregationTarget(Model):
    target: Literal["EVENT", "EVENT_PROPERTY", "ENTITY_ID", "ENTITY_VALUE"]
    property: Literal[tuple(sorted(_AGGREGATE_FIELDS))] | None = None
    entity_type: EntityType | None = None
    relationship_role: RelationshipRole | None = None

    @model_validator(mode="after")
    def validate_target(self):
        if (self.property is not None) != (self.target == "EVENT_PROPERTY"):
            raise ValueError("Only EVENT_PROPERTY requires a property")
        if self.target in ("ENTITY_ID", "ENTITY_VALUE"):
            if self.entity_type not in RELATIONSHIP_TARGETS.get(
                self.relationship_role, ()
            ):
                raise ValueError(
                    "Entity aggregation requires a compatible type and role"
                )
        elif self.entity_type is not None or self.relationship_role is not None:
            raise ValueError("Entity type and role require an entity target")
        return self


class Aggregation(AggregationTarget):
    operation: Literal["COUNT", "COUNT_DISTINCT", "SUM", "AVG", "MIN", "MAX"]
    group_by: AggregationTarget | None = None
    order: Literal["KEY_ASC", "KEY_DESC", "VALUE_ASC", "VALUE_DESC"] = "KEY_ASC"
    limit: Annotated[int, Field(strict=True, ge=1, le=AGGREGATE_SCAN_LIMIT)] | None = (
        None
    )

    @model_validator(mode="after")
    def validate_operation(self):
        if (
            self.operation in ("SUM", "AVG", "MIN", "MAX")
            and self.property not in _AGGREGATE_NUMERIC_FIELDS
        ):
            raise ValueError(
                "Numeric aggregation requires a supported integer property"
            )
        if self.group_by is None and (
            self.limit is not None or self.order != "KEY_ASC"
        ):
            raise ValueError("Ordering and limits require grouping")
        if self.group_by is not None and self.group_by.target == "EVENT":
            raise ValueError("Grouping requires a property or entity target")
        return self


class Constraints(TimeWindow):
    class_uid: ClassUID | None = None
    source_event_type: Text | None = None
    status_id: Annotated[int, Field(ge=0, le=2**53 - 1)] | None = None
    entity_type: EntityType | None = None
    source_id: UUID | None = None
    scope: Scope | None = None
    relationship_role: Text | None = None
    correlation_rule: Rule | None = None
    property_filters: tuple[PropertyFilter, ...] | None = Field(
        default=None, max_length=16
    )


class Objective(Model):
    objective_id: ObjectiveID
    subjects: tuple[LiteralSubject | ObjectiveSubject, ...] = Field(
        default=(), max_length=8
    )
    constraints: Constraints = Field(default_factory=Constraints)
    expected_output: Output
    aggregation: Aggregation | None = None

    @model_validator(mode="before")
    @classmethod
    def read_legacy_counts(cls, value, info: ValidationInfo):
        # Prompt examples and evaluation fixtures still use the old wire format.
        if not isinstance(value, dict):
            return value
        constraints = value.get("constraints")
        output = value.get("expected_output")
        if not isinstance(constraints, dict):
            constraints = None
        group = constraints.get("group_by") if constraints is not None else None
        if group is None and constraints is not None and "group_by" in constraints:
            value = {
                **value,
                "constraints": {
                    k: v for k, v in constraints.items() if k != "group_by"
                },
            }
        if (
            output in ("COUNT", "GROUPED_COUNTS")
            and value.get("aggregation") is None
            and (output == "GROUPED_COUNTS") == (group is not None)
        ):
            aggregation = {"operation": "COUNT", "target": "EVENT"}
            if group is not None:
                aggregation["group_by"] = {
                    "target": "EVENT_PROPERTY",
                    "property": group,
                }
                value = {
                    **value,
                    "constraints": {
                        k: v for k, v in constraints.items() if k != "group_by"
                    },
                }
            value = {
                **value,
                "expected_output": Output.AGGREGATION,
                "aggregation": aggregation,
            }
        if info.mode == "json":
            # The before hook receives Python objects. Retain strict JSON rules
            # for arrays, UUIDs and enums when passing them to the inner model.
            value = dict(value)
            if "subjects" in value:
                value["subjects"] = _SUBJECTS.validate_json(
                    json.dumps(value["subjects"]), strict=True
                )
            if "constraints" in value:
                value["constraints"] = Constraints.model_validate_json(
                    json.dumps(value["constraints"]), strict=True
                )
            if "expected_output" in value:
                value["expected_output"] = Output(value["expected_output"])
        return value

    @model_validator(mode="after")
    def validate_aggregation(self):
        if (self.expected_output is Output.AGGREGATION) != (
            self.aggregation is not None
        ):
            raise ValueError("AGGREGATION requires its own configuration")
        return self

    @property
    def referenced_objective_ids(self) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(
                subject.objective_id
                for subject in self.subjects
                if isinstance(subject, ObjectiveSubject)
            )
        )


class Interpretation(Model):
    status: Literal["READY", "NEEDS_CLARIFICATION", "UNSUPPORTED"]
    objectives: tuple[Objective, ...] = Field(max_length=MAX_OBJECTIVES)
    reason: Reason | None = None


class Attempt(Model):
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class QueryResult(Model):
    contract_version: Literal["soc.query-understanding.v2"] = CONTRACT
    request: QueryRequest
    mode: Mode
    status: State | None = None
    objectives: tuple[Objective, ...] = ()
    execution_order: tuple[str, ...] = ()
    # Backend anchor bounds. An empty window still marks a supplementary result.
    supplementary_time: TimeWindow | None = None
    clarification: str | None = None
    reason: str | None = None
    provider_error: str | None = None
    provider_diagnostic: ProviderDiagnostic | None = None
    attempts: tuple[Attempt, ...] = ()
