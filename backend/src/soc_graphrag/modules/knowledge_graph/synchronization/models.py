"""Persisted state for on-demand graph synchronization."""

import json
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from ..extraction.profiles import profile_references
from ..resolution.models import RESOLVER_VERSION
from ..schema import GRAPH_SCHEMA_VERSION, IDENTITY_VERSION, PROJECTION_VERSION


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS"
    INTERRUPTED = "INTERRUPTED"
    BLOCKED = "BLOCKED"


class ItemStatus(StrEnum):
    PENDING = "PENDING"
    PROJECTING = "PROJECTING"
    PROJECTED = "PROJECTED"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"
    RETRY_WAIT = "RETRY_WAIT"
    COMMIT_UNKNOWN = "COMMIT_UNKNOWN"


class JobType(StrEnum):
    INCREMENTAL = "INCREMENTAL"
    REPROJECT = "REPROJECT"


class RetryPhase(StrEnum):
    PREPARE = "PREPARE"
    APPLY = "APPLY"
    ACK = "ACK"
    RECONCILE = "RECONCILE"


class SyncError(RuntimeError):
    """The requested operation could not be completed safely."""


class SyncBlocked(SyncError):
    """The target, job state or durable intent requires operator attention."""


class SyncStateError(SyncError):
    """The requested transition does not match persisted synchronization state."""


class SyncStorageError(SyncError):
    """A SQLite or control-plane storage operation failed."""


class TargetMismatch(SyncBlocked):
    """The server or ownership marker does not match the SQLite binding."""


@dataclass(frozen=True, slots=True)
class TargetIdentity:
    target_id: str
    database_id: str
    database_name: str
    generation: str
    owner_id: str
    owner_path_sha256: str


@dataclass(frozen=True, slots=True)
class SyncJob:
    job_id: UUID
    target: TargetIdentity
    environment_id: UUID
    source_id: UUID | None
    status: JobStatus
    policy_sha256: str
    policy_as_of: str
    compatibility: str
    created_at: str
    started_at: str | None
    finished_at: str | None
    block_reason: str | None
    job_type: JobType
    initialization_pending: bool


@dataclass(frozen=True, slots=True)
class SyncItem:
    job_id: UUID
    event_id: UUID
    status: ItemStatus
    attempts: int
    expected_fingerprint: str | None
    desired_fingerprint: str | None
    outcome: str | None
    skip_reason: str | None
    error_code: str | None
    updated_at: str
    retry_count: int
    retry_phase: RetryPhase | None
    next_retry_at: str | None


@dataclass(frozen=True, slots=True)
class TargetVerification:
    target_id: str
    confirmed: int
    present: int
    pending: int
    findings: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class JobSummary:
    job: SyncJob
    counts: dict[str, int]


def compatibility_pin() -> str:
    return json.dumps(
        {
            "graph_schema": GRAPH_SCHEMA_VERSION,
            "projection": PROJECTION_VERSION,
            "identity": IDENTITY_VERSION,
            "resolver": RESOLVER_VERSION,
            "extraction": {
                profile.profile_id: profile.version for profile in profile_references()
            },
        },
        sort_keys=True,
        separators=(",", ":"),
    )
