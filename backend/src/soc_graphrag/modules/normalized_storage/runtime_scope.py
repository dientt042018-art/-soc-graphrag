"""Runtime handoff on the existing archive, without inventing identity authority.

DS.02 proof remains opt-in; ordinary sources retain observations without shared
identity. A claim that cannot be verified is not equivalent to absent scope.
"""

import json
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase

from ..raw_ingestion.repository import RawReader, RawRepository
from ..source_registry.scope import SCOPE_KEY, ScopePlan
from .models import GraphHandoffItem, NormalizedIntegrityError
from .repository import NormalizedEventRepository
from .scope_handoff import (
    RawScopeEvidence,
    ReplayScopeHandoff,
    ReplayScopeReader,
    ScopedGraphHandoffItem,
    ScopedGraphHandoffPage,
)

RUNTIME_SCOPE_VERSION = "archive-scope-1.0.0"


class RuntimeScopeError(NormalizedIntegrityError):
    """An invalid or unverified archived scope claim; do not project it."""


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _invalid_constant(value):
    raise ValueError("invalid JSON constant")


class RuntimeScopeReader:
    """Read committed events by ID or bounded page; no registry lookup or write.

    With no replay plan, a source claiming DS.02 scope is rejected, not downgraded.
    With a plan, only the existing verifier can assign a replay scope. For ordinary
    unscoped sources, return MISSING_SCOPE and immutable raw lineage evidence.
    No new namespace or cross-source identity authority is asserted here.
    """

    def __init__(
        self, database: SQLiteDatabase, *, replay_plan: ScopePlan | None = None,
        replay_dataset: Path | None = None,
    ):
        if (replay_plan is None) != (replay_dataset is None):
            raise ValueError("replay plan and dataset must be supplied together")
        self._database = database
        self._events = NormalizedEventRepository(database)
        self._replay = (
            ReplayScopeReader(database, replay_plan, replay_dataset)
            if replay_plan is not None and replay_dataset is not None else None
        )

    def _resolve(self, reader: RawReader, item: GraphHandoffItem) -> ScopedGraphHandoffItem:
        event = item.event
        refs = item.raw_references
        if not event.graph_eligible or not refs or any(r.ordinal != i for i, r in enumerate(refs)):
            raise RuntimeScopeError("INVALID_HANDOFF")
        if len({r.raw_record_id for r in refs}) != len(refs):
            raise RuntimeScopeError("DUPLICATE_RAW_REFERENCE")
        evidence = []
        claims = []
        for ref in refs:
            raw = reader.get_raw_record(ref.raw_record_id)
            if raw is None:
                raise RuntimeScopeError("RAW_REFERENCE_NOT_FOUND")
            try:
                meta = json.loads(ref.reference_json, object_pairs_hook=_unique_object,
                                  parse_constant=_invalid_constant)
                if not isinstance(meta, dict):
                    raise ValueError("reference must be an object")
            except (ValueError, TypeError, RecursionError) as exc:
                raise RuntimeScopeError("INVALID_RAW_REFERENCE") from exc
            source = raw.source
            if (
                raw.raw_record_id != ref.raw_record_id
                or (source.environment_id, source.source_id) != (event.environment_id, event.source_id)
                or meta.get("kind") != "cdm.raw.record.v1"
                or meta.get("raw_record_id") != str(ref.raw_record_id)
                or meta.get("environment_id") != str(event.environment_id)
                or meta.get("source_id") != str(event.source_id)
                or meta.get("sha256") != raw.payload_sha256
                or len(raw.raw_payload) != raw.payload_size_bytes
                or sha256(raw.raw_payload).hexdigest() != raw.payload_sha256
            ):
                raise RuntimeScopeError("RAW_REFERENCE_INTEGRITY_MISMATCH")
            try:
                snapshot = json.dumps(source.model_dump(mode="json"), sort_keys=True,
                                      separators=(",", ":"), allow_nan=False).encode()
            except (ValueError, TypeError, RecursionError) as exc:
                raise RuntimeScopeError("INVALID_ARCHIVED_SOURCE_SNAPSHOT") from exc
            claims.append(SCOPE_KEY in source.source_config)
            evidence.append(RawScopeEvidence(raw.raw_record_id, raw.payload_sha256, (),
                                             sha256(snapshot).hexdigest(), source.binding_id,
                                             source.client_id))
        if any(claims):
            if not all(claims):
                raise RuntimeScopeError("MIXED_ARCHIVED_SCOPE_CLAIMS")
            if self._replay is None:
                raise RuntimeScopeError("REPLAY_SCOPE_PROOF_REQUIRED")
            # Archived rows are immutable; the reviewed reader checks the dataset,
            # assignment, binding, partition and digest again in a read snapshot.
            scope = self._replay.resolve(item)
            if scope.status != "VERIFIED_REPLAY_SCOPE":
                raise RuntimeScopeError(scope.reason)
            return ScopedGraphHandoffItem(item, scope)
        scope = ReplayScopeHandoff(
            event.event_id, "MISSING_SCOPE", "ARCHIVED_SCOPE_ABSENT",
            event.environment_id, event.source_id, evidence=tuple(evidence),
        )
        return ScopedGraphHandoffItem(item, scope)

    def read_graph_event(
        self, event_id: UUID, environment_id: UUID, source_id: UUID | None = None,
    ) -> ScopedGraphHandoffItem | None:
        if not isinstance(event_id, UUID) or not isinstance(environment_id, UUID) or (
            source_id is not None and not isinstance(source_id, UUID)
        ):
            raise ValueError("graph handoff requires UUID scope and ID")
        item = self._events.read_graph_event(event_id, environment_id, source_id)
        if item is None:
            return None
        with RawRepository(self._database).read() as reader:
            return self._resolve(reader, item)

    def read_graph_events(
        self, environment_id: UUID, *, source_id: UUID | None = None,
        limit: int = 50, after_event_id: UUID | None = None,
    ) -> ScopedGraphHandoffPage:
        page = self._events.read_graph_events(environment_id, source_id=source_id,
                                              limit=limit, after_event_id=after_event_id)
        with RawRepository(self._database).read() as reader:
            items = tuple(self._resolve(reader, item) for item in page.items)
        return ScopedGraphHandoffPage(items, page.next_after_event_id)
