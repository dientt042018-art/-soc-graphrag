"""Read and atomically store normalized events in the SOC database."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from uuid import UUID

from soc_graphrag.cdm_core.contracts import MappingReference
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase

from ..raw_ingestion.errors import RawIntegrityError, RawStorageUnavailable
from ..raw_ingestion.repository import RawReader
from .models import (
    GraphHandoffItem,
    GraphHandoffPage,
    NormalizedEvent,
    NormalizedIdentityConflict,
    NormalizedIntegrityError,
    NormalizedRawReference,
    NormalizedStorageUnavailable,
    PersistenceStatus,
)


@contextmanager
def _storage_errors() -> Iterator[None]:
    try:
        yield
    except RawIntegrityError:
        raise NormalizedIntegrityError(
            "Stored raw record failed integrity checks"
        ) from None
    except (sqlite3.Error, OSError, RawStorageUnavailable):
        raise NormalizedStorageUnavailable(
            "Normalized SQLite operation failed"
        ) from None


def _event(connection: sqlite3.Connection, event_id: UUID) -> NormalizedEvent | None:
    row = connection.execute(
        "SELECT * FROM normalized_events WHERE event_id = ?", (str(event_id),)
    ).fetchone()
    return _decode_event(row) if row is not None else None


def _decode_event(row: sqlite3.Row) -> NormalizedEvent:
    data = dict(row)
    for key in ("event_id", "environment_id", "source_id"):
        data[key] = UUID(data[key])
    data["mapping_ref"] = MappingReference.model_validate_json(
        data.pop("mapping_ref_json")
    )
    data["transform_revisions"] = tuple(
        tuple(revision) for revision in json.loads(data.pop("transform_revisions_json"))
    )
    data["graph_eligible"] = bool(data["graph_eligible"])
    data["stored_at"] = datetime.fromisoformat(data["stored_at"])
    return NormalizedEvent(**data)


def _raw_refs(
    connection: sqlite3.Connection, event_id: UUID
) -> tuple[NormalizedRawReference, ...]:
    return tuple(
        NormalizedRawReference(UUID(raw_id), ordinal, ref)
        for raw_id, ordinal, ref in connection.execute(
            """SELECT raw_record_id, ordinal, raw_ref_json FROM normalized_event_raw_refs
               WHERE event_id = ? ORDER BY ordinal""",
            (str(event_id),),
        )
    )


def _check_raw_refs(
    connection: sqlite3.Connection,
    event: NormalizedEvent,
    refs: tuple[NormalizedRawReference, ...],
) -> None:
    reader = RawReader(connection)
    for ref in refs:
        raw = reader.get_raw_record(ref.raw_record_id)
        if raw is None:
            raise NormalizedIntegrityError("Referenced raw record does not exist")
        if (raw.source.environment_id, raw.source.source_id) != (
            event.environment_id,
            event.source_id,
        ):
            raise NormalizedIntegrityError("Referenced raw record scope differs")
        metadata = json.loads(ref.reference_json)
        if (
            metadata.get("kind") != "cdm.raw.record.v1"
            or metadata.get("raw_record_id") != str(ref.raw_record_id)
            or metadata.get("environment_id") != str(event.environment_id)
            or metadata.get("source_id") != str(event.source_id)
        ):
            raise NormalizedIntegrityError("Stored raw reference metadata differs")
        expected = metadata.get("sha256")
        if (
            raw.payload_sha256 != expected
            or sha256(raw.raw_payload).hexdigest() != expected
        ):
            raise NormalizedIntegrityError("Referenced raw record digest differs")


def _event_parameters(event: NormalizedEvent) -> dict:
    params = asdict(event)
    for key in ("event_id", "environment_id", "source_id"):
        params[key] = str(params[key])
    del params["mapping_ref"]
    params["mapping_ref_json"] = event.mapping_ref.model_dump_json()
    params["transform_revisions_json"] = json.dumps(params.pop("transform_revisions"))
    params["stored_at"] = event.stored_at.isoformat(timespec="microseconds")
    return params


class NormalizedEventRepository:
    def __init__(self, database: SQLiteDatabase) -> None:
        self._database = database

    def get_event(self, event_id: UUID) -> NormalizedEvent | None:
        with _storage_errors(), self._database.read_only() as connection:
            connection.row_factory = sqlite3.Row
            return _event(connection, event_id)

    def list_raw_references(self, event_id: UUID) -> tuple[NormalizedRawReference, ...]:
        with _storage_errors(), self._database.read_only() as connection:
            return _raw_refs(connection, event_id)

    @staticmethod
    def _graph_item(connection, event: NormalizedEvent) -> GraphHandoffItem:
        refs = _raw_refs(connection, event.event_id)
        if (
            sha256(event.payload_json.encode("utf-8")).hexdigest()
            != event.payload_sha256
            or sha256(event.validation_report).hexdigest()
            != event.validation_report_sha256
        ):
            raise NormalizedIntegrityError(
                "Stored event payload or report digest differs"
            )
        if not refs or any(ref.ordinal != i for i, ref in enumerate(refs)):
            raise NormalizedIntegrityError("Stored event raw references are incomplete")
        _check_raw_refs(connection, event, refs)
        return GraphHandoffItem(event, refs)

    def read_graph_event(
        self, event_id: UUID, environment_id: UUID, source_id: UUID | None
    ) -> GraphHandoffItem | None:
        """Read one eligible member of a fixed job using the paged handoff checks."""
        with _storage_errors(), self._database.read_only() as connection:
            connection.row_factory = sqlite3.Row
            event = _event(connection, event_id)
            if (
                event is None
                or not event.graph_eligible
                or event.environment_id != environment_id
                or (source_id is not None and event.source_id != source_id)
            ):
                return None
            return self._graph_item(connection, event)

    def read_graph_events(
        self,
        environment_id: UUID,
        *,
        source_id: UUID | None = None,
        limit: int = 50,
        after_event_id: UUID | None = None,
    ) -> GraphHandoffPage:
        """Read a bounded page of committed eligible events in ascending event-ID order."""
        if not isinstance(environment_id, UUID) or (
            source_id is not None and not isinstance(source_id, UUID)
        ):
            raise ValueError("Graph handoff requires UUID scope")
        if after_event_id is not None and not isinstance(after_event_id, UUID):
            raise ValueError("Graph handoff cursor must be a UUID")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Graph handoff page limit must be between 1 and 100")

        predicates = ["environment_id = ?", "graph_eligible = 1", "event_id > ?"]
        parameters = [
            str(environment_id),
            str(after_event_id) if after_event_id else "",
        ]
        if source_id is not None:
            predicates.append("source_id = ?")
            parameters.append(str(source_id))

        with _storage_errors(), self._database.read_only() as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"""SELECT * FROM normalized_events WHERE {" AND ".join(predicates)}
                    ORDER BY event_id LIMIT ?""",
                (*parameters, limit + 1),
            ).fetchall()
            items = [
                self._graph_item(connection, _decode_event(row)) for row in rows[:limit]
            ]

        return GraphHandoffPage(
            tuple(items), items[-1].event.event_id if len(rows) > limit else None
        )

    def store(
        self, event: NormalizedEvent, refs: tuple[NormalizedRawReference, ...]
    ) -> tuple[PersistenceStatus, NormalizedEvent]:
        with _storage_errors(), self._database.connect(immediate=True) as connection:
            connection.row_factory = sqlite3.Row
            existing = _event(connection, event.event_id)
            if existing is not None and (
                existing.payload_json != event.payload_json
                or existing.payload_sha256 != event.payload_sha256
                or existing.lineage() != event.lineage()
                or _raw_refs(connection, event.event_id) != refs
            ):
                raise NormalizedIdentityConflict(
                    "Processing identity already has different payload or lineage"
                )

            _check_raw_refs(connection, event, refs)
            if existing is not None:
                return PersistenceStatus.ALREADY_STORED, existing

            connection.execute(
                """INSERT INTO normalized_events (
                       event_id, processing_run_id, processing_unit_id, environment_id, source_id,
                       class_uid, event_time, payload_json, payload_sha256, mapping_ref_json,
                       schema_version, schema_compile_version, schema_sha256, transform_revisions_json,
                       validation_report, validation_report_sha256, validation_correlation_id,
                       validation_status, toolkit_version, evidence_quality_status,
                       evidence_policy_id, evidence_policy_version, decision_policy_version,
                       graph_eligible, stored_at
                   ) VALUES (
                       :event_id, :processing_run_id, :processing_unit_id, :environment_id, :source_id,
                       :class_uid, :event_time, :payload_json, :payload_sha256, :mapping_ref_json,
                       :schema_version, :schema_compile_version, :schema_sha256, :transform_revisions_json,
                       :validation_report, :validation_report_sha256, :validation_correlation_id,
                       :validation_status, :toolkit_version, :evidence_quality_status,
                       :evidence_policy_id, :evidence_policy_version, :decision_policy_version,
                       :graph_eligible, :stored_at
                   )""",
                _event_parameters(event),
            )
            connection.executemany(
                """INSERT INTO normalized_event_raw_refs
                   (event_id, raw_record_id, ordinal, raw_ref_json) VALUES (?, ?, ?, ?)""",
                (
                    (
                        str(event.event_id),
                        str(ref.raw_record_id),
                        ref.ordinal,
                        ref.reference_json,
                    )
                    for ref in refs
                ),
            )
        return PersistenceStatus.STORED, event
