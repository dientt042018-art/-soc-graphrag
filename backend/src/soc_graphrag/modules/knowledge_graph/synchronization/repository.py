"""Atomic job membership, guarded transitions and current graph projection state."""

import json
import sqlite3
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import astuple, fields
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase

from .models import (
    ItemStatus,
    JobStatus,
    JobSummary,
    JobType,
    RetryPhase,
    SyncBlocked,
    SyncItem,
    SyncJob,
    SyncStateError,
    SyncStorageError,
    TargetIdentity,
    TargetMismatch,
)

_TARGET_FIELDS = tuple(field.name for field in fields(TargetIdentity))


def policy_time(value: datetime) -> str:
    return (
        value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )


def _target(row):
    return TargetIdentity(*(row[field] for field in _TARGET_FIELDS))


def _job(row):
    return SyncJob(
        UUID(row["job_id"]),
        _target(row),
        UUID(row["environment_id"]),
        UUID(row["source_id"]) if row["source_id"] else None,
        JobStatus(row["status"]),
        row["policy_sha256"],
        row["policy_as_of"],
        row["compatibility"],
        row["created_at"],
        row["started_at"],
        row["finished_at"],
        row["block_reason"],
        JobType(row["job_type"]),
        bool(row["initialization_pending"]),
    )


def _item(row):
    return SyncItem(
        UUID(row["job_id"]),
        UUID(row["event_id"]),
        ItemStatus(row["status"]),
        row["attempts"],
        row["expected_fingerprint"],
        row["desired_fingerprint"],
        row["outcome"],
        row["skip_reason"],
        row["error_code"],
        row["updated_at"],
        row["retry_count"],
        RetryPhase(row["retry_phase"]) if row["retry_phase"] else None,
        row["next_retry_at"],
    )


def _require_one(cursor):
    if cursor.rowcount != 1:
        raise SyncStateError("Synchronization transition has no matching current state")


class GraphSyncRepository:
    def __init__(
        self,
        database: SQLiteDatabase,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.database = database
        self.clock = clock

    @contextmanager
    def _connect(self, *, write=False):
        if not self.database.path.is_file():
            raise SyncStorageError(
                "Synchronization requires an existing migrated SQLite database"
            )
        try:
            session = (
                self.database.connect(immediate=True)
                if write
                else self.database.read_only()
            )
            with session as connection:
                connection.row_factory = sqlite3.Row
                yield connection
        except sqlite3.IntegrityError:
            raise SyncStateError(
                "Synchronization constraint or foreign key was violated"
            ) from None
        except (sqlite3.Error, OSError):
            raise SyncStorageError(
                "Synchronization SQLite operation failed. Check migration 0006 and database access."
            ) from None

    def _now(self):
        return policy_time(self.clock())

    @staticmethod
    def _binding(connection, target_id, database_id):
        rows = connection.execute(
            f"""
            SELECT DISTINCT {", ".join(_TARGET_FIELDS)} FROM graph_sync_jobs
            WHERE target_id = ? OR database_id = ?
        """,
            (target_id, database_id),
        ).fetchall()
        if len(rows) > 1:
            raise TargetMismatch("Conflicting graph ownership bindings in SQLite")
        return _target(rows[0]) if rows else None

    def binding(self, target_id, database_id):
        with self._connect() as connection:
            return self._binding(connection, target_id, database_id)

    @staticmethod
    def _guard(connection, target: TargetIdentity, *, allow_job=None):
        if connection.execute(
            """
            SELECT 1 FROM graph_sync_jobs AS j
            WHERE (j.target_id = ? OR j.database_id = ?) AND j.job_id <> ? AND (
                j.status IN ('QUEUED','RUNNING','INTERRUPTED','BLOCKED')
                OR EXISTS (SELECT 1 FROM graph_sync_job_items AS i WHERE i.job_id=j.job_id
                    AND i.status IN ('PROJECTING','COMMIT_UNKNOWN','RETRY_WAIT'))
            ) LIMIT 1
        """,
            (target.target_id, target.database_id, str(allow_job) if allow_job else ""),
        ).fetchone():
            raise SyncBlocked(
                "Target has an active job or unresolved projection intent"
            )

    def create(
        self,
        target,
        environment_id,
        source_id,
        policy,
        compatibility,
        *,
        job_type=JobType.INCREMENTAL,
        event_ids: tuple[UUID, ...] | None = None,
        initialization_pending=False,
    ) -> JobSummary:
        job_id = uuid4()
        now = self._now()
        scope = (str(environment_id), str(source_id) if source_id else None)
        with self._connect(write=True) as connection:
            existing = self._binding(connection, target.target_id, target.database_id)
            if existing is not None and existing != target:
                raise TargetMismatch(
                    "Stored graph binding differs from the selected target"
                )
            if initialization_pending and existing is not None:
                raise TargetMismatch(
                    "Initialization requires a new SQLite ownership binding"
                )
            self._guard(connection, target)
            connection.execute(
                f"""
                INSERT INTO graph_sync_jobs
                    (job_id, {", ".join(_TARGET_FIELDS)}, environment_id, source_id, status,
                     policy_sha256, policy_as_of, compatibility, created_at, job_type, initialization_pending)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'QUEUED', ?, ?, ?, ?, ?, ?)
            """,
                (
                    str(job_id),
                    *astuple(target),
                    *scope,
                    policy.sha256,
                    policy_time(policy.as_of),
                    compatibility,
                    now,
                    job_type,
                    initialization_pending,
                ),
            )
            if job_type is JobType.REPROJECT:
                requested = (
                    None
                    if event_ids is None
                    else json.dumps([str(value) for value in event_ids])
                )
                inserted = connection.execute(
                    """
                    INSERT INTO graph_sync_job_items(job_id,event_id,status,expected_fingerprint,updated_at)
                    SELECT ?, n.event_id, 'PENDING', p.fingerprint, ? FROM graph_projection_state AS p
                    JOIN normalized_events AS n ON n.event_id=p.event_id
                    WHERE p.target_id=? AND n.graph_eligible=1 AND n.environment_id=? AND (? IS NULL OR n.source_id=?)
                        AND (? IS NULL OR n.event_id IN (SELECT value FROM json_each(?)))
                """,
                    (
                        str(job_id),
                        now,
                        target.target_id,
                        *scope,
                        scope[1],
                        requested,
                        requested,
                    ),
                ).rowcount
                if event_ids is not None and inserted != len(event_ids):
                    raise SyncStateError(
                        "Every requested record must be projected and in the selected scope"
                    )
                return self._summary(connection, job_id)
            connection.execute(
                """
                INSERT INTO graph_sync_job_items(job_id,event_id,status,updated_at)
                SELECT ?, n.event_id, 'PENDING', ? FROM normalized_events AS n
                WHERE n.graph_eligible = 1 AND n.environment_id = ? AND (? IS NULL OR n.source_id = ?)
                    AND NOT EXISTS (SELECT 1 FROM graph_projection_state AS p
                        WHERE p.target_id = ? AND p.event_id = n.event_id)
                    AND NOT EXISTS (SELECT 1 FROM graph_sync_job_items AS i
                        JOIN graph_sync_jobs AS j ON j.job_id=i.job_id
                        WHERE j.target_id = ? AND i.event_id = n.event_id AND (
                            i.status IN ('FAILED','RETRY_WAIT')
                            OR (i.status = 'SKIPPED' AND j.compatibility = ?)))
            """,
                (
                    str(job_id),
                    now,
                    scope[0],
                    scope[1],
                    scope[1],
                    target.target_id,
                    target.target_id,
                    compatibility,
                ),
            )
            return self._summary(connection, job_id)

    @staticmethod
    def _summary(connection, job_id):
        row = connection.execute(
            "SELECT * FROM graph_sync_jobs WHERE job_id = ?", (str(job_id),)
        ).fetchone()
        if row is None:
            raise SyncStateError("Synchronization job does not exist")
        counts = dict(
            connection.execute(
                """
            SELECT status,count(*) FROM graph_sync_job_items WHERE job_id=? GROUP BY status
        """,
                (str(job_id),),
            ).fetchall()
        )
        return JobSummary(_job(row), counts)

    def summary(self, job_id) -> JobSummary:
        with self._connect() as connection:
            return self._summary(connection, job_id)

    def items(self, job_id) -> tuple[SyncItem, ...]:
        with self._connect() as connection:
            return tuple(
                _item(row)
                for row in connection.execute(
                    """
                SELECT * FROM graph_sync_job_items WHERE job_id=? ORDER BY event_id
            """,
                    (str(job_id),),
                )
            )

    def start(self, job_id, *, resume=False, retry_failed=False) -> None:
        with self._connect(write=True) as connection:
            summary = self._summary(connection, job_id)
            allowed = {JobStatus.QUEUED, JobStatus.INTERRUPTED}
            if resume:
                allowed.update((JobStatus.RUNNING, JobStatus.BLOCKED))
                if retry_failed or summary.counts.get(ItemStatus.RETRY_WAIT):
                    allowed.add(JobStatus.COMPLETED_WITH_ERRORS)
            if summary.job.status not in allowed or summary.job.initialization_pending:
                raise SyncBlocked("Synchronization job is not runnable")
            self._guard(connection, summary.job.target, allow_job=job_id)
            _require_one(
                connection.execute(
                    """
                UPDATE graph_sync_jobs SET status='RUNNING', started_at=coalesce(started_at, ?), finished_at=NULL, block_reason=NULL
                WHERE job_id=?
            """,
                    (self._now(), str(job_id)),
                )
            )

    def pending_initialization(self, job_id) -> bool:
        with self._connect() as connection:
            job = self._summary(connection, job_id).job
            self._guard(connection, job.target, allow_job=job_id)
            if not job.initialization_pending:
                return False
            row = connection.execute(
                """
                SELECT EXISTS (SELECT 1 FROM graph_sync_jobs WHERE target_id=? AND job_id<>?)
                    OR EXISTS (SELECT 1 FROM graph_projection_state WHERE target_id=?)
                    OR EXISTS (SELECT 1 FROM graph_sync_job_items WHERE job_id=? AND attempts<>0)
            """,
                (job.target.target_id, str(job_id), job.target.target_id, str(job_id)),
            ).fetchone()
            if job.started_at is not None or row[0]:
                raise TargetMismatch(
                    "Initialization intent conflicts with prior graph activity"
                )
            return True

    def confirm_initialization(self, job_id) -> None:
        with self._connect(write=True) as connection:
            _require_one(
                connection.execute(
                    """
                UPDATE graph_sync_jobs SET initialization_pending=0 WHERE job_id=? AND initialization_pending=1
                    AND started_at IS NULL AND status IN ('QUEUED','BLOCKED')
            """,
                    (str(job_id),),
                )
            )

    def inflight(self, job_id) -> SyncItem | None:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM graph_sync_job_items WHERE job_id=? AND status IN ('PROJECTING','COMMIT_UNKNOWN') LIMIT 2
            """,
                (str(job_id),),
            ).fetchall()
            if len(rows) > 1:
                raise SyncBlocked("Multiple unresolved intents exist for one job")
            return _item(rows[0]) if rows else None

    def claim(
        self, job_id, *, failed_event=None, unknown_event=None
    ) -> SyncItem | None:
        now = self._now()
        if unknown_event is not None:
            predicate = "event_id=? AND status='COMMIT_UNKNOWN' AND (next_retry_at IS NULL OR next_retry_at<=?)"
            args = (str(unknown_event), now)
        elif failed_event is not None:
            predicate = "event_id=? AND status='FAILED'"
            args = (str(failed_event),)
        else:
            predicate = """event_id=(SELECT event_id FROM graph_sync_job_items WHERE job_id=? AND
                (status='PENDING' OR (status='RETRY_WAIT' AND (next_retry_at IS NULL OR next_retry_at<=?)))
                ORDER BY CASE WHEN status='RETRY_WAIT' AND retry_phase='ACK' THEN 0 ELSE 1 END, event_id LIMIT 1)"""
            args = (str(job_id), now)
        with self._connect(write=True) as connection:
            row = connection.execute(
                f"""
                UPDATE graph_sync_job_items SET status='PROJECTING', attempts=attempts+1, updated_at=?,
                    retry_count=CASE WHEN status='FAILED' THEN 0 ELSE retry_count END,
                    retry_phase=CASE WHEN status='FAILED' AND desired_fingerprint IS NOT NULL THEN 'APPLY'
                        WHEN status='FAILED' THEN NULL
                        WHEN status='COMMIT_UNKNOWN' AND retry_phase IS NULL THEN 'RECONCILE' ELSE retry_phase END,
                    error_code=NULL,next_retry_at=NULL
                WHERE job_id=? AND ({predicate})
                    AND EXISTS (SELECT 1 FROM graph_sync_jobs where job_id=? AND status='RUNNING')
                    AND NOT EXISTS (SELECT 1 FROM graph_sync_job_items WHERE job_id=?
                        AND status IN ('PROJECTING','COMMIT_UNKNOWN') AND (? IS NULL OR event_id<>?))
                RETURNING *
            """,
                (
                    now,
                    str(job_id),
                    *args,
                    str(job_id),
                    str(job_id),
                    str(unknown_event) if unknown_event else None,
                    str(unknown_event) if unknown_event else None,
                ),
            ).fetchone()
            return _item(row) if row else None

    def record_intent(self, item: SyncItem, fingerprint: str) -> None:
        with self._connect(write=True) as connection:
            _require_one(
                connection.execute(
                    """
                UPDATE graph_sync_job_items SET desired_fingerprint=?, updated_at=?
                WHERE job_id=? AND event_id=? AND status='PROJECTING' AND attempts=?
                    AND desired_fingerprint IS NULL
                    AND EXISTS (SELECT 1 FROM graph_sync_jobs WHERE job_id=graph_sync_job_items.job_id AND status='RUNNING')
            """,
                    (
                        fingerprint,
                        self._now(),
                        str(item.job_id),
                        str(item.event_id),
                        item.attempts,
                    ),
                )
            )

    def acknowledge(self, item: SyncItem, fingerprint: str, outcome: str) -> None:
        if outcome not in ("CREATED", "UNCHANGED", "REPLACED"):
            raise SyncStateError("Only confirmed projection may be acknowledged")
        now = self._now()
        with self._connect(write=True) as connection:
            row, job, confirmed = self._ack_state(connection, item)
            if self._is_acknowledged(row, job, confirmed, fingerprint):
                return
            if job.status is not JobStatus.RUNNING or not self._expected_matches(
                item, confirmed
            ):
                raise SyncStateError(
                    "Projection acknowledgement conflicts with current SQLite state"
                )
            _require_one(
                connection.execute(
                    """
                UPDATE graph_sync_job_items SET status='PROJECTED', outcome=?, updated_at=?,
                    error_code=NULL,retry_phase=NULL,next_retry_at=NULL
                WHERE job_id=? AND event_id=? AND status IN ('PROJECTING','COMMIT_UNKNOWN') AND attempts=?
                    AND desired_fingerprint=?
            """,
                    (
                        outcome,
                        now,
                        str(item.job_id),
                        str(item.event_id),
                        item.attempts,
                        fingerprint,
                    ),
                )
            )
            if job.job_type is JobType.INCREMENTAL:
                cursor = connection.execute(
                    """
                INSERT INTO graph_projection_state
                    (target_id,event_id,job_id,fingerprint,policy_sha256,policy_as_of,compatibility,projected_at)
                SELECT target_id, ?, job_id, ?, policy_sha256, policy_as_of, compatibility, ?
                FROM graph_sync_jobs WHERE job_id=? AND status='RUNNING'
            """,
                    (str(item.event_id), fingerprint, now, str(item.job_id)),
                )
            else:
                cursor = connection.execute(
                    """
                    UPDATE graph_projection_state SET job_id=?,fingerprint=?,policy_sha256=?,policy_as_of=?,compatibility=?,projected_at=?
                    WHERE target_id=? AND event_id=? AND fingerprint=?
                """,
                    (
                        str(job.job_id),
                        fingerprint,
                        job.policy_sha256,
                        job.policy_as_of,
                        job.compatibility,
                        now,
                        job.target.target_id,
                        str(item.event_id),
                        item.expected_fingerprint,
                    ),
                )
            _require_one(cursor)

    @staticmethod
    def _ack_state(connection, item):
        row = connection.execute(
            "SELECT * FROM graph_sync_job_items WHERE job_id=? AND event_id=?",
            (str(item.job_id), str(item.event_id)),
        ).fetchone()
        job = _job(
            connection.execute(
                "SELECT * FROM graph_sync_jobs WHERE job_id=?", (str(item.job_id),)
            ).fetchone()
        )
        confirmed = connection.execute(
            "SELECT * FROM graph_projection_state WHERE target_id=? AND event_id=?",
            (job.target.target_id, str(item.event_id)),
        ).fetchone()
        if (
            row is None
            or row["expected_fingerprint"] != item.expected_fingerprint
            or row["desired_fingerprint"] != item.desired_fingerprint
        ):
            raise SyncStateError("Durable intent differs from the current SQLite item")
        return row, job, confirmed

    @staticmethod
    def _is_acknowledged(row, job, confirmed, fingerprint):
        if row["status"] != ItemStatus.PROJECTED:
            return False
        if (
            confirmed is None
            or (
                confirmed["job_id"],
                confirmed["fingerprint"],
                confirmed["policy_sha256"],
                confirmed["policy_as_of"],
                confirmed["compatibility"],
            )
            != (
                str(job.job_id),
                fingerprint,
                job.policy_sha256,
                job.policy_as_of,
                job.compatibility,
            )
            or row["desired_fingerprint"] != fingerprint
        ):
            raise SyncStateError(
                "Projected item does not agree with confirmed synchronization state"
            )
        return True

    @staticmethod
    def _expected_matches(item, confirmed):
        return (
            confirmed["fingerprint"] if confirmed is not None else None
        ) == item.expected_fingerprint

    def intent_state(self, item: SyncItem) -> bool:
        """Read both SQLite rows before any replay of an acknowledged or pending intent."""
        with self._connect() as connection:
            row, job, confirmed = self._ack_state(connection, item)
            if self._is_acknowledged(row, job, confirmed, item.desired_fingerprint):
                return True
            if not self._expected_matches(item, confirmed):
                raise SyncStateError(
                    "Current SQLite projection differs from the expected fingerprint"
                )
            return False

    def skip(self, item: SyncItem, reason: str) -> None:
        with self._connect(write=True) as connection:
            _require_one(
                connection.execute(
                    """
                UPDATE graph_sync_job_items SET status='SKIPPED', outcome='SKIPPED', skip_reason=?, updated_at=?
                WHERE job_id=? AND event_id=? AND status='PROJECTING' AND attempts=? AND desired_fingerprint IS NULL
            """,
                    (
                        reason,
                        self._now(),
                        str(item.job_id),
                        str(item.event_id),
                        item.attempts,
                    ),
                )
            )

    def fail(self, item: SyncItem, status: ItemStatus, error: str) -> None:
        if status not in (ItemStatus.FAILED, ItemStatus.RETRY_WAIT):
            raise SyncStateError("Invalid known-failure status")
        with self._connect(write=True) as connection:
            _require_one(
                connection.execute(
                    """
                UPDATE graph_sync_job_items SET status=?, error_code=?, updated_at=?,next_retry_at=NULL,retry_phase=NULL
                WHERE job_id=? AND event_id=? AND status='PROJECTING' AND attempts=?
            """,
                    (
                        status,
                        error,
                        self._now(),
                        str(item.job_id),
                        str(item.event_id),
                        item.attempts,
                    ),
                )
            )

    def defer(
        self, item: SyncItem, phase: RetryPhase, reason: str, *, uncertain=False
    ) -> None:
        now = self.clock()
        exhausted = item.retry_count >= 5
        deadline = (
            None
            if exhausted
            else policy_time(
                now + timedelta(seconds=min(2 ** (item.retry_count + 1), 60))
            )
        )
        status = (
            ItemStatus.COMMIT_UNKNOWN
            if uncertain
            else (ItemStatus.FAILED if exhausted else ItemStatus.RETRY_WAIT)
        )
        error = "COMMIT_RETRY_EXHAUSTED" if exhausted and uncertain else reason
        with self._connect(write=True) as connection:
            _require_one(
                connection.execute(
                    """
                UPDATE graph_sync_job_items SET status=?,error_code=?,updated_at=?,retry_count=?,retry_phase=?,next_retry_at=?
                WHERE job_id=? AND event_id=? AND status='PROJECTING' AND attempts=?
            """,
                    (
                        status,
                        error,
                        policy_time(now),
                        min(item.retry_count + 1, 5),
                        phase,
                        deadline,
                        str(item.job_id),
                        str(item.event_id),
                        item.attempts,
                    ),
                )
            )
            if uncertain:
                self._block(connection, item.job_id, error)

    def audit_rows(self, target_id):
        with self._connect() as connection:
            confirmed = connection.execute(
                """
                SELECT event_id,fingerprint,policy_sha256 FROM graph_projection_state WHERE target_id=?
            """,
                (target_id,),
            ).fetchall()
            intents = connection.execute(
                """
                SELECT i.event_id,i.expected_fingerprint,i.desired_fingerprint,j.policy_sha256
                FROM graph_sync_job_items AS i JOIN graph_sync_jobs AS j ON j.job_id=i.job_id
                WHERE j.target_id=? AND i.desired_fingerprint IS NOT NULL
                    AND i.status IN ('PROJECTING','COMMIT_UNKNOWN','RETRY_WAIT')
            """,
                (target_id,),
            ).fetchall()
            return tuple(map(tuple, confirmed)), tuple(map(tuple, intents))

    def _block(self, connection, job_id, reason):
        _require_one(
            connection.execute(
                """
            UPDATE graph_sync_jobs SET status='BLOCKED', finished_at=?, block_reason=?
            WHERE job_id=? AND status IN ('QUEUED','RUNNING','INTERRUPTED','BLOCKED','COMPLETED_WITH_ERRORS')
        """,
                (self._now(), reason, str(job_id)),
            )
        )

    def block(self, job_id, reason):
        with self._connect(write=True) as connection:
            self._block(connection, job_id, reason)

    def finish(self, job_id, *, stopped: bool) -> JobSummary:
        with self._connect(write=True) as connection:
            counts = self._summary(connection, job_id).counts
            if any(
                counts.get(status)
                for status in (ItemStatus.PROJECTING, ItemStatus.COMMIT_UNKNOWN)
            ):
                raise SyncBlocked("Job has unresolved projection intent")
            if counts.get(ItemStatus.PENDING) or counts.get(ItemStatus.RETRY_WAIT):
                if not stopped and counts.get(ItemStatus.PENDING):
                    raise SyncStateError(
                        "Cannot complete a job with pending membership"
                    )
                status = JobStatus.INTERRUPTED
            elif counts.get(ItemStatus.FAILED):
                status = JobStatus.COMPLETED_WITH_ERRORS
            else:
                status = JobStatus.COMPLETED
            _require_one(
                connection.execute(
                    """
                UPDATE graph_sync_jobs SET status=?, finished_at=? WHERE job_id=? AND status='RUNNING'
            """,
                    (status, self._now(), str(job_id)),
                )
            )
            return self._summary(connection, job_id)
