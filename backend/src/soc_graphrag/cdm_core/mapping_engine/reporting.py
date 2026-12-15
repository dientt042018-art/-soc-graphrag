"""Mapping execution results and source usage for the Event Builder handoff."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from pydantic import JsonValue

from .models import JsonScalar, MappingReference, RawReference
from .transform_runtime_types import TransformProvenance, TransformStatus


class MappingStatus(StrEnum):
    MAPPED = "MAPPED"
    MISSING_DATA = "MISSING_DATA"
    INVALID_DATA = "INVALID_DATA"
    CONFLICT = "CONFLICT"
    ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class MappingIssue:
    code: str
    stage: str
    reason: str
    severity: Literal["error", "warning"]
    rule_id: str | None = None
    source_ref: str | None = None
    target_path: str | None = None
    array_rule_id: str | None = None
    item_index: int | None = None
    transform_id: str | None = None
    step: int | None = None
    input_position: int | None = None
    exception_type: str | None = None


@dataclass(frozen=True, slots=True)
class RuleTrace:
    rule_id: str
    outcome: Literal["STAGED", "SELECTED", "SKIPPED", "FAILED"]
    source_refs: tuple[str, ...] = ()
    targets: tuple[str, ...] = ()
    transform_status: TransformStatus | None = None
    provenance: tuple[TransformProvenance, ...] = ()
    array_rule_id: str | None = None
    item_index: int | None = None


@dataclass(frozen=True, slots=True)
class StagedWrite:
    target_path: str
    value: JsonValue = field(repr=False)
    rule_id: str
    source_refs: tuple[str, ...] = ()
    transform_provenance: tuple[TransformProvenance, ...] = ()
    item_traces: tuple[RuleTrace, ...] = ()


@dataclass(frozen=True, slots=True)
class UnmappedEntry:
    key: str
    value: JsonScalar = field(repr=False)
    rule_id: str
    source_ref: str
    transform_provenance: tuple[TransformProvenance, ...] = ()


@dataclass(frozen=True, slots=True)
class SourceUse:
    source_ref: str
    array_rule_id: str | None = None
    item_index: int | None = None
    read_for_classification: bool = False
    read_for_mapping: bool = False
    consumed_by_mapping: bool = False
    failed_during_mapping: bool = False
    retained_only_in_raw: bool = False


class UnmappedTracker:
    """Track reads and outcomes without storing any source values."""

    def __init__(self, record: dict):
        self._usage: dict[tuple[str, str | None, int | None], set[str]] = {}
        self._inventory(record, "record#", None, None)

    def _inventory(self, value, ref: str, owner: str | None, index: int | None):
        if isinstance(value, dict) and value:
            for key, child in value.items():
                segment = key.replace("~", "~0").replace("/", "~1")
                self._inventory(child, f"{ref}/{segment}", owner, index)
        else:
            self.note(ref, "raw", owner, index)

    def inventory_item(self, item, owner: str, index: int, *, from_record: bool):
        if from_record:
            self._inventory(item, "item#", owner, index)

    def note(
        self, ref: str, action: str, owner: str | None = None, index: int | None = None
    ):
        key = (ref, owner, index) if ref.startswith("item#") else (ref, None, None)
        self._usage.setdefault(key, set()).add(action)

    def results(self) -> tuple[SourceUse, ...]:
        return tuple(
            SourceUse(
                ref,
                owner,
                index,
                read_for_classification="classify" in used,
                read_for_mapping="read" in used,
                consumed_by_mapping="consume" in used,
                failed_during_mapping="fail" in used,
                retained_only_in_raw="raw" in used and "consume" not in used,
            )
            for (ref, owner, index), used in self._usage.items()
        )


@dataclass(frozen=True, slots=True)
class RequiredTarget:
    target_path: str
    state: Literal["PRESENT", "MISSING", "NULL"]


@dataclass(frozen=True, slots=True)
class MappingProvenance:
    processing_run_id: str
    processing_unit_id: str
    raw_refs: tuple[RawReference, ...] = field(repr=False)
    environment_id: str
    source_id: str
    transform_revisions: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class MappingExecutionResult:
    mapping_ref: MappingReference | None
    status: MappingStatus
    staged_writes: tuple[StagedWrite, ...]
    unmapped_tracking: tuple[SourceUse, ...]
    unmapped_entries: tuple[UnmappedEntry, ...]
    mapping_issues: tuple[MappingIssue, ...]
    rule_trace: tuple[RuleTrace, ...]
    provenance: MappingProvenance
    required_targets: tuple[RequiredTarget, ...]
    activity_token: str | None = field(default=None, repr=False)

    @property
    def committable(self) -> bool:
        return self.status is MappingStatus.MAPPED
