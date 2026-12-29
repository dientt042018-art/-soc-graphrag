"""Validated references and local investigation document fields."""

import re
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Coordinate = Annotated[float, Field(ge=-1e8, le=1e8)]
Key = Annotated[str, StringConstraints(min_length=1, max_length=64)]
_RECORD = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Position(Input):
    x: Coordinate
    y: Coordinate


class Node(Input):
    id: Key
    kind: Literal["event", "entity"]
    pin: Digest | None = None
    position: Position | None = None

    @model_validator(mode="after")
    def reference(self) -> Self:
        valid = (_RECORD.fullmatch(self.id) and self.pin if self.kind == "event"
                 else re.fullmatch(r"[0-9a-f]{64}", self.id) and self.pin is None)
        if not valid:
            raise ValueError("Invalid node reference")
        return self


class Link(Input):
    id: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    source: Key
    target: Key
    rule: Literal["EC.01", "EC.02", "EC.03-O"] | None = None
    version: Annotated[str, StringConstraints(min_length=1, max_length=80)] | None = None


class View(Input):
    layout: Literal["entity", "timeline"] = "entity"
    timeline: bool = False
    labels: bool = True
    pan: Position | None = None
    zoom: Annotated[float, Field(ge=0.005, le=50)] | None = None
    timezone: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_+/-]{1,80}$")] = "UTC"
    window: tuple[int, int] | None = None

    @model_validator(mode="after")
    def timeline_window(self) -> Self:
        if self.window and not -8640000000000000 <= self.window[0] < self.window[1] <= 8640000000000000:
            raise ValueError("Invalid timeline window")
        return self


class Note(Input):
    id: UUID
    subject: Key | None = None
    text: Annotated[str, StringConstraints(max_length=4000)]
    updated_ms: int = 0
    created_ms: int = 0


class Create(Input):
    id: UUID
    title: Title


class Revision(Input):
    expected_revision: Annotated[int, Field(ge=1)]


class Save(Revision):
    mutation_id: UUID
    imports: Annotated[list[UUID], Field(max_length=12)] = Field(default_factory=list)
    title: Title | None = None
    view: View | None = None
    nodes: Annotated[list[Node], Field(max_length=1000)] = Field(default_factory=list)
    links: Annotated[list[Link], Field(max_length=3000)] = Field(default_factory=list)
    remove_nodes: Annotated[list[Key], Field(max_length=1000)] = Field(default_factory=list)
    notes: Annotated[list[Note], Field(max_length=100)] = Field(default_factory=list)
    remove_notes: Annotated[list[UUID], Field(max_length=100)] = Field(default_factory=list)

class EvidenceKey(Input):
    stage: Annotated[int, Field(ge=1, le=128)]
    kind: Literal["events", "entities", "relationships", "correlations"]
    key: Annotated[str, StringConstraints(min_length=1, max_length=160)]


class Import(Input):
    response_id: UUID
    evidence: Annotated[list[EvidenceKey], Field(min_length=1, max_length=8)]
