"""Short SQLite transactions for the normalization queue."""

import json
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase

from .models import ProcessingIdentity


def _timestamp(value: datetime) -> str:
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class Claim:
    raw_id: UUID
    identity: ProcessingIdentity
    snapshot_sha256: str
    attempt_count: int
    quality_decision: str


class NormalizationStateRepository:
    def __init__(self, database: SQLiteDatabase) -> None:
        self.database = database

    def available(self, now: datetime, limit: int) -> list[UUID]:
        with self.database.read_only() as connection:
            return [
                UUID(row[0])
                for row in connection.execute(
                    """SELECT raw_record_id FROM raw_processing_state
                   WHERE status = 'PENDING' OR (status = 'RETRY_WAIT' AND next_retry_at <= ?)
                   ORDER BY created_at, raw_record_id LIMIT ?""",
                    (_timestamp(now), limit),
                )
            ]

    def claim(self, raw_id: UUID, now: datetime, snapshot_sha256: str) -> Claim | None:
        stamp = _timestamp(now)
        with self.database.connect(immediate=True) as connection:
            row = connection.execute(
                """UPDATE raw_processing_state SET status = 'PROCESSING',
                       processing_run_id = coalesce(processing_run_id, ?),
                       processing_unit_id = coalesce(processing_unit_id, raw_record_id),
                       snapshot_sha256 = coalesce(snapshot_sha256, ?),
                       attempt_count = attempt_count + 1, next_retry_at = NULL,
                       stage = 'CLAIM', updated_at = max(updated_at, ?)
                   WHERE raw_record_id = ? AND (
                       status = 'PENDING' OR (status = 'RETRY_WAIT' AND next_retry_at <= ?)
                   )
                   RETURNING processing_run_id, processing_unit_id, snapshot_sha256,
                             attempt_count, quality_decision""",
                (str(uuid4()), snapshot_sha256, stamp, str(raw_id), stamp),
            ).fetchone()
        if row is None:
            return None
        return Claim(raw_id, ProcessingIdentity(row[0], row[1]), row[2], row[3], row[4])

    def finish(
        self,
        claim: Claim,
        now: datetime,
        *,
        status: str,
        stage: str,
        diagnostics: tuple[str, ...],
        quality_decision: str,
        event_id: UUID | None,
        next_retry_at: datetime | None,
    ) -> None:
        with self.database.connect(immediate=True) as connection:
            changed = connection.execute(
                """UPDATE raw_processing_state
                   SET status = ?, stage = ?, diagnostics_json = ?, quality_decision = ?,
                       normalized_event_id = ?, next_retry_at = ?, updated_at = max(updated_at, ?)
                   WHERE raw_record_id = ? AND status = 'PROCESSING' AND attempt_count = ?""",
                (
                    status,
                    stage,
                    json.dumps(diagnostics),
                    quality_decision,
                    str(event_id) if event_id else None,
                    _timestamp(next_retry_at) if next_retry_at is not None else None,
                    _timestamp(now),
                    str(claim.raw_id),
                    claim.attempt_count,
                ),
            ).rowcount
            if changed != 1:
                raise RuntimeError("Normalization claim lost before state update")

    def recover(self, now: datetime, maximum_attempts: int) -> None:
        """Recover interrupted work. The caller holds the exclusive worker lock."""
        stamp = _timestamp(now)
        # Read-only first so a database without migration 0004 fails before any writes.
        with self.database.read_only() as connection:
            connection.execute("SELECT attempt_count FROM raw_processing_state LIMIT 1")
        with self.database.connect(immediate=True) as connection:
            interrupted = connection.execute(
                """SELECT state.raw_record_id, state.attempt_count, event.event_id,
                          EXISTS (
                              SELECT 1 FROM normalized_event_raw_refs AS ref
                              WHERE ref.event_id = event.event_id AND ref.ordinal = 0
                                AND ref.raw_record_id = state.raw_record_id
                                AND NOT EXISTS (
                                    SELECT 1 FROM normalized_event_raw_refs
                                    WHERE event_id = event.event_id AND ordinal <> 0
                                )
                          )
                   FROM raw_processing_state AS state
                   JOIN raw_records AS raw USING (raw_record_id)
                   LEFT JOIN normalized_events AS event
                     ON event.environment_id = raw.environment_id AND event.source_id = raw.source_id
                    AND event.processing_run_id = state.processing_run_id
                    AND event.processing_unit_id = state.processing_unit_id
                   WHERE state.status = 'PROCESSING'"""
            ).fetchall()
            for raw_id, attempts, event_id, raw_link_matches in interrupted:
                if event_id is not None and raw_link_matches:
                    connection.execute(
                        """UPDATE raw_processing_state
                           SET status = 'COMPLETED', stage = 'RECOVER', quality_decision = 'READY',
                               normalized_event_id = ?, updated_at = max(updated_at, ?),
                               diagnostics_json = json_insert(diagnostics_json, '$[#]', 'RECOVERED_COMMIT')
                           WHERE raw_record_id = ?""",
                        (event_id, stamp, raw_id),
                    )
                    continue
                retry = event_id is None and attempts < maximum_attempts
                if event_id is not None:
                    code = "NORMALIZED_IDENTITY_CONFLICT"
                else:
                    code = (
                        "RECOVERED_INTERRUPTION" if retry else "RETRY_LIMIT_EXHAUSTED"
                    )
                connection.execute(
                    """UPDATE raw_processing_state SET status = ?, stage = 'RECOVER',
                           next_retry_at = ?, updated_at = max(updated_at, ?),
                           diagnostics_json = json_insert(diagnostics_json, '$[#]', ?)
                       WHERE raw_record_id = ?""",
                    (
                        "RETRY_WAIT" if retry else "FAILED",
                        stamp if retry else None,
                        stamp,
                        code,
                        raw_id,
                    ),
                )
