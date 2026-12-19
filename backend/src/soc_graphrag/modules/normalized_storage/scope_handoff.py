"""Read replay-only identity scopes from archived raw source snapshots.

Call with items returned by the existing, integrity-checked Graph Handoff.
Never look up current source configuration or promote replay scopes to identities.
"""

import json
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import UUID

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase

from ..raw_ingestion.repository import RawReader, RawRepository
from ..source_registry.scope import SCOPE_KEY, ScopePlan, scope_metadata, verify_dataset
from .models import GraphHandoffItem, GraphHandoffPage
from .repository import NormalizedEventRepository

ScopeStatus = Literal["VERIFIED_REPLAY_SCOPE", "MISSING_SCOPE", "REJECTED_SCOPE"]


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True, slots=True)
class RawScopeEvidence:
    raw_record_id: UUID
    payload_sha256: str
    dataset_record_ids: tuple[str, ...]
    source_snapshot_sha256: str
    binding_id: UUID
    client_id: UUID


@dataclass(frozen=True, slots=True)
class ReplayScopeHandoff:
    event_id: UUID
    status: ScopeStatus
    reason: str
    environment_id: UUID
    source_id: UUID
    sensor_scope: str | None = None
    host_scope: str | None = None
    account_observation_scope: str | None = None
    provenance_sha256: str | None = None
    evidence: tuple[RawScopeEvidence, ...] = ()


@dataclass(frozen=True, slots=True)
class ScopedGraphHandoffItem:
    handoff: GraphHandoffItem
    scope: ReplayScopeHandoff


@dataclass(frozen=True, slots=True)
class ScopedGraphHandoffPage:
    items: tuple[ScopedGraphHandoffItem, ...]
    next_after_event_id: UUID | None


class ReplayScopeReader:
    """DS.02-only accessor, using a trusted operator plan and verified raw evidence.

    The ordinary Graph Handoff is unchanged. Scope is an additional read-only view.
    The dataset is verified once at construction, never per event. No labels are read.
    """

    def __init__(self, database: SQLiteDatabase, plan: ScopePlan, dataset: Path):
        verify_dataset(plan, dataset)
        # Pin the exact bytes used to construct the index, including after verification.
        provenance = (dataset / "provenance.jsonl").read_bytes()
        if sha256(provenance).hexdigest() != plan.provenance_sha256:
            raise ValueError("Dataset provenance changed during scope initialization")
        self._database = database
        self._environment = plan.environment_id
        self._provenance = plan.provenance_sha256
        self._expected = {
            a.source_id: (a, _canonical(scope_metadata(plan, a)))
            for a in plan.assignments
        }
        self._client = plan.client_id
        index = defaultdict(lambda: defaultdict(list))
        for line in provenance.splitlines():
            row = json.loads(line)
            index[row["sha256"]][(row["source"], row["host"])].append(row["record_id"])
        self._index = {
            digest: {partition: tuple(sorted(ids)) for partition, ids in groups.items()}
            for digest, groups in index.items()
        }

    def _resolve(self, reader: RawReader, item: GraphHandoffItem) -> ReplayScopeHandoff:
        event = item.event

        def result(status: ScopeStatus, reason: str, **kwargs) -> ReplayScopeHandoff:
            return ReplayScopeHandoff(
                event.event_id, status, reason, event.environment_id, event.source_id, **kwargs
            )

        if not event.graph_eligible or not item.raw_references or any(
            ref.ordinal != i for i, ref in enumerate(item.raw_references)
        ):
            return result("REJECTED_SCOPE", "INVALID_HANDOFF")
        if event.environment_id != self._environment or event.source_id not in self._expected:
            return result("MISSING_SCOPE", "OUTSIDE_SCOPE_PLAN")
        assignment, expected = self._expected[event.source_id]
        metadata = json.loads(expected)
        evidence = []
        missing = False
        for ref in item.raw_references:
            raw = reader.get_raw_record(ref.raw_record_id)
            if raw is None:
                return result("REJECTED_SCOPE", "RAW_REFERENCE_NOT_FOUND")
            source = raw.source
            try:
                raw_ref = json.loads(ref.reference_json)
                if not isinstance(raw_ref, dict):
                    raise ValueError("Invalid raw reference")
            except (ValueError, TypeError):
                return result("REJECTED_SCOPE", "INVALID_RAW_REFERENCE")
            if (
                raw.raw_record_id != ref.raw_record_id
                or (source.environment_id, source.source_id) != (event.environment_id, event.source_id)
                or raw_ref.get("kind") != "cdm.raw.record.v1"
                or raw_ref.get("raw_record_id") != str(ref.raw_record_id)
                or raw_ref.get("environment_id") != str(event.environment_id)
                or raw_ref.get("source_id") != str(event.source_id)
                or raw_ref.get("sha256") != raw.payload_sha256
                or len(raw.raw_payload) != raw.payload_size_bytes
                or sha256(raw.raw_payload).hexdigest() != raw.payload_sha256
            ):
                return result("REJECTED_SCOPE", "RAW_REFERENCE_INTEGRITY_MISMATCH")
            if SCOPE_KEY not in source.source_config:
                missing = True
                continue
            try:
                archived_metadata = _canonical(source.source_config[SCOPE_KEY])
            except (ValueError, TypeError, RecursionError):
                return result("REJECTED_SCOPE", "INVALID_ARCHIVED_SCOPE")
            if (
                (source.client_id, source.binding_id, source.external_source_id, source.producer_hint)
                != (self._client, assignment.binding_id, assignment.external_source_id, assignment.producer)
                or archived_metadata != expected
            ):
                return result("REJECTED_SCOPE", "ARCHIVED_SCOPE_OR_BINDING_MISMATCH")
            groups = self._index.get(raw.payload_sha256, {})
            partition = (assignment.producer, assignment.host_partition)
            if partition not in groups:
                return result("REJECTED_SCOPE", "RAW_NOT_IN_DECLARED_PARTITION")
            if len(groups) != 1:
                return result("REJECTED_SCOPE", "RAW_DIGEST_AMBIGUOUS_ACROSS_PARTITIONS")
            evidence.append(RawScopeEvidence(
                raw.raw_record_id, raw.payload_sha256, groups[partition],
                sha256(_canonical(source.model_dump(mode="json")).encode()).hexdigest(),
                source.binding_id, source.client_id,
            ))
        if missing:
            return result("MISSING_SCOPE", "ARCHIVED_SCOPE_ABSENT")
        return result(
            "VERIFIED_REPLAY_SCOPE", "ARCHIVED_SCOPE_AND_DATASET_PARTITION_MATCH",
            sensor_scope=metadata.get("sensor_scope"),
            host_scope=metadata.get("host_scope"),
            account_observation_scope=metadata.get("account_observation_scope"),
            provenance_sha256=self._provenance,
            evidence=tuple(evidence),
        )

    def resolve(self, item: GraphHandoffItem) -> ReplayScopeHandoff:
        """Resolve one already-verified handoff. No registry lookup or write."""
        with RawRepository(self._database).read() as reader:
            return self._resolve(reader, item)

    def resolve_page(self, page: GraphHandoffPage) -> ScopedGraphHandoffPage:
        """Resolve a bounded handoff page in one raw read snapshot."""
        with RawRepository(self._database).read() as reader:
            items = tuple(
                ScopedGraphHandoffItem(item, self._resolve(reader, item)) for item in page.items
            )
        return ScopedGraphHandoffPage(items, page.next_after_event_id)

    def read_graph_events(
        self, environment_id: UUID, *, source_id: UUID | None = None,
        limit: int = 50, after_event_id: UUID | None = None,
    ) -> ScopedGraphHandoffPage:
        """Use the existing checked handoff, then read its immutable raw references."""
        page = NormalizedEventRepository(self._database).read_graph_events(
            environment_id, source_id=source_id, limit=limit, after_event_id=after_event_id,
        )
        return self.resolve_page(page)
