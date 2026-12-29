"""Scoped point reads of archived evidence, without modifying the KG writer.

This is storage access, not identity resolution, authorization or graph ACK
verification. An environment/source must be supplied by a trusted caller.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from uuid import UUID

from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import (
    parse_report,
    read_json_object,
)
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import TimeContext
from soc_graphrag.modules.normalization.source_adapter.json_pointer import parse_pointer
from soc_graphrag.modules.normalized_storage.models import NormalizedEvent
from soc_graphrag.modules.normalized_storage.repository import _decode_event
from soc_graphrag.modules.raw_ingestion.errors import (
    RawIntegrityError,
    RawStorageUnavailable,
)
from soc_graphrag.modules.raw_ingestion.repository import RawReader

# Per-request limits, not archive size limits. No silent truncation.
MAX_RAW_REFERENCES = 32
MAX_NORMALIZED_BYTES = 8 * 1024 * 1024
MAX_REFERENCE_BYTES = 64 * 1024


class EvidenceAccessError(RuntimeError):
    """Base error; messages contain no raw payload or source configuration."""


class EvidenceIntegrityError(EvidenceAccessError):
    pass


class EvidenceStorageUnavailable(EvidenceAccessError):
    pass


class EvidenceReadLimit(EvidenceAccessError):
    pass


@dataclass(frozen=True, slots=True)
class RawEvidence:
    raw_record_id: UUID
    environment_id: UUID
    source_id: UUID
    binding_id: UUID
    client_id: UUID
    external_source_id: str
    message_id: str
    content_type: str
    producer_hint: str | None
    log_type_hint: str | None
    received_at: datetime
    archived_at: datetime
    time_context: TimeContext | None
    payload_sha256: str
    payload_size_bytes: int
    raw_payload: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class RawEvidenceReference:
    raw_record_id: UUID
    ordinal: int
    payload_sha256: str
    adaptation_pointer: str


@dataclass(frozen=True, slots=True)
class NormalizedEvidence:
    event: NormalizedEvent
    raw_references: tuple[RawEvidenceReference, ...]


def _uuid(value: UUID, version: int) -> None:
    if not isinstance(value, UUID) or value.version != version:
        raise ValueError(f"Expected UUIDv{version}")


def _digest(value: str | None) -> None:
    if value is not None and (
        not isinstance(value, str) or len(value) != 64
        or any(c not in '0123456789abcdef' for c in value)
    ):
        raise ValueError("Expected lowercase SHA-256 digest")


class EvidenceDataAccess:
    """Two bounded, read-only point reads on the existing SQLite archive.

    None means no row inside the supplied scope (including out-of-scope IDs).
    Corruption, unavailable storage and budget exhaustion raise distinct errors.
    Each call uses its own snapshot; later calls may observe a newer archive.
    """

    def __init__(
        self, database: SQLiteDatabase, environment_id: UUID, *, source_id: UUID | None = None,
    ) -> None:
        _uuid(environment_id, 4)
        if source_id is not None:
            _uuid(source_id, 4)
        self._database = database
        self._environment_id = environment_id
        self._source_id = source_id

    @contextmanager
    def _snapshot(self) -> Iterator[sqlite3.Connection]:
        try:
            with self._database.read_only() as conn:
                conn.execute("PRAGMA query_only = ON")
                conn.row_factory = sqlite3.Row
                yield conn
        except (sqlite3.Error, OSError, RawStorageUnavailable):
            raise EvidenceStorageUnavailable("ARCHIVE_UNAVAILABLE") from None
        except (RawIntegrityError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise EvidenceIntegrityError("INVALID_STORED_EVIDENCE") from None

    def _params(self, record_id: UUID) -> tuple[str, ...]:
        params = (str(record_id), str(self._environment_id))
        return params if self._source_id is None else (*params, str(self._source_id))

    def _source_filter(self) -> str:
        return " AND source_id = ?" if self._source_id is not None else ""

    @staticmethod
    def _raw(reader: RawReader, raw_id: UUID, environment_id: UUID, source_id: UUID | None,
             expected_sha256: str | None = None) -> RawEvidence:
        raw = reader.get_raw_record(raw_id)
        if raw is None or raw.raw_record_id != raw_id or (
            raw.source.environment_id != environment_id
            or (source_id is not None and raw.source.source_id != source_id)
        ):
            raise EvidenceIntegrityError("RAW_REFERENCE_SCOPE_OR_ID_MISMATCH")
        if (len(raw.raw_payload) != raw.payload_size_bytes
            or sha256(raw.raw_payload).hexdigest() != raw.payload_sha256
            or (expected_sha256 is not None and raw.payload_sha256 != expected_sha256)):
            raise EvidenceIntegrityError("RAW_PAYLOAD_DIGEST_OR_SIZE_MISMATCH")
        source = raw.source
        # Do not return credential IDs, source_config or any live registry data.
        return RawEvidence(
            raw.raw_record_id, source.environment_id, source.source_id,
            source.binding_id, source.client_id, source.external_source_id,
            raw.message_id, raw.content_type, source.producer_hint, raw.log_type_hint,
            source.received_at, raw.archived_at, raw.time_context,
            raw.payload_sha256, raw.payload_size_bytes, raw.raw_payload,
        )

    def read_raw(self, raw_record_id: UUID, *, expected_sha256: str | None = None) -> RawEvidence | None:
        """Read original bytes, preserving encoding; optional pin from an earlier read."""
        _uuid(raw_record_id, 4)
        _digest(expected_sha256)
        with self._snapshot() as conn:
            # Filter before loading the potentially large raw payload.
            row = conn.execute(
                "SELECT raw_record_id FROM raw_records WHERE raw_record_id = ? AND environment_id = ?"
                + self._source_filter(), self._params(raw_record_id),
            ).fetchone()
            if row is None:
                return None
            return self._raw(RawReader(conn), raw_record_id, self._environment_id,
                             self._source_id, expected_sha256)

    def read_normalized(
        self, event_id: UUID, *, expected_sha256: str | None = None,
    ) -> NormalizedEvidence | None:
        """Read the stored normalized event and verify its ordered raw references.

        Includes non-eligible historical records if present; graph_eligible is
        preserved and does not imply a graph ACK. Raw bytes are not embedded in
        the result. Use read_raw with a reference's SHA-256 to inspect a log.
        """
        _uuid(event_id, 5)
        _digest(expected_sha256)
        with self._snapshot() as conn:
            where = " WHERE event_id = ? AND environment_id = ?" + self._source_filter()
            params = self._params(event_id)
            size = conn.execute(
                "SELECT length(CAST(payload_json AS BLOB)) + length(validation_report)"
                " FROM normalized_events" + where, params,
            ).fetchone()
            if size is None:
                return None
            if size[0] > MAX_NORMALIZED_BYTES:
                raise EvidenceReadLimit("NORMALIZED_BYTES_LIMIT")
            event = _decode_event(conn.execute("SELECT * FROM normalized_events" + where, params).fetchone())
            payload = event.payload_json.encode("utf-8")
            if (event.event_id != event_id or event.environment_id != self._environment_id
                or (self._source_id is not None and event.source_id != self._source_id)
                or sha256(payload).hexdigest() != event.payload_sha256
                or sha256(event.validation_report).hexdigest() != event.validation_report_sha256
                or (expected_sha256 is not None and event.payload_sha256 != expected_sha256)):
                raise EvidenceIntegrityError("NORMALIZED_DIGEST_OR_SCOPE_MISMATCH")
            document = read_json_object(payload)
            report = parse_report(event.validation_report)
            if (type(document.get("class_uid")) is not int
                or document["class_uid"] != event.class_uid
                or event.mapping_ref.class_uid != event.class_uid
                or document.get("time") != event.event_time
                or (event.event_time is not None and type(document.get("time")) is not int)
                or report.validation_status != event.validation_status):
                raise EvidenceIntegrityError("NORMALIZED_METADATA_MISMATCH")

            sizes = conn.execute(
                "SELECT length(CAST(raw_ref_json AS BLOB)) FROM normalized_event_raw_refs"
                " WHERE event_id = ? ORDER BY ordinal LIMIT ?", (str(event_id), MAX_RAW_REFERENCES + 1),
            ).fetchall()
            if not sizes:
                raise EvidenceIntegrityError("MISSING_RAW_REFERENCES")
            if len(sizes) > MAX_RAW_REFERENCES or any(row[0] > MAX_REFERENCE_BYTES for row in sizes):
                raise EvidenceReadLimit("RAW_REFERENCE_LIMIT")
            rows = conn.execute(
                "SELECT raw_record_id, ordinal, raw_ref_json FROM normalized_event_raw_refs"
                " WHERE event_id = ? ORDER BY ordinal", (str(event_id),),
            ).fetchall()
            reader = RawReader(conn)
            refs = []
            for ordinal, row in enumerate(rows):
                raw_id = UUID(row["raw_record_id"])
                _uuid(raw_id, 4)
                metadata = read_json_object(row["raw_ref_json"].encode("utf-8"))
                digest = metadata.get("sha256")
                pointer = metadata.get("adaptation_pointer")
                if (row["ordinal"] != ordinal or metadata.get("kind") != "cdm.raw.record.v1"
                    or metadata.get("raw_record_id") != str(raw_id)
                    or metadata.get("environment_id") != str(event.environment_id)
                    or metadata.get("source_id") != str(event.source_id)
                    or not isinstance(digest, str) or not isinstance(pointer, str)):
                    raise EvidenceIntegrityError("INVALID_RAW_REFERENCE")
                _digest(digest)
                parse_pointer(pointer)
                self._raw(reader, raw_id, event.environment_id, event.source_id, digest)
                refs.append(RawEvidenceReference(raw_id, ordinal, digest, pointer))
            return NormalizedEvidence(event, tuple(refs))
