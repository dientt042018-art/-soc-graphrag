import hashlib
import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError

from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import (
    IngestionError,
    InternalEnvelope,
    build_partition_key,
    deserialize_envelope,
)

from .errors import (
    IntegrityCode,
    RawIntegrityError,
    RawStorageUnavailable,
    TransportIntegrityError,
)
from .models import (
    MAX_OFFSET,
    MAX_PAGE_SIZE,
    DeliveryReceipt,
    KafkaCoordinates,
    KafkaStreamIdentity,
    PersistenceResult,
    PersistenceStatus,
    ProcessingState,
    QuarantinedRecord,
    QuarantineReason,
    RawRecord,
    ReceiptMetadata,
    ReceiptOutcome,
    SourceSnapshot,
)
from .transport import decode_headers, encode_headers, record_fingerprint

_IMMUTABLE_FIELDS = ("contract_version", "content_type", "log_type_hint", "time_context", "payload_encoding",
                     "payload_size_bytes", "payload_sha256")
_IDENTITY_FIELDS = ("environment_id", "client_id", "source_id", "binding_id", "external_source_id")


@contextmanager
def _storage_errors() -> Iterator[None]:
    try:
        yield
    except sqlite3.IntegrityError:
        raise RawIntegrityError(IntegrityCode.CONSTRAINT) from None
    except (sqlite3.Error, OSError):
        raise RawStorageUnavailable() from None


@contextmanager
def _stored_data() -> Iterator[None]:
    try:
        yield
    except (IngestionError, ValidationError, ValueError, TypeError, RecursionError):
        raise RawIntegrityError(IntegrityCode.STORED_DATA) from None


def _now() -> datetime:
    return datetime.now(UTC)


def _timestamp(value: datetime) -> str:
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise RawIntegrityError(IntegrityCode.TRANSACTION)
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _page(limit: int, offset: int = 0) -> None:
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValueError(f"Page limit must be between 1 and {MAX_PAGE_SIZE}")
    if type(offset) is not int or not 0 <= offset <= MAX_OFFSET:
        raise ValueError("Page offset must fit in a nonnegative SQLite integer")


def _raw_record(row: sqlite3.Row) -> RawRecord:
    with _stored_data():
        values = dict(row)
        source = {name: values.pop(name) for name in SourceSnapshot.model_fields}
        source["source_config"] = json.loads(source["source_config"])
        if values.get("time_context") is not None:
            values["time_context"] = json.loads(values["time_context"])
        return RawRecord(**values, source=SourceSnapshot(**source))


def _delivery_receipt(row: sqlite3.Row) -> DeliveryReceipt:
    with _stored_data():
        values = dict(row)
        stream = KafkaStreamIdentity(
            cluster_id=values.pop("cluster_id"), topic_incarnation=values.pop("topic_incarnation"),
        )
        coordinates = KafkaCoordinates(
            stream=stream, topic=values.pop("topic"),
            partition=values.pop("partition_id"), offset=values.pop("record_offset"),
        )
        metadata = values.pop("receipt_metadata")
        return DeliveryReceipt(**values, coordinates=coordinates,
                               metadata=None if metadata is None else ReceiptMetadata.model_validate_json(metadata))


def _coordinates(stream: KafkaStreamIdentity, record: KafkaRecord) -> KafkaCoordinates:
    try:
        stream = KafkaStreamIdentity.model_validate(stream.model_dump())
        return KafkaCoordinates(stream=stream, topic=record.topic, partition=record.partition, offset=record.offset)
    except (ValidationError, AttributeError, TypeError):
        raise RawIntegrityError(IntegrityCode.INVALID_TRANSPORT) from None


def _fingerprint(record: KafkaRecord) -> str:
    try:
        return record_fingerprint(record)
    except (AttributeError, TypeError, ValueError):
        raise RawIntegrityError(IntegrityCode.INVALID_TRANSPORT) from None


class RawReader:
    """Read APIs bound to one caller-owned connection and snapshot."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def _rows(self, sql: str, params: tuple[Any, ...]) -> list[sqlite3.Row]:
        with _storage_errors(), closing(self._connection.cursor()) as cursor:
            cursor.row_factory = sqlite3.Row
            return cursor.execute(sql, params).fetchall()

    def _one(self, sql: str, params: tuple[Any, ...]) -> sqlite3.Row | None:
        rows = self._rows(sql, params)
        return rows[0] if rows else None

    def get_raw_record(self, raw_record_id: UUID) -> RawRecord | None:
        row = self._one("SELECT * FROM raw_records WHERE raw_record_id = ?", (str(raw_record_id),))
        return _raw_record(row) if row is not None else None

    def get_by_message(self, client_id: UUID, message_id: str) -> RawRecord | None:
        row = self._one("SELECT * FROM raw_records WHERE client_id = ? AND message_id = ?", (str(client_id), message_id))
        return _raw_record(row) if row is not None else None

    def get_receipt(self, coordinates: KafkaCoordinates) -> DeliveryReceipt | None:
        row = self._one(
            """SELECT * FROM raw_delivery_receipts
               WHERE cluster_id = ? AND topic_incarnation = ? AND topic = ? AND partition_id = ? AND record_offset = ?""",
            (coordinates.stream.cluster_id, coordinates.stream.topic_incarnation, coordinates.topic,
             coordinates.partition, coordinates.offset),
        )
        return _delivery_receipt(row) if row is not None else None

    def latest_receipt_offset(self, stream: KafkaStreamIdentity, topic: str, partition: int) -> int | None:
        row = self._one(
            """SELECT max(record_offset) FROM raw_delivery_receipts
               WHERE cluster_id = ? AND topic_incarnation = ? AND topic = ? AND partition_id = ?""",
            (stream.cluster_id, stream.topic_incarnation, topic, partition),
        )
        return row[0] if row is not None else None

    def list_receipts(self, raw_record_id: UUID, *, limit: int = MAX_PAGE_SIZE, offset: int = 0) -> list[DeliveryReceipt]:
        _page(limit, offset)
        return [_delivery_receipt(row) for row in self._rows(
            """SELECT * FROM raw_delivery_receipts WHERE raw_record_id = ?
               ORDER BY processed_at, receipt_id LIMIT ? OFFSET ?""",
            (str(raw_record_id), limit, offset),
        )]

    def get_quarantine(self, receipt_id: UUID) -> QuarantinedRecord | None:
        row = self._one("""
            SELECT quarantine_id, receipt_id, reason_code AS reason, existing_raw_record_id,
                   value_bytes, key_bytes, headers_json, quarantined_at
              FROM raw_quarantine WHERE receipt_id = ?
        """, (str(receipt_id),))
        if row is None:
            return None
        with _stored_data():
            values = dict(row)
            headers = decode_headers(values.pop("headers_json"))
            return QuarantinedRecord(**values, headers=headers)

    def get_processing_state(self, raw_record_id: UUID) -> ProcessingState | None:
        row = self._one("SELECT * FROM raw_processing_state WHERE raw_record_id = ?", (str(raw_record_id),))
        with _stored_data():
            if row is None:
                return None
            values = dict(row)
            values["diagnostics"] = json.loads(values.pop("diagnostics_json", "[]"))
            return ProcessingState.model_validate(values)

    def list_pending(self, *, limit: int = MAX_PAGE_SIZE) -> list[RawRecord]:
        _page(limit)
        return [_raw_record(row) for row in self._rows(
            """SELECT raw.* FROM raw_processing_state AS state
               JOIN raw_records AS raw USING (raw_record_id)
               WHERE state.status = 'PENDING' ORDER BY state.created_at, state.raw_record_id LIMIT ?""",
            (limit,),
        )]


class RawTransaction(RawReader):
    """Write inside the caller's BEGIN IMMEDIATE. Results remain provisional until outer commit."""

    def __init__(self, connection: sqlite3.Connection, *, clock: Callable[[], datetime] = _now) -> None:
        super().__init__(connection)
        self._clock = clock
        with _storage_errors():
            if (connection.autocommit is not True or not connection.in_transaction
                    or connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1
                    or connection.execute("PRAGMA journal_mode").fetchone()[0] != "wal"
                    or connection.execute("PRAGMA synchronous").fetchone()[0] != 2
                    or connection.execute("PRAGMA busy_timeout").fetchone()[0] <= 0):
                raise RawIntegrityError(IntegrityCode.TRANSACTION)

    @contextmanager
    def _record_write(self) -> Iterator[None]:
        with _storage_errors():
            if not self._connection.in_transaction:
                raise RawIntegrityError(IntegrityCode.TRANSACTION)
            self._connection.execute("SAVEPOINT raw_single_record")
            try:
                yield
            except BaseException:
                if self._connection.in_transaction:
                    self._connection.execute("ROLLBACK TO raw_single_record")
                    self._connection.execute("RELEASE raw_single_record")
                raise
            self._connection.execute("RELEASE raw_single_record")

    def _insert(self, table: str, fields: dict[str, Any]) -> None:
        # Identifiers come only from internal column lists. All values are bound parameters.
        columns = ", ".join(fields)
        placeholders = ", ".join("?" for _ in fields)
        self._connection.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(fields.values()))

    def _existing(self, coordinates: KafkaCoordinates, fingerprint: str) -> PersistenceResult | None:
        receipt = self.get_receipt(coordinates)
        if receipt is None:
            return None
        if receipt.fingerprint != fingerprint:
            raise TransportIntegrityError()
        quarantine = self.get_quarantine(receipt.receipt_id) if receipt.outcome is ReceiptOutcome.QUARANTINED else None
        if receipt.outcome is ReceiptOutcome.QUARANTINED and quarantine is None:
            raise RawIntegrityError(IntegrityCode.STORED_DATA)
        return PersistenceResult(PersistenceStatus.ALREADY_PERSISTED, receipt,
                                 None if quarantine is None else quarantine.quarantine_id)

    def _validate_envelope(self, envelope: InternalEnvelope, record: KafkaRecord) -> tuple[ReceiptMetadata, bytes]:
        if not isinstance(envelope, InternalEnvelope) or record.value is None:
            raise RawIntegrityError(IntegrityCode.INVALID_ENVELOPE)
        try:
            envelope = InternalEnvelope.model_validate(envelope)
            wire = deserialize_envelope(record.value)
            if wire != envelope:
                raise RawIntegrityError(IntegrityCode.INVALID_ENVELOPE)
            metadata = ReceiptMetadata.model_validate(wire.model_dump(exclude={"payload"}))
        except (IngestionError, ValidationError, ValueError, TypeError, RecursionError):
            raise RawIntegrityError(IntegrityCode.INVALID_ENVELOPE) from None
        if record.key != build_partition_key(metadata.environment_id, metadata.source_id):
            raise RawIntegrityError(IntegrityCode.PARTITION_KEY)
        attribution = self._one("""
            SELECT 1 FROM source_bindings AS binding
              JOIN client_credentials AS credential ON credential.client_id = binding.client_id
             WHERE binding.binding_id = ? AND binding.environment_id = ? AND binding.client_id = ?
               AND binding.source_id = ? AND binding.external_source_id = ? AND credential.credential_id = ?
        """, tuple(str(value) for value in (
            metadata.binding_id, metadata.environment_id, metadata.client_id, metadata.source_id,
            metadata.external_source_id, metadata.credential_id,
        )))
        if attribution is None:
            raise RawIntegrityError(IntegrityCode.SOURCE_CONTEXT)
        return metadata, wire.validated_payload.raw

    def _make_receipt(
        self, coordinates: KafkaCoordinates, fingerprint: str, value: bytes | None, processed_at: datetime,
        outcome: ReceiptOutcome, raw_record_id: UUID | None, metadata: ReceiptMetadata | None,
    ) -> DeliveryReceipt:
        _timestamp(processed_at)
        return DeliveryReceipt(
            receipt_id=uuid4(), coordinates=coordinates, raw_record_id=raw_record_id, outcome=outcome,
            fingerprint=fingerprint, value_sha256=None if value is None else hashlib.sha256(value).hexdigest(),
            metadata=metadata, processed_at=processed_at,
        )

    def _save_receipt(self, receipt: DeliveryReceipt) -> None:
        coords = receipt.coordinates
        self._insert("raw_delivery_receipts", {
            "receipt_id": str(receipt.receipt_id), "cluster_id": coords.stream.cluster_id,
            "topic_incarnation": coords.stream.topic_incarnation, "topic": coords.topic,
            "partition_id": coords.partition, "record_offset": coords.offset,
            "raw_record_id": None if receipt.raw_record_id is None else str(receipt.raw_record_id),
            "outcome": receipt.outcome.value, "fingerprint": receipt.fingerprint, "value_sha256": receipt.value_sha256,
            "receipt_metadata": None if receipt.metadata is None else receipt.metadata.model_dump_json(),
            "processed_at": _timestamp(receipt.processed_at),
        })

    def _archive(self, metadata: ReceiptMetadata, raw: bytes, archived_at: datetime) -> UUID:
        raw_id = uuid4()
        fields = metadata.model_dump(mode="json", exclude={"envelope_version", "source_config", "received_at",
                                                            "authorized_at"})
        time_context = fields.pop("time_context")
        if time_context is not None:
            fields["time_context"] = _json(time_context)
        self._insert("raw_records", {
            "raw_record_id": str(raw_id), **fields, "raw_payload": raw, "source_config": _json(metadata.source_config),
            "received_at": _timestamp(metadata.received_at), "authorized_at": _timestamp(metadata.authorized_at),
            "archived_at": _timestamp(archived_at),
        })
        return raw_id

    def _save_quarantine(
        self, receipt: DeliveryReceipt, record: KafkaRecord, reason: QuarantineReason,
    ) -> PersistenceResult:
        quarantine_id = uuid4()
        self._save_receipt(receipt)
        self._insert("raw_quarantine", {
            "quarantine_id": str(quarantine_id), "receipt_id": str(receipt.receipt_id), "reason_code": reason.value,
            "existing_raw_record_id": None if receipt.raw_record_id is None else str(receipt.raw_record_id),
            "value_bytes": record.value, "key_bytes": record.key, "headers_json": encode_headers(record.headers),
            "quarantined_at": _timestamp(receipt.processed_at),
        })
        return PersistenceResult(PersistenceStatus.QUARANTINED, receipt, quarantine_id)

    def persist_validated(
        self, stream: KafkaStreamIdentity, record: KafkaRecord, envelope: InternalEnvelope,
    ) -> PersistenceResult:
        coordinates = _coordinates(stream, record)
        fingerprint = _fingerprint(record)
        with self._record_write():
            prior = self._existing(coordinates, fingerprint)
            if prior is not None:
                return prior

            metadata, raw = self._validate_envelope(envelope, record)
            now = self._clock()
            first = self.get_by_message(metadata.client_id, metadata.message_id)
            if first is None:
                raw_id = self._archive(metadata, raw, now)
                receipt = self._make_receipt(coordinates, fingerprint, record.value, now,
                                             ReceiptOutcome.ARCHIVED, raw_id, metadata)
                self._save_receipt(receipt)
                timestamp = _timestamp(now)
                self._insert("raw_processing_state", {
                    "raw_record_id": str(raw_id), "status": "PENDING", "created_at": timestamp, "updated_at": timestamp,
                })
                return PersistenceResult(PersistenceStatus.ARCHIVED, receipt)

            same_fields = all(getattr(metadata, name) == getattr(first, name) for name in _IMMUTABLE_FIELDS)
            same_source = all(getattr(metadata, name) == getattr(first.source, name) for name in _IDENTITY_FIELDS)
            if same_fields and same_source and raw == first.raw_payload:
                receipt = self._make_receipt(coordinates, fingerprint, record.value, now,
                                             ReceiptOutcome.DUPLICATE, first.raw_record_id, metadata)
                self._save_receipt(receipt)
                return PersistenceResult(PersistenceStatus.DUPLICATE, receipt)
            receipt = self._make_receipt(coordinates, fingerprint, record.value, now,
                                         ReceiptOutcome.QUARANTINED, first.raw_record_id, metadata)
            return self._save_quarantine(receipt, record, QuarantineReason.MESSAGE_ID_CONFLICT)

    def persist_quarantine(
        self, stream: KafkaStreamIdentity, record: KafkaRecord, reason: QuarantineReason,
    ) -> PersistenceResult:
        if not isinstance(reason, QuarantineReason) or reason is QuarantineReason.MESSAGE_ID_CONFLICT:
            raise RawIntegrityError(IntegrityCode.INVALID_ENVELOPE)
        coordinates = _coordinates(stream, record)
        fingerprint = _fingerprint(record)
        with self._record_write():
            prior = self._existing(coordinates, fingerprint)
            if prior is not None:
                return prior
            receipt = self._make_receipt(coordinates, fingerprint, record.value, self._clock(),
                                         ReceiptOutcome.QUARANTINED, None, None)
            return self._save_quarantine(receipt, record, reason)


class RawRepository:
    """Provide committed writes or expose a provisional, caller-owned transaction."""

    def __init__(self, database: SQLiteDatabase, *, clock: Callable[[], datetime] = _now) -> None:
        self._database = database
        self._clock = clock

    @contextmanager
    def read(self) -> Iterator[RawReader]:
        with _storage_errors(), self._database.read_only() as connection:
            yield RawReader(connection)

    @contextmanager
    def transaction(self) -> Iterator[RawTransaction]:
        with _storage_errors(), self._database.connect(immediate=True) as connection:
            yield RawTransaction(connection, clock=self._clock)

    def persist_validated(
        self, stream: KafkaStreamIdentity, record: KafkaRecord, envelope: InternalEnvelope,
    ) -> PersistenceResult:
        with self.transaction() as transaction:
            result = transaction.persist_validated(stream, record, envelope)
        return replace(result, durable=True)

    def persist_quarantine(
        self, stream: KafkaStreamIdentity, record: KafkaRecord, reason: QuarantineReason,
    ) -> PersistenceResult:
        with self.transaction() as transaction:
            result = transaction.persist_quarantine(stream, record, reason)
        return replace(result, durable=True)
