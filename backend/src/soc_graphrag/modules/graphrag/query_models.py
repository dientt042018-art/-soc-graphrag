from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Scope = Annotated[str, StringConstraints(min_length=1, max_length=512)]
Timestamp = Annotated[int, Field(ge=-8640000000000000, le=8640000000000000)]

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
