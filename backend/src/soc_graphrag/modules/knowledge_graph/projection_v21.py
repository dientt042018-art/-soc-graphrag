"""FIX.06D: atomic, isolated DS.02 snapshot projection. No v1 sync activation.

Only use trusted ReplayScopeReader handoffs and an exclusive disposable database.
Existing snapshots are immutable: exact replay is a no-op, conflicts fail closed.
Incremental reconciliation and durable ACK/recovery belong to FIX.06E.
"""

import json
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from . import mapping_v21 as m
from . import resolution_v21 as r
from . import schema_v21 as s

PROJECTION_VERSION = "replay-projection-2.1.0"


def _canonical(value):
    if isinstance(value, datetime):
        return value.isoformat(timespec="milliseconds")
    if isinstance(value, dict):
        return {key: _canonical(v) for key, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_canonical(v) for v in value]
    return value


def _hash(value):
    return sha256(json.dumps(_canonical(value), sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class IsolatedReplayTarget:
    database: str
    database_id: str
    environment_id: str
    provenance_sha256: str
    allow_isolated_replay: bool = False

    def __post_init__(self):
        s.require(self.allow_isolated_replay is True, "explicit isolated replay opt-in required")
        s.text(self.database)
        s.text(self.database_id)
        s.require(self.database != "system", "system database prohibited")
        s.canonical_uuid(self.environment_id, 4)
        s.digest(self.provenance_sha256)


@dataclass(frozen=True)
class ProjectionSnapshot:
    events: tuple[dict, ...]
    entities: tuple[dict, ...]
    relationships: tuple[dict, ...]
    fingerprint: str


def _lineage(item, preview):
    e = item.handoff.event
    scope = item.scope
    return _hash({
        "record_id": str(e.event_id), "payload_sha256": e.payload_sha256,
        "validation_report_sha256": e.validation_report_sha256,
        "mapping_sha256": e.mapping_ref.config_sha256, "schema_sha256": e.schema_sha256,
        "raw_references": [m.strict_json(x.reference_json) for x in item.handoff.raw_references],
        "scope_status": scope.status, "scope_reason": scope.reason,
        "scope_provenance": scope.provenance_sha256,
        "scope_tokens": {k: getattr(scope, k) for k in s.REPLAY_FIELDS},
        "evidence": [{"raw_record_id": str(x.raw_record_id), "payload_sha256": x.payload_sha256,
                      "source_snapshot_sha256": x.source_snapshot_sha256,
                      "dataset_record_ids": list(x.dataset_record_ids),
                      "binding_id": str(x.binding_id), "client_id": str(x.client_id)}
                     for x in scope.evidence],
        "graph_mapping_version": preview.mapping.graph_mapping_version,
        "graph_mapping_sha256": preview.mapping.graph_mapping_sha256,
        "policy": preview.policy, "policy_version": preview.policy_version,
    })


def _final_event(item, preview):
    s.require(not preview.writable and not preview.mapping.writable, "unexpected writable preview")
    s.require(preview.policy == r.ObservationPolicy.DS02_OBSERVED_LABEL.value
              and preview.policy_version == r.POLICY_VERSION, "unexpected resolution policy")
    p = deepcopy(preview.mapping.event_properties)
    s.require(p["projection_version"] == m.PREVIEW_VERSION, "unexpected mapping version")
    candidates = {(c.relationship_type, c.field_path): c for c in preview.mapping.candidates}
    decisions = {(d.candidate.relationship_type, d.candidate.field_path): d for d in preview.decisions}
    s.require(len(candidates) == len(preview.mapping.candidates) == len(decisions) == len(preview.decisions)
              and candidates.keys() == decisions.keys(), "incomplete occurrence decisions")
    entities = {e.properties["entity_id"]: e for e in preview.entities}
    edges = {e.properties["rel_id"]: e for e in preview.relationships}
    s.require(len(entities) == len(preview.entities) and len(edges) == len(preview.relationships),
              "duplicate resolved ID")
    observations = m.strict_json(p["observations_json"])
    seen, used_edges, used_entities = set(), set(), set()
    for obs in observations:
        key = (obs["role"], obs["field_path"])
        if key not in decisions:
            # Non-string invalid observations and context/diagnostics are preserved.
            s.require(obs["identity_status"] != "PENDING_RESOLUTION", "unaccounted pending occurrence")
            continue
        s.require(key not in seen, "duplicate observation")
        seen.add(key)
        d = decisions[key]
        c = candidates[key]
        s.require(c == d.candidate and obs["observed_value"] == c.observed_value
                  and obs["qualifiers"] == c.qualifiers and obs["identity_status"] == c.identity_status,
                  "occurrence mismatch")
        obs.update(extraction_status=c.identity_status, extraction_reason=c.reason,
                   identity_status=d.status, reason=d.reason)
        if d.status == "FALLBACK_ONLY":
            s.require(d.entity_id is None and d.rel_id is None, "fallback has ID")
            continue
        s.require(d.status == "RESOLVED_OBSERVED_LABEL" and c.identity_status == "PENDING_RESOLUTION",
                  "invalid resolved occurrence")
        s.require(d.entity_id in entities and d.rel_id in edges and d.rel_id not in used_edges,
                  "invalid resolved references")
        entity, edge = entities[d.entity_id], edges[d.rel_id]
        ep, rp = entity.properties, edge.properties
        s.validate_entity(entity.labels, ep)
        s.validate_relationship(edge.relationship_type, p, ep, rp)
        s.require(edge.record_id == p["record_id"] and edge.entity_id == d.entity_id
                  and edge.relationship_type == c.relationship_type and ep["entity_type"] == c.entity_type
                  and ep["identity_value"] == c.canonical_value and ep["identity_semantics"] == "OBSERVED_LABEL"
                  and rp["field_path"] == c.field_path and rp["observed_value"] == c.observed_value
                  and {k: v for k, v in rp.items() if k not in {"rel_id", "field_path", "observed_value", "identity_semantics"}}
                  == c.qualifiers, "resolved occurrence mismatch")
        obs.update(entity_id=d.entity_id, rel_id=d.rel_id)
        used_edges.add(d.rel_id)
        used_entities.add(d.entity_id)
    s.require(seen == decisions.keys() and used_edges == edges.keys() and used_entities == entities.keys(),
              "unaccounted graph element")
    p["observations_json"] = m.canonical(observations)
    p["projection_version"] = PROJECTION_VERSION
    p["normalized_lineage_sha256"] = _lineage(item, preview)
    entity_rows = [{"labels": sorted(e.labels), "props": deepcopy(e.properties)} for e in preview.entities]
    edge_rows = [{"type": e.relationship_type, "record_id": e.record_id, "entity_id": e.entity_id,
                  "props": deepcopy(e.properties)} for e in preview.relationships]
    p["projection_fingerprint"] = _hash({"event": p, "labels": sorted(preview.mapping.labels),
                                         "entities": entity_rows, "relationships": edge_rows})
    s.validate_event(preview.mapping.labels, p)
    return {"labels": sorted(preview.mapping.labels), "props": p}, entity_rows, edge_rows


def build_snapshot(items, engine, target):
    """Re-resolve trusted handoffs; no caller-provided preview is writable."""
    s.require(isinstance(target, IsolatedReplayTarget), "isolated target required")
    resolver = r.ScopedIdentityResolver(engine, policy=r.ObservationPolicy.DS02_OBSERVED_LABEL)
    events, entities, edges = {}, {}, {}
    for item in items:
        preview = resolver.resolve(item)
        event, es, rs = _final_event(item, preview)
        p = event["props"]
        s.require(p["environment_id"] == target.environment_id
                  and p["scope_status"] == "VERIFIED_REPLAY_SCOPE"
                  and p["scope_provenance_sha256"] == target.provenance_sha256,
                  "snapshot requires checked DS.02 scope matching target")
        rid = p["record_id"]
        s.require(rid not in events, "duplicate Event input")
        events[rid] = event
        for row in es:
            eid = row["props"]["entity_id"]
            s.require(eid not in entities or entities[eid] == row, "conflicting shared Entity")
            entities[eid] = row
        for row in rs:
            rel_id = row["props"]["rel_id"]
            s.require(rel_id not in edges, "duplicate relationship ID")
            edges[rel_id] = row
    s.require(bool(events), "empty snapshot prohibited")
    result = tuple(tuple(d[k] for k in sorted(d)) for d in (events, entities, edges))
    return ProjectionSnapshot(*result, _hash(result))


def _catalog(tx):
    constraints = tx.run("SHOW CONSTRAINTS YIELD name, type, entityType, labelsOrTypes, properties, ownedIndex").data()
    indexes = tx.run("SHOW INDEXES YIELD name, type, entityType, labelsOrTypes, properties, owningConstraint, state").data()
    expected = {"kg21_event_id": ("UNIQUENESS", "NODE", "Event", ["record_id"]),
                "kg21_entity_id": ("UNIQUENESS", "NODE", "Entity", ["entity_id"])}
    expected.update({f"kg21_{kind.lower()}_id": ("RELATIONSHIP_UNIQUENESS", "RELATIONSHIP", kind, ["rel_id"])
                     for kind in s.RELATIONSHIP_TARGETS})
    independent = {
        "kg21_event_scope_class_time": ("Event", ["environment_id", "class_uid", "record_time_ms"]),
        "kg21_event_sensor_flow": ("Event", ["environment_id", "sensor_scope", "native_flow_id"]),
        "kg21_auth_host_time": ("Authentication", ["environment_id", "host_scope", "record_time_ms"]),
        "kg21_entity_value": ("Entity", ["environment_id", "entity_type", "identity_value"]),
    }
    cs, ix = {x["name"]: x for x in constraints}, {x["name"]: x for x in indexes}
    s.require(cs.keys() == expected.keys(), "unexpected constraint catalog")
    owned = set()
    for name, (kind, typ, label, props) in expected.items():
        row = cs[name]
        backing = row["ownedIndex"]
        s.require((row["type"], row["entityType"], row["labelsOrTypes"], row["properties"])
                  == (kind, typ, [label], props) and backing in ix, "constraint mismatch")
        index = ix[backing]
        s.require((index["type"], index["entityType"], index["labelsOrTypes"], index["properties"],
                   index["owningConstraint"], index["state"]) == ("RANGE", typ, [label], props, name, "ONLINE"),
                  "backing index mismatch")
        owned.add(backing)
    for name, (label, props) in independent.items():
        row = ix.get(name, {})
        s.require(tuple(row.get(k) for k in ("type", "entityType", "labelsOrTypes", "properties", "owningConstraint", "state"))
                  == ("RANGE", "NODE", [label], props, None, "ONLINE"), "independent index mismatch")
    s.require(all(row["type"] == "LOOKUP" for name, row in ix.items() if name not in owned | independent.keys()),
              "unexpected index catalog")


def _target_check(tx, target):
    rows = tx.run("CALL db.info() YIELD id, name RETURN id, name").data()
    s.require(rows == [{"id": target.database_id, "name": target.database}], "database identity mismatch")
    info = tx.run("CALL dbms.components() YIELD versions, edition RETURN versions[0] AS version, edition").data()
    s.require(len(info) == 1 and info[0]["edition"] == "community"
              and info[0]["version"] == "5.26.34", "unexpected Neo4j version")
    _catalog(tx)


def _native(value):
    # Neo4j temporal values have to_native(); exact ms/timezone validated below.
    if hasattr(value, "to_native"):
        s.require(getattr(value, "nanosecond", 0) % 1_000_000 == 0, "sub-millisecond database time")
        value = value.to_native()
    if isinstance(value, dict):
        return {k: _native(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_native(v) for v in value]
    return value


def read_snapshot(tx):
    """Read all graph content (including foreign nodes/edges), not a filtered count."""
    nodes = [dict(row) for row in tx.run("MATCH (n) RETURN labels(n) AS labels, properties(n) AS props")]
    edges = [dict(row) for row in tx.run("MATCH (a)-[r]->(b) RETURN type(r) AS type, a.record_id AS record_id, "
                                        "b.entity_id AS entity_id, properties(r) AS props")]
    events, entities = [], []
    for row in nodes:
        row = _native(row)
        row["labels"] = sorted(row["labels"])
        p = row["props"]
        if "Event" in row["labels"]:
            s.validate_event(row["labels"], p)
            events.append(row)
        else:
            s.validate_entity(row["labels"], p)
            entities.append(row)
    edges = _native(edges)
    result = (tuple(sorted(events, key=lambda x: x["props"]["record_id"])),
              tuple(sorted(entities, key=lambda x: x["props"]["entity_id"])),
              tuple(sorted(edges, key=lambda x: x["props"]["rel_id"])))
    return ProjectionSnapshot(*result, _hash(result))


def _same(a, b):
    return a.fingerprint == b.fingerprint and _canonical((a.events, a.entities, a.relationships)) == _canonical((b.events, b.entities, b.relationships))


def _write(tx, snapshot):
    # Only allowlisted, static schema labels/types appear in Cypher; values are parameters.
    for label in s.EVENT_LABELS.values():
        rows = [{"id": x["props"]["record_id"], "props": x["props"]} for x in snapshot.events if label in x["labels"]]
        if rows:
            tx.run(f"UNWIND $rows AS row MERGE (n:Event {{record_id: row.id}}) SET n:{label} SET n = row.props", rows=rows).consume()
    for label in sorted(s.ENTITY_LABELS):
        rows = [{"id": x["props"]["entity_id"], "props": x["props"]} for x in snapshot.entities if label in x["labels"]]
        if rows:
            tx.run(f"UNWIND $rows AS row MERGE (n:Entity {{entity_id: row.id}}) SET n:{label} SET n = row.props", rows=rows).consume()
    for kind in sorted(s.RELATIONSHIP_TARGETS):
        rows = [x for x in snapshot.relationships if x["type"] == kind]
        if rows:
            tx.run("UNWIND $rows AS row MATCH (a:Event {record_id: row.record_id}) "
                   "MATCH (b:Entity {entity_id: row.entity_id}) "
                   f"MERGE (a)-[r:{kind} {{rel_id: row.props.rel_id}}]->(b) SET r = row.props", rows=rows).consume()


def project_snapshot(driver, items, engine, target):
    """Build a fresh snapshot and commit atomically on an exclusive test target.

    Never accepts a ResolutionPreview or a caller-constructed ProjectionSnapshot.
    No deletion/overwrite of a nonempty graph, no SQLite ACK, no sync activation.
    A driver exception (including uncertain commit) propagates; replay can verify
    an exact existing snapshot. Operator must ensure no concurrent other writer.
    """
    expected = build_snapshot(items, engine, target)

    def apply(tx):
        _target_check(tx, target)
        before = read_snapshot(tx)
        if before.events or before.entities or before.relationships:
            s.require(_same(before, expected), "existing graph differs; no mutation permitted")
            return "ALREADY_PROJECTED"
        _write(tx, expected)
        actual = read_snapshot(tx)
        s.require(_same(actual, expected), "post-write graph differs; rollback required")
        return "PROJECTED"

    with driver.session(database=target.database) as session:
        status = session.execute_write(apply)
    return status, expected
