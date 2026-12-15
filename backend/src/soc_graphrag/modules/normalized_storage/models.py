"""Persistence results and records for READY normalized events."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from soc_graphrag.cdm_core.contracts import MappingReference
from soc_graphrag.cdm_core.mapping_engine.processing_decision import ProcessingStatus


class PersistenceStatus(StrEnum):
    STORED = "STORED"
    ALREADY_STORED = "ALREADY_STORED"
    SKIPPED = "SKIPPED"


class NormalizedStorageError(RuntimeError):
    """Base error for normalized persistence."""


class NormalizedIntegrityError(NormalizedStorageError):
    """The READY handoff or its raw references fail integrity checks."""


class NormalizedIdentityConflict(NormalizedStorageError):
    """This processing identity already has a different payload or lineage."""


class NormalizedStorageUnavailable(NormalizedStorageError):
    """The SQLite operation could not be completed."""


@dataclass(frozen=True, slots=True)
class NormalizedRawReference:
    raw_record_id: UUID
    ordinal: int
    reference_json: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class NormalizedEvent:
    event_id: UUID
    processing_run_id: str
    processing_unit_id: str
    environment_id: UUID
    source_id: UUID
    class_uid: int
    event_time: int | None
    payload_json: str = field(repr=False)
    payload_sha256: str
    mapping_ref: MappingReference
    schema_version: str
    schema_compile_version: int
    schema_sha256: str
    transform_revisions: tuple[tuple[str, str], ...]
    validation_report: bytes = field(repr=False)
    validation_report_sha256: str
    validation_correlation_id: str
    validation_status: str
    toolkit_version: str
    evidence_quality_status: str
    evidence_policy_id: str
    evidence_policy_version: str
    decision_policy_version: str
    graph_eligible: bool
    stored_at: datetime

    def lineage(self) -> tuple:
        return (
            self.mapping_ref,
            self.schema_version,
            self.schema_compile_version,
            self.schema_sha256,
            self.transform_revisions,
            self.evidence_policy_id,
            self.evidence_policy_version,
            self.decision_policy_version,
            self.graph_eligible,
        )


@dataclass(frozen=True, slots=True)
class GraphHandoffItem:
    event: NormalizedEvent
    raw_references: tuple[NormalizedRawReference, ...]


@dataclass(frozen=True, slots=True)
class GraphHandoffPage:
    items: tuple[GraphHandoffItem, ...]
    next_after_event_id: UUID | None


@dataclass(frozen=True, slots=True)
class PersistenceResult:
    status: PersistenceStatus
    processing_status: ProcessingStatus
    event: NormalizedEvent | None = field(default=None, repr=False)
