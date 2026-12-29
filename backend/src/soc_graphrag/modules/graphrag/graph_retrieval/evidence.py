"""Typed, bounded evidence retrieval for trusted in-process callers.

No planner, arbitrary Cypher, persistent investigation state or authorization.
Keep the managed target stable across calls, including pagination.
"""

import base64
import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from neo4j.exceptions import DriverError, Neo4jError

from soc_graphrag.modules.graphrag.graph_retrieval.graph import (
    EventFilter,
    GraphQueryLimit,
    GraphQueryService,
)
from soc_graphrag.modules.graphrag.graph_retrieval.storage import (
    EvidenceDataAccess,
    EvidenceIntegrityError,
    EvidenceReadLimit,
    EvidenceStorageUnavailable,
)
from soc_graphrag.modules.knowledge_graph import schema_v21 as schema
from soc_graphrag.modules.knowledge_graph.projection.models import (
    ProjectionContractError,
    ProjectionIntegrityError,
)
from soc_graphrag.modules.knowledge_graph.synchronization.models import (
    SyncBlocked,
    SyncError,
)
from soc_graphrag.modules.normalized_storage.models import (
    NormalizedIntegrityError,
    NormalizedStorageUnavailable,
)
from soc_graphrag.modules.raw_ingestion.errors import (
    RawIntegrityError,
    RawStorageUnavailable,
)

VERSION = "evidence-bundle-1.0.0"
MAX_BUNDLE_BYTES = 8 * 1024 * 1024
MAX_INSPECT_RAW_BYTES = 1024 * 1024


class RetrievalStatus(StrEnum):
    FOUND = "FOUND"
    EMPTY = "EMPTY"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class FindEvents:
    filters: EventFilter = field(default_factory=EventFilter)
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class FindEntities:
    entity_type: str
    value: str | None = None
    scope: str | None = None
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class ObservationSelection:
    scope: str
    source_id: str
    projection_fingerprint: str


@dataclass(frozen=True, slots=True)
class GetEvent:
    record_id: str
    observations: ObservationSelection | None = None


@dataclass(frozen=True, slots=True)
class ExpandEntity:
    entity_id: str
    role: str | None = None
    filters: EventFilter = field(default_factory=EventFilter)
    limit: int = 50
    offset: int = 0
    seed_scope: str | None = None


@dataclass(frozen=True, slots=True)
class CorrelateEvent:
    record_id: str
    rule: str


@dataclass(frozen=True, slots=True)
class AggregateEvents:
    filters: EventFilter = field(default_factory=EventFilter)
    group_by: str | None = None
    entity_id: str | None = None
    role: str | None = None
    max_events: int = 1000
    operation: str = "COUNT"
    field: str | None = None
    metric_role: str | None = None
    group_role: str | None = None
    group_order: str = "KEY_ASC"
    group_limit: int | None = None
    metric_entity_type: str | None = None
    group_entity_type: str | None = None
    include_entity_seeds: bool = False


@dataclass(frozen=True, slots=True)
class InspectEvidence:
    record_id: str
    # None returns normalized bytes as UTF-8 text and reference metadata only.
    # An explicit ordinal opts into reading a single referenced raw record.
    raw_ordinal: int | None = None


Request = FindEvents | FindEntities | GetEvent | ExpandEntity | CorrelateEvent | AggregateEvents | InspectEvidence
_REQUESTS = (FindEvents, FindEntities, GetEvent, ExpandEntity, CorrelateEvent, AggregateEvents, InspectEvidence)


def request_fields(req: Request) -> dict:
    fields = asdict(req)
    if isinstance(req, (FindEvents, ExpandEntity, AggregateEvents)):
        filters = fields["filters"]
        for key in ("source_ids", "scopes", "property_filters", "entity_filters"):
            values = filters.pop(key)
            if values:
                filters[key] = list(values)
    if isinstance(req, GetEvent) and req.observations is None:
        fields.pop("observations")
    if isinstance(req, ExpandEntity) and req.seed_scope is None:
        fields.pop("seed_scope")
    if isinstance(req, AggregateEvents):
        for key, default in (("operation", "COUNT"), ("field", None), ("metric_role", None),
                             ("group_role", None), ("group_order", "KEY_ASC"), ("group_limit", None),
                             ("metric_entity_type", None), ("group_entity_type", None), ("include_entity_seeds", False)):
            if fields[key] == default:
                fields.pop(key)
    return fields


def _json_default(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError("Unsupported evidence value")


def _json(value):
    return json.dumps(value, default=_json_default, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class EvidenceBundle:
    # JSON-native detached result; consumers should treat nested values as read-only.
    version: str
    status: RetrievalStatus
    operation: str
    request: dict = field(repr=False)
    context: dict
    data: dict = field(repr=False)
    provenance: dict = field(repr=False)
    metadata: dict

    def to_json(self) -> str:
        return _json(asdict(self))


def _data():
    return {"events": [], "entities": [], "relationships": [], "observations": [],
            "correlations": [], "aggregate": None, "normalized": None, "raw": None}


class EvidenceRetrievalService:
    """One checked graph reader, one archive derived from that reader's target.

    Not an authorization boundary: the application must choose an authorized
    environment/target. No independent database path or scope supplied per call.
    """

    def __init__(self, graph: GraphQueryService):
        if not isinstance(graph, GraphQueryService):
            raise TypeError("Expected GraphQueryService")
        self.graph = graph
        self.context = {"environment_id": graph.environment_id, "target_id": graph.target_id,
                        "database_id": graph.target.database_id,
                        "policy_sha256": graph.service.artifacts.reference.sha256}

    def _bundle(self, req, status, reason, *, data=None, provenance=None, metadata=None):
        meta = {"reason": reason, "complete": False, "next_offset": None,
                "coverage": "REQUESTED_PROJECTED_EVIDENCE_ONLY", "stable_target_required": True,
                "session_snapshot": False, "causal_proof": False}
        if metadata:
            meta.update(metadata)
        result = EvidenceBundle(VERSION, status, type(req).__name__, request_fields(req), self.context.copy(),
                                data or _data(), provenance or {}, meta)
        # Detach driver dictionaries/temporal values and enforce a hard serialized
        # response budget. No silent shortening or misleading partial evidence.
        encoded = result.to_json()
        if len(encoded.encode("utf-8")) > MAX_BUNDLE_BYTES:
            return EvidenceBundle(VERSION, RetrievalStatus.UNAVAILABLE, type(req).__name__, {},
                                  self.context.copy(), _data(), {}, {
                                      "reason": "BUNDLE_BYTES_LIMIT", "complete": False, "next_offset": None,
                                      "coverage": "NO_RESULT", "stable_target_required": True,
                                      "session_snapshot": False, "causal_proof": False})
        decoded = json.loads(encoded)
        decoded["status"] = RetrievalStatus(decoded["status"])
        return EvidenceBundle(**decoded)

    @staticmethod
    def _event(row, data, provenance):
        props = dict(row["props"])
        rid = props["record_id"]
        pins = [json.loads(pin) for pin in props.pop("raw_reference_pins")]
        props.pop("observations_json", None)
        if rid not in provenance:
            data["events"].append({"labels": list(row["labels"]), "props": props})
            provenance[rid] = {"record_id": rid, "source_id": props["source_id"],
                               "environment_id": props["environment_id"],
                               "payload_sha256": props["payload_sha256"],
                               "projection_fingerprint": props["projection_fingerprint"],
                               "normalized_lineage_sha256": props["normalized_lineage_sha256"],
                               "mapping_id": props["mapping_id"], "mapping_version": props["mapping_version"],
                               "mapping_sha256": props["mapping_sha256"],
                               "scope_status": props["scope_status"],
                               "raw_references": [{"ordinal": i, "raw_record_id": pin[0], "payload_sha256": pin[1]}
                                                  for i, pin in enumerate(pins)]}
        return rid

    @staticmethod
    def _entity(row, data):
        eid = row["props"]["entity_id"]
        if not any(x["props"]["entity_id"] == eid for x in data["entities"]):
            data["entities"].append({**row, "labels": sorted(row["labels"])})
        return eid

    def _detail(self, result, data, provenance):
        rid = self._event(result["event"], data, provenance)
        for row in result["relationships"]:
            eid = self._entity({"labels": row["entity_labels"], "props": row["entity_props"]}, data)
            data["relationships"].append({"record_id": rid, "entity_id": eid, "type": row["type"],
                                          "props": row["props"]})
        data["observations"].extend({"record_id": rid, "observation": x} for x in result["observations"])
        return rid

    def _inspect(self, req, result, data, provenance):
        rid = self._detail(result, data, provenance)
        props = result["event"]["props"]
        access = EvidenceDataAccess(self.graph.service.state.database, UUID(self.graph.environment_id),
                                    source_id=UUID(props["source_id"]))
        item = access.read_normalized(UUID(rid), expected_sha256=props["payload_sha256"])
        if item is None:
            raise EvidenceIntegrityError("GRAPH_ARCHIVE_REFERENCE_MISSING")
        e = item.event
        ref = e.mapping_ref
        refs = [{"ordinal": r.ordinal, "raw_record_id": str(r.raw_record_id), "payload_sha256": r.payload_sha256}
                for r in item.raw_references]
        if (not e.graph_eligible or refs != provenance[rid]["raw_references"] or
                (e.class_uid, e.event_time, ref.mapping_id, ref.mapping_version, ref.config_sha256,
                 ref.activity_id, ref.type_uid, e.schema_version, e.schema_sha256, e.schema_compile_version) !=
                (props["class_uid"], props.get("record_time_ms"), props["mapping_id"], props["mapping_version"],
                 props["mapping_sha256"], props["activity_id"], props["type_uid"], props["ocsf_schema_version"],
                 props["ocsf_schema_sha256"], props["ocsf_schema_compile_version"])):
            raise EvidenceIntegrityError("GRAPH_ARCHIVE_PIN_MISMATCH")
        data["normalized"] = {"record_id": rid, "payload_json": e.payload_json, "payload_sha256": e.payload_sha256,
                              "validation_status": e.validation_status,
                              "validation_report_sha256": e.validation_report_sha256,
                              "raw_references": [r | {"adaptation_pointer": item.raw_references[i].adaptation_pointer}
                                                 for i, r in enumerate(refs)]}
        if req.raw_ordinal is not None:
            if req.raw_ordinal >= len(refs):
                return RetrievalStatus.UNAVAILABLE, "RAW_ORDINAL_NOT_FOUND"
            pin = item.raw_references[req.raw_ordinal]
            raw = access.read_raw(pin.raw_record_id, expected_sha256=pin.payload_sha256)
            if raw is None:
                raise EvidenceIntegrityError("REFERENCED_RAW_MISSING")
            if raw.payload_size_bytes > MAX_INSPECT_RAW_BYTES:
                raise EvidenceReadLimit("RAW_RESPONSE_BYTES_LIMIT")
            data["raw"] = {"raw_record_id": str(raw.raw_record_id), "payload_sha256": raw.payload_sha256,
                           "payload_size_bytes": raw.payload_size_bytes, "content_type": raw.content_type,
                           "source_id": str(raw.source_id), "binding_id": str(raw.binding_id),
                           "received_at": raw.received_at.isoformat(),
                           "payload_encoding": "base64", "payload": base64.b64encode(raw.raw_payload).decode("ascii")}
        return RetrievalStatus.FOUND, "INSPECTED_REFERENCES"

    def retrieve(self, req: Request) -> EvidenceBundle:
        if type(req) not in _REQUESTS:
            raise TypeError("Unsupported typed retrieval request")
        data, provenance = _data(), {}
        status, reason, meta = RetrievalStatus.FOUND, "MATCHING_EVIDENCE", {"complete": True}
        try:
            if isinstance(req, FindEvents):
                page = self.graph.find_events(req.filters, limit=req.limit, offset=req.offset)
            elif isinstance(req, FindEntities):
                page = self.graph.entities(**asdict(req))
            elif isinstance(req, ExpandEntity):
                page = self.graph.expand_entity(req.entity_id, role=req.role, filters=req.filters,
                                                limit=req.limit, offset=req.offset,
                                                **({"seed_scope": req.seed_scope} if req.seed_scope else {}))
            else:
                page = None
            if page is not None:
                if isinstance(req, ExpandEntity):
                    if page["seed"] is None:
                        return self._bundle(req, RetrievalStatus.UNAVAILABLE, "SEED_NOT_FOUND")
                    self._entity(page["seed"], data)
                for row in page["items"]:
                    if isinstance(req, FindEntities):
                        self._entity(row, data)
                    else:
                        self._event(row, data, provenance)
                status = (RetrievalStatus.PARTIAL if page["truncated"] else
                          RetrievalStatus.FOUND if page["items"] else RetrievalStatus.EMPTY)
                reason = "MORE_RESULTS" if page["truncated"] else "PAGE_EXHAUSTED"
                meta = {"complete": not page["truncated"] and req.offset == 0,
                        "next_offset": page["next_offset"], "offset": req.offset,
                        "returned_count": len(page["items"]), "page_exhausted": not page["truncated"]}
            elif isinstance(req, GetEvent) and req.observations is not None:
                schema.require(
                    type(req.observations) is ObservationSelection,
                    "expected observation selection",
                )
                try:
                    result = self.graph.scoped_observations(
                        req.record_id, **asdict(req.observations)
                    )
                except (
                    NormalizedIntegrityError,
                    RawIntegrityError,
                    ProjectionContractError,
                    ProjectionIntegrityError,
                ):
                    return self._bundle(
                        req, RetrievalStatus.ERROR, "ARCHIVE_INTEGRITY_ERROR"
                    )
                except (NormalizedStorageUnavailable, RawStorageUnavailable):
                    return self._bundle(
                        req, RetrievalStatus.ERROR, "STORAGE_OR_SYNC_ERROR"
                    )
                if result is None or not result["observations"]:
                    return self._bundle(
                        req,
                        RetrievalStatus.UNAVAILABLE,
                        "SCOPED_OBSERVATIONS_NOT_AVAILABLE",
                    )
                rid = self._event(result["event"], data, provenance)
                data["observations"] = [
                    {"record_id": rid, "observation": row}
                    for row in result["observations"]
                ]
                meta["observation_scope"] = req.observations.scope
                meta["coverage"] = "RESOLVED_OBSERVATIONS_IN_REQUESTED_SCOPE"
            elif isinstance(req, (GetEvent, InspectEvidence)):
                if isinstance(req, InspectEvidence) and req.raw_ordinal is not None:
                    schema.integer(req.raw_ordinal, lo=0, hi=31)
                result = self.graph.event(req.record_id)
                if result is None:
                    return self._bundle(req, RetrievalStatus.UNAVAILABLE, "EVENT_NOT_FOUND")
                if isinstance(req, GetEvent):
                    self._detail(result, data, provenance)
                else:
                    status, reason = self._inspect(req, result, data, provenance)
                    meta["complete"] = status == RetrievalStatus.FOUND
            elif isinstance(req, AggregateEvents):
                options = request_fields(req)
                options["filters"] = req.filters
                result = self.graph.aggregate_events(**options)
                if req.entity_id is not None:
                    if result["seed"] is None:
                        return self._bundle(req, RetrievalStatus.UNAVAILABLE, "SEED_NOT_FOUND")
                    self._entity(result["seed"], data)
                data["aggregate"] = {k: v for k, v in result.items() if k != "seed"}
                status = RetrievalStatus.FOUND if result["count"] else RetrievalStatus.EMPTY
                meta["coverage"] = result["coverage"]
                # Counts are verified by B; not individual citation lists.
                meta["individual_evidence_listed"] = False
            elif isinstance(req, CorrelateEvent):
                result = self.graph.correlate(req.record_id, req.rule)
                original = result["status"]
                meta.update({"correlation_status": original, "correlation_rule": req.rule,
                             "correlation_reason": result.get("reason"),
                             "rule_version": result.get("rule_version"),
                             "evaluated_candidates": result.get("evaluated_candidates"),
                             "candidate_outcomes": result.get("candidate_outcomes"),
                             "rule_fields": result.get("rule_fields"),
                             "scope_semantics": result.get("scope_semantics"),
                             "time_resolution": result.get("time_resolution"),
                             "rule_limits": result.get("limits"),
                             "coverage": "RULE_RETRIEVED_CANDIDATES_ONLY"})
                if result.get("seed") is not None:
                    self._event(result["seed"], data, provenance)
                for match in result["matches"]:
                    rid = self._event(match["event"], data, provenance)
                    data["correlations"].append({"seed_record_id": req.record_id, "matched_record_id": rid,
                                                "rule": req.rule, "rule_version": result.get("rule_version"),
                                                "outcome": match["outcome"], "reason": match["reason"],
                                                "physical_edge": False})
                status = {"MATCHES": RetrievalStatus.FOUND,
                          "NO_MATCH_IN_RETRIEVED_CANDIDATES": RetrievalStatus.EMPTY,
                          "BLOCKED": RetrievalStatus.UNAVAILABLE, "INSUFFICIENT_SEED": RetrievalStatus.UNAVAILABLE,
                          "SEED_NOT_FOUND": RetrievalStatus.UNAVAILABLE}[original]
                if result["truncated"]:
                    status = RetrievalStatus.PARTIAL
                # Insufficient candidate data is not a complete negative result.
                if (status in (RetrievalStatus.FOUND, RetrievalStatus.EMPTY)
                        and (result.get("candidate_outcomes") or {}).get("INSUFFICIENT", 0)):
                    status = RetrievalStatus.PARTIAL
                reason = original
                meta["complete"] = status in (RetrievalStatus.FOUND, RetrievalStatus.EMPTY) and not (
                    result.get("candidate_outcomes") or {}).get("INSUFFICIENT", 0)
            return self._bundle(req, status, reason, data=data, provenance=provenance, metadata=meta)
        except (GraphQueryLimit, EvidenceReadLimit):
            return self._bundle(req, RetrievalStatus.UNAVAILABLE, "READ_BUDGET_EXCEEDED")
        except SyncBlocked:
            return self._bundle(req, RetrievalStatus.UNAVAILABLE, "SYNC_OR_TARGET_BLOCKED")
        except (EvidenceStorageUnavailable, DriverError, Neo4jError, sqlite3.Error, OSError, SyncError):
            return self._bundle(req, RetrievalStatus.ERROR, "STORAGE_OR_SYNC_ERROR")
        except EvidenceIntegrityError:
            return self._bundle(req, RetrievalStatus.ERROR, "ARCHIVE_INTEGRITY_ERROR")
        except schema.SchemaV21Error as exc:
            if str(exc) in ("occurrence budget exceeded", "candidate budget exceeded; no complete result"):
                return self._bundle(req, RetrievalStatus.UNAVAILABLE, "READ_BUDGET_EXCEEDED")
            return self._bundle(req, RetrievalStatus.ERROR, "GRAPH_CONTRACT_OR_INTEGRITY_ERROR")
