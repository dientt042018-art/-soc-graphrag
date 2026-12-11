"""SOC handoff around the native CDM5 Event Builder result."""

from dataclasses import dataclass, field
from typing import Literal

from pydantic import JsonValue

from soc_graphrag.cdm_core.contracts import (
    CoreEventBuildResult,
    EventBuildIssue,
    EventBuildProvenance,
    EventBuildStatus,
)

from ..mapping import MappingResult


@dataclass(frozen=True, slots=True)
class EventBuildResult:
    mapping: MappingResult = field(repr=False)
    native: CoreEventBuildResult | None = field(default=None, repr=False)
    gate_issue: EventBuildIssue | None = None

    def __post_init__(self) -> None:
        if (self.native is None) == (self.gate_issue is None):
            raise ValueError("Expected either a native result or a gate issue")

    @property
    def candidate_event(self) -> dict[str, JsonValue] | None:
        return self.native.candidate_event if self.native is not None else None

    @property
    def event_build_status(self) -> EventBuildStatus:
        return (
            self.native.event_build_status if self.native else EventBuildStatus.REJECTED
        )

    @property
    def event_build_issues(self) -> tuple[EventBuildIssue, ...]:
        if self.gate_issue is not None:
            return (self.gate_issue,)
        assert self.native is not None
        return self.native.event_build_issues

    @property
    def provenance(self) -> EventBuildProvenance | None:
        return self.native.provenance if self.native is not None else None

    @property
    def processing_status(self) -> Literal["PENDING_VALIDATION", "HOLD"]:
        return self.native.processing_status if self.native is not None else "HOLD"
