"""Projection values and transaction outcomes for one normalized record."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from ..extraction.models import ExtractionDiagnostic, ExtractionStatus, ProfileReference
from ..resolution.models import PolicySnapshotReference
from ..schema import GraphNode, GraphRelationship


class ProjectionError(RuntimeError):
    """Base exception for the projection boundary."""


class ProjectionContractError(ProjectionError):
    """The proposed input or projection shape is invalid."""


class ProjectionIntegrityError(ProjectionError):
    """Pinned evidence is unreadable or the persisted graph is inconsistent."""


class ProjectionConflict(ProjectionError):
    """The requested projection conflicts with the current immutable state."""


class ProjectionStorageError(ProjectionError):
    """The graph storage operation failed."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class CommitOutcomeUnknown(ProjectionStorageError):
    """The caller must reconcile by repeating the same requested projection."""


class ProjectionStatus(StrEnum):
    CREATED = "CREATED"
    UNCHANGED = "UNCHANGED"
    REPLACED = "REPLACED"
    SKIPPED = "SKIPPED"


class SkipReason(StrEnum):
    PARTIAL_WITHOUT_CANDIDATES = "PARTIAL_WITHOUT_CANDIDATES"
    UNSUPPORTED_PROFILE = "UNSUPPORTED_PROFILE"


@dataclass(frozen=True, slots=True)
class ProjectionUnit:
    record_id: str
    environment_id: UUID
    source_id: UUID
    payload_sha256: str
    graph_schema_version: str
    projection_version: str
    profile_ref: ProfileReference
    resolver_version: str
    policy_snapshot_ref: PolicySnapshotReference
    extraction_status: ExtractionStatus
    diagnostics: tuple[ExtractionDiagnostic, ...]
    nodes: tuple[GraphNode, ...]
    relationships: tuple[GraphRelationship, ...]
    fingerprint: str


@dataclass(frozen=True, slots=True)
class ProjectionResult:
    record_id: str
    status: ProjectionStatus
    fingerprint: str | None = None
    skip_reason: SkipReason | None = None
    diagnostics: tuple[ExtractionDiagnostic, ...] = ()
