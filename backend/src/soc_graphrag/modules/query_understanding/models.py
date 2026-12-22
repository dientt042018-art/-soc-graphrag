from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from soc_graphrag.infrastructure.llm import ProviderDiagnostic

CONTRACT = "soc.query-understanding.v2"
MAX_OBJECTIVES = 8
ObjectiveID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
Scope = Annotated[str, StringConstraints(min_length=1, max_length=512)]
Timestamp = Annotated[int, Field(ge=-8640000000000000, le=8640000000000000)]
ClassUID = Literal[2004, 3002, 4001, 4002, 4003]
EntityType = Literal["Account", "Device", "IPAddress", "Domain", "URL"]
Rule = Literal["EC.01", "EC.02", "EC.03-O", "EC.03", "EC.04", "EC.05"]
Group = Literal["class_uid", "source_event_type", "source_id", "status_id", "scope_status"]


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
    COUNT = "COUNT"
    GROUPED_COUNTS = "GROUPED_COUNTS"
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
        if any(identifier.version != 4 for identifier in (
            self.environment_id, self.graph_target_id, *self.allowed_source_ids,
            *([self.selected_source_id] if self.selected_source_id else []),
        )):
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
        if self.start_ms is not None and self.end_ms is not None and self.start_ms > self.end_ms:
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
    kind: Literal["LITERAL"]
    value_type: Literal["IP", "USERNAME", "HOSTNAME", "EVENT_ID", "ENTITY_ID", "DOMAIN", "URL"]
    value: Text


class ObjectiveSubject(Model):
    kind: Literal["OBJECTIVE"]
    objective_id: ObjectiveID
    result_type: Literal["EVENTS", "ENTITIES"]


class Constraints(TimeWindow):
    class_uid: ClassUID | None = None
    source_event_type: Text | None = None
    status_id: Annotated[int, Field(ge=0, le=2**53 - 1)] | None = None
    entity_type: EntityType | None = None
    source_id: UUID | None = None
    scope: Scope | None = None
    relationship_role: Text | None = None
    correlation_rule: Rule | None = None
    group_by: Group | None = None


class Objective(Model):
    objective_id: ObjectiveID
    goal: Text
    subjects: tuple[LiteralSubject | ObjectiveSubject, ...] = Field(max_length=8)
    constraints: Constraints
    depends_on: tuple[ObjectiveID, ...] = Field(default=(), max_length=MAX_OBJECTIVES - 1)
    expected_output: Output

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
