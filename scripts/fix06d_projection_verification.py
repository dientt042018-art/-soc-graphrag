"""FIX.06D live acceptance. Call inside current scoped FIX.05E harness.

Requires an explicitly supplied, exclusive, empty Neo4j 5.26.34 Community
instance with the reviewed v2.1 DDL already installed. No default connections.
"""

import json
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from fix06b_mapping_verification import correlation_view
from fix06c_resolution_verification import graph_statistics
from kg08r4_correlation import MAPPINGS, Event, evaluate, load_references, predict
from soc_graphrag.modules.knowledge_graph import mapping_v21 as m
from soc_graphrag.modules.knowledge_graph import projection_v21 as p
from soc_graphrag.modules.knowledge_graph import schema_v21 as s
from soc_graphrag.modules.source_registry.scope import load_scope_plan

EXPECTED_CLASSES = {3002: 87, 4001: 52, 4002: 96, 4003: 22, 2004: 9}
EXPECTED_ENTITIES = {"Account": 16, "IPAddress": 33, "Domain": 12, "Device": 5}
EXPECTED_EDGES = {"HAS_ACCOUNT": 87, "SOURCE_IP": 211, "DESTINATION_IP": 75,
                  "TARGET_DOMAIN": 9, "OBSERVED_ON": 29, "QUERIES_DOMAIN": 15,
                  "DNS_ANSWER_DOMAIN": 2, "DNS_ANSWER_IP": 9}


class RollbackProbe(Exception):
    """Intentional rollback only; other exceptions must propagate."""


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read(driver, target):
    def query(tx):
        p._target_check(tx, target)
        return p.read_snapshot(tx)

    with driver.session(database=target.database) as session:
        return session.execute_read(query)


def empty(snapshot):
    return not (snapshot.events or snapshot.entities or snapshot.relationships)


def collect(reader, environment_id, dataset, target):
    provenance = (Path(dataset) / "provenance.jsonl").read_bytes()
    check(sha256(provenance).hexdigest() == target.provenance_sha256, "provenance pin mismatch")
    known = {json.loads(line)["record_id"] for line in provenance.splitlines()}
    check(len(known) == 266, "expected DS.02 Development provenance")
    cursor, cursors, records, event_ids, items = None, set(), {}, set(), []
    while True:
        page = reader.read_graph_events(environment_id, limit=50, after_event_id=cursor)
        for item in page.items:
            e, scope = item.handoff.event, item.scope
            check(e.environment_id == environment_id and scope.status == "VERIFIED_REPLAY_SCOPE"
                  and len(scope.evidence) == 1 and len(scope.evidence[0].dataset_record_ids) == 1,
                  "expected checked unambiguous DS.02 item")
            rid = scope.evidence[0].dataset_record_ids[0]
            check(rid in known and rid not in records and str(e.event_id) not in event_ids, "duplicate/unknown record")
            records[rid] = item
            event_ids.add(str(e.event_id))
            items.append(item)
        cursor = page.next_after_event_id
        if cursor is None:
            break
        check(cursor not in cursors and bool(page.items), "invalid cursor")
        cursors.add(cursor)
    check(set(records) == known, "incomplete dataset coverage")
    return items, records


def verify_projection(reader, environment_id, dataset, output, *, repo_root, driver, target):
    """Actual Neo4j writes; caller must provision and isolate the test instance.

    The function does not provision DDL, delete data, or acknowledge SQLite jobs.
    The initial rollback probe must leave the graph empty. After a successful
    commit the caller owns the disposable graph and should clean it up separately.
    """
    check(isinstance(target, p.IsolatedReplayTarget) and target.environment_id == str(environment_id),
          "explicit target required")
    root = Path(repo_root)
    engine = m.GraphMappingEngine(root / "resources/graph_mappings", root / "resources/ocsf/ocsf-1.7.0.compiled.json")
    items, records = collect(reader, environment_id, dataset, target)
    expected = p.build_snapshot(items, engine, target)
    check(Counter(x["props"]["class_uid"] for x in expected.events) == EXPECTED_CLASSES, "class baseline differs")
    check(Counter(x["props"]["entity_type"] for x in expected.entities) == EXPECTED_ENTITIES, "entity baseline differs")
    check(Counter(x["type"] for x in expected.relationships) == EXPECTED_EDGES, "edge baseline differs")
    check(empty(read(driver, target)), "acceptance requires initially empty dedicated target")

    def rollback(tx):
        p._target_check(tx, target)
        check(empty(p.read_snapshot(tx)), "rollback target not empty")
        p._write(tx, expected)
        check(p._same(p.read_snapshot(tx), expected), "rollback probe did not write exact snapshot")
        raise RollbackProbe("deliberate transaction rollback")

    try:
        with driver.session(database=target.database) as session:
            session.execute_write(rollback)
    except RollbackProbe:
        pass
    else:
        raise ValueError("rollback probe did not raise")
    check(empty(read(driver, target)), "rollback left graph data")
    status, written = p.project_snapshot(driver, items, engine, target)
    actual = read(driver, target)
    check(status == "PROJECTED" and p._same(actual, expected) and p._same(written, expected), "first projection differs")
    replay_status, _ = p.project_snapshot(driver, reversed(items), engine, target)
    check(replay_status == "ALREADY_PROJECTED" and p._same(read(driver, target), actual), "replay not idempotent")

    rejections = {}
    for label, bad_target, bad_items, message in (
        ("wrong_database_id", replace(target, database_id=target.database_id + "-wrong"), items, "database identity mismatch"),
        ("conflicting_snapshot", target, items[:-1], "existing graph differs; no mutation permitted"),
    ):
        try:
            p.project_snapshot(driver, bad_items, engine, bad_target)
        except s.SchemaV21Error as exc:
            check(str(exc) == message, f"unexpected rejection for {label}: {exc}")
            rejections[label] = str(exc)
        else:
            raise ValueError("wrong DB or conflicting snapshot accepted")
        check(p._same(read(driver, target), actual), "rejection modified graph")

    persisted = {row["props"]["record_id"]: row["props"] for row in actual.events}
    entities = {row["props"]["entity_id"]: SimpleNamespace(properties=row["props"]) for row in actual.entities}
    edges = {row["props"]["rel_id"]: SimpleNamespace(relationship_type=row["type"], record_id=row["record_id"],
                                                    entity_id=row["entity_id"], properties=row["props"])
             for row in actual.relationships}
    check(len(persisted) == len(actual.events) and len(entities) == len(actual.entities)
          and len(edges) == len(actual.relationships), "duplicate ID readback")
    accepted = json.loads((root / "docs/fix06c_resolution_preview_audit.json").read_text(encoding="utf-8"))
    accepted_events = {row["record_id"]: row for row in accepted["details"]}
    check(persisted.keys() == {row["event_id"] for row in accepted_events.values()}
          and {key: entity.properties for key, entity in entities.items()}
          == {row["entity_id"]: row for row in accepted["entities"]}, "FIX.06C Event IDs or Entity properties changed")
    check(edges.keys() == {d["rel_id"] for row in accepted_events.values() for d in row["decisions"] if d["rel_id"]},
          "FIX.06C relationship IDs changed")
    for edge in edges.values():
        s.validate_relationship(edge.relationship_type, persisted[edge.record_id],
                                entities[edge.entity_id].properties, edge.properties)
    raw_views, graph_views, sources, producers = [], [], {}, {}
    states, fallback = Counter(), Counter()
    producers_by_source = {a.source_id: a.producer for a in load_scope_plan(
        root / "resources/source_registry/development-ds02-scopes.json").assignments}
    lineage = {}
    for rid, item in records.items():
        e, scope = item.handoff.event, item.scope
        eid = str(e.event_id)
        props = persisted[eid]
        payload = json.loads(e.payload_json)
        sources[eid], producers[eid] = props["source_id"], producers_by_source[e.source_id]
        # Reconstruct correlation only from graph properties, including graph scope.
        raw_views.append(Event(rid, eid, str(e.environment_id), MAPPINGS[e.mapping_ref.mapping_id][0], payload,
                               scope.status, scope.sensor_scope, scope.host_scope, scope.account_observation_scope))
        graph_views.append(Event(rid, eid, props["environment_id"], MAPPINGS[props["mapping_id"]][0],
                                 correlation_view(SimpleNamespace(event_properties=props)), props["scope_status"],
                                 props.get("sensor_scope"), props.get("host_scope"), props.get("account_observation_scope")))
        check(props["payload_sha256"] == e.payload_sha256 and props["projection_version"] == p.PROJECTION_VERSION,
              "lineage/projection changed")
        refs = [json.loads(ref.reference_json) for ref in item.handoff.raw_references]
        expected_pins = [[str(proof.raw_record_id), proof.payload_sha256] for proof in scope.evidence]
        check([[ref["raw_record_id"], ref["sha256"]] for ref in refs]
              == [json.loads(pin) for pin in props["raw_reference_pins"]] == expected_pins,
              "ordered archived raw references changed")
        check(props["scope_provenance_sha256"] == scope.provenance_sha256 == target.provenance_sha256
              and props["source_id"] == str(e.source_id) and props["environment_id"] == str(e.environment_id)
              and props["scope_status"] == scope.status
              and all(props.get(key) == getattr(scope, key) for key in s.REPLAY_FIELDS), "archived scope changed")
        lineage[eid] = props["normalized_lineage_sha256"]
        prior = accepted_events[rid]
        check(prior["event_id"] == eid, "FIX.06C record-to-Event link changed")
        prior_decisions = {(d["relationship_type"], d["field_path"]): d for d in prior["decisions"]}
        for obs in json.loads(props["observations_json"]):
            check(obs["identity_status"] != "PENDING_RESOLUTION", "pending status leaked to graph")
            if "extraction_status" not in obs:
                continue
            d = prior_decisions.pop((obs["role"], obs["field_path"]), None)
            check(d is not None and (obs["identity_status"], obs["reason"], obs["observed_value"], obs["qualifiers"],
                                    obs.get("entity_id"), obs.get("rel_id"))
                  == (d["status"], d["reason"], d["observed_value"], d["qualifiers"], d["entity_id"], d["rel_id"]),
                  "FIX.06C occurrence or qualifiers changed")
            states[obs["identity_status"]] += 1
            check(m.get(payload, obs["field_path"]) == obs["observed_value"], "occurrence trace mismatch")
            if obs["identity_status"] == "FALLBACK_ONLY":
                check("entity_id" not in obs and "rel_id" not in obs, "fallback acquired ID")
                fallback[obs["reason"]] += 1
            else:
                edge = edges[obs["rel_id"]]
                check(edge.record_id == eid and edge.entity_id == obs["entity_id"]
                      and edge.properties["field_path"] == obs["field_path"], "occurrence edge mismatch")
        check(not prior_decisions, "FIX.06C occurrence missing from Neo4j")
    check(states == {"RESOLVED_OBSERVED_LABEL": 437, "FALLBACK_ONLY": 24}, "occurrence baseline differs")
    check(fallback == {"SPECIAL_IP_SCOPE_REQUIRED": 17, "invalid DNS name for candidate": 7}, "fallback baseline differs")
    stats = graph_statistics(set(persisted), entities, edges, sources, producers)
    check((stats["events_without_edges"], stats["weak_components"], stats["largest_component_nodes"],
           stats["shared_entities"], stats["multi_source_id_entities"], stats["multi_producer_entities"])
          == (9, 31, 84, 54, 4, 4), "graph structure differs from accepted C")
    raw_predictions, graph_predictions = predict(raw_views), predict(graph_views)
    check(raw_predictions == graph_predictions and sum(map(len, graph_predictions.values())) == 3294,
          "stored graph correlation parity differs")
    rules = evaluate(graph_predictions, load_references(dataset, set(records)))
    # evaluate() returns record pairs as tuples. Accepted JSON stores them as arrays.
    check(json.dumps(rules, sort_keys=True) == json.dumps(accepted["correlation"], sort_keys=True),
          "FIX.06C exact correlation result changed")
    check(rules["EC.01"]["status"] == rules["EC.02"]["status"] == "PASS_MS"
          and len(rules["EC.03-O"]["recovered"]) == 6 and not rules["EC.03-O"]["additional"], "correlation baseline differs")
    result = {"milestone": "FIX.06D", "status": "PASS", "database_id": target.database_id,
              "projection_version": p.PROJECTION_VERSION, "snapshot_fingerprint": actual.fingerprint,
              "first_write": status, "replay": replay_status, "rollback": "PASS", "wrong_db_and_conflict": "PASS",
              "graph_statistics": stats, "occurrence_states": dict(states), "fallback": dict(fallback),
              "exact_readback": True, "correlation_pair_parity": 3294, "correlation": rules,
              "event_ids": {rid: str(item.handoff.event.event_id) for rid, item in records.items()},
              "entity_ids": sorted(entities), "relationship_ids": sorted(edges),
              "event_fingerprints": {eid: props["projection_fingerprint"] for eid, props in persisted.items()},
              "event_lineage_sha256": lineage, "archived_references_and_scope_verified": len(lineage),
              "fix06c_event_entity_and_occurrence_match": True, "target_rejections": rejections,
              "scope": "isolated DS.02 replay", "production_activation": False, "sqlite_ack": False}
    Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
