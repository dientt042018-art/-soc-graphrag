"""Live DS.02 synchronization probe; dedicated disposable Neo4j and SQLite only."""

import json
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

from fix06b_mapping_verification import correlation_view
from fix06c_resolution_verification import graph_statistics
from fix06d_projection_verification import collect, read
from kg08r4_correlation import MAPPINGS, Event, evaluate, load_references, predict
from soc_graphrag.modules.knowledge_graph import mapping_v21 as m
from soc_graphrag.modules.knowledge_graph import projection_v21 as p
from soc_graphrag.modules.knowledge_graph import synchronization_v21 as sync
from soc_graphrag.modules.knowledge_graph.schema_v21 import SchemaV21Error
from soc_graphrag.modules.source_registry.scope import load_scope_plan


class ProbeError(RuntimeError):
    """Deliberate fault at a known transaction boundary."""


class FaultDriver:
    """Delegate to real driver, inject one exception before or after commit."""

    def __init__(self, driver, phase):
        self.driver = driver
        self.phase = phase

    @contextmanager
    def session(self, **kwargs):
        with self.driver.session(**kwargs) as actual:
            outer = self

            class Session:
                def execute_read(self, fn):
                    return actual.execute_read(fn)

                def execute_write(self, fn):
                    def callback(tx):
                        result = fn(tx)
                        if outer.phase == "before_commit":
                            raise ProbeError("deliberate rollback before commit")
                        return result

                    result = actual.execute_write(callback)
                    if outer.phase == "after_commit":
                        raise ProbeError("deliberate lost commit acknowledgement")
                    return result

            yield Session()


def check(condition, message):
    if not condition:
        raise ValueError(message)


def hard_kill_recovery(root, journal, connection, target, driver, expected, open_sync):
    uri, (user, _) = connection
    marker = journal.with_suffix('.before-ack')
    check(not marker.exists(), 'hard-kill marker must be fresh')
    child_code = """
import json, os, sys
from pathlib import Path
from threading import Event
from neo4j import GraphDatabase
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.projection_v21 import IsolatedReplayTarget
from soc_graphrag.modules.knowledge_graph.synchronization_v21 import ReplaySynchronization

root, journal, marker, uri, user, pin, phase = sys.argv[1:]
root = Path(root)
engine = GraphMappingEngine(root / 'resources/graph_mappings', root / 'resources/ocsf/ocsf-1.7.0.compiled.json')
target = IsolatedReplayTarget(**json.loads(pin))
with GraphDatabase.driver(uri, auth=(user, os.environ['SOC_FIX06E_TEST_PASSWORD'])) as driver:
    service = ReplaySynchronization(Path(journal), driver, engine, target)
    def ready_to_kill():
        Path(marker).touch(exist_ok=False)
        Event().wait()
    print(service.resume(before_ack=ready_to_kill if phase == 'kill' else None), flush=True)
"""
    command = [sys.executable, '-B', '-c', child_code, str(root), str(journal), str(marker),
               uri, user, json.dumps(asdict(target))]
    with subprocess.Popen([*command, 'kill'], stdin=subprocess.DEVNULL) as child:
        try:
            deadline = time.monotonic() + 90
            while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            check(marker.exists() and child.poll() is None, 'child did not reach live before-ACK boundary')
            check(p._same(read(driver, target), expected), 'hard-kill target did not commit the expected batch')
        finally:
            if child.poll() is None:
                child.kill()
            child_exit = child.wait(timeout=10)
    pending = open_sync().status()['pending']
    check(child_exit != 0 and pending is not None and pending['attempts'] == 1,
          'hard-kill did not preserve one durable pending attempt')
    result = subprocess.run([*command, 'resume'], check=True, capture_output=True, text=True, timeout=90)
    check(result.stdout.strip() == 'ACK_RECOVERED' and p._same(read(driver, target), expected),
          'new process failed readback-only ACK recovery')
    return {'method': 'parent process kill', 'child_pid': child.pid, 'child_exit_code': child_exit,
            'pending_attempts_after_kill': pending['attempts'], 'fresh_process_outcome': result.stdout.strip()}


def verify_sync(reader, environment_id, dataset, output, *, repo_root, driver, target, journal,
                subprocess_connection=None):
    """Use actual checked handoffs; does not modify normalized SQLite or v1.

    Must start on an empty dedicated target with accepted v2.1 catalog. Journal
    path must be new and inside the caller's temporary verification directory.
    Do not run D's full-snapshot writer on this same target first.
    """
    root = Path(repo_root)
    journal = Path(journal)
    check(not journal.exists(), "new isolated journal required")
    check(isinstance(target, p.IsolatedReplayTarget) and target.environment_id == str(environment_id),
          "explicit isolated target required")
    engine = m.GraphMappingEngine(root / "resources/graph_mappings", root / "resources/ocsf/ocsf-1.7.0.compiled.json")
    items, records = collect(reader, environment_id, dataset, target)
    items = sorted(items, key=lambda x: str(x.handoff.event.event_id))
    expected = p.build_snapshot(items, engine, target)
    check((len(expected.events), len(expected.entities), len(expected.relationships)) == (266, 66, 437),
          "FIX.06D baseline differs")

    def open_sync(selected_driver=driver, *, initialize=False):
        return sync.ReplaySynchronization(journal, selected_driver, engine, target, initialize=initialize)

    service = open_sync(initialize=True)
    batches = [items[i:i + sync.MAX_BATCH] for i in range(0, len(items), sync.MAX_BATCH)]
    completed, faults, count = [], {}, 0
    try:
        sync.ReplaySynchronization(journal, driver, engine, replace(target, database_id=target.database_id + '-wrong'))
    except SchemaV21Error as exc:
        check(str(exc) == 'journal compatibility/target pin mismatch', 'unexpected Journal pin rejection')
        pin_rejection = str(exc)
    else:
        raise ValueError('wrong target reused an existing Journal')
    for index, batch in enumerate(batches):
        before = read(driver, target)
        service.submit(batch)
        check(service.status()["pending"]["attempts"] == 0, "intent not durable before graph write")
        check(p._same(before, read(driver, target)), "submit wrote graph")
        # Reopen from disk even on ordinary batches, not a cached in-memory plan.
        service = open_sync()
        if index in (0, 1, 2):
            phase = {0: "before_commit", 1: "after_commit", 2: "before_ack"}[index]
            fault = open_sync(FaultDriver(driver, phase)) if index != 2 else service

            def fail_ack():
                raise ProbeError("deliberate ACK failure")

            try:
                fault.resume(before_ack=fail_ack if index == 2 else None)
            except ProbeError:
                pass
            else:
                raise ValueError("fault did not propagate")
            pending = open_sync().status()
            check(pending["pending"] is not None and pending["acknowledged_events"] == count,
                  "fault lost durable pending intent or ACKed early")
            actual = read(driver, target)
            if index == 0:
                check(p._same(actual, before), "rollback left partial data")
            else:
                check(len(actual.events) == count + len(batch), "commit not visible after injected loss")
            if index == 1:
                props = actual.events[0]['props']
                key, original = props['record_id'], props['projection_fingerprint']
                drift = '0' * 64 if original != '0' * 64 else '1' * 64
                query = 'MATCH (e:Event {record_id: $key}) SET e.projection_fingerprint = $value RETURN count(e) AS n'
                with driver.session(database=target.database) as session:
                    check(session.run(query, key=key, value=drift).single()['n'] == 1, 'drift probe did not update one Event')
                    try:
                        try:
                            open_sync().resume()
                        except sync.SyncConflict as exc:
                            check(open_sync().status()['acknowledged_events'] == count
                                  and open_sync().status()['pending'] is not None, 'drift ACKed an intent')
                            faults['fingerprint_drift'] = {'rejection': str(exc), 'pending_preserved': True}
                        else:
                            raise ValueError('fingerprint drift accepted')
                    finally:
                        check(session.run(query, key=key, value=original).single()['n'] == 1, 'drift probe restore failed')
                check(p._same(read(driver, target), actual), 'drift probe changed restored graph')
            service = open_sync()
            outcome = service.resume()
            check(outcome == ("PROJECTED" if index == 0 else "ACK_RECOVERED"), "recovery outcome differs")
            faults[phase] = {"pending_preserved": True, "recovery": outcome,
                             "before_ack_events": count, "attempts_before_resume": pending["pending"]["attempts"]}
        elif index == 3 and subprocess_connection is not None:
            prefix = p.build_snapshot(items[:count + len(batch)], engine, target)
            faults['hard_kill_after_commit'] = hard_kill_recovery(
                root, journal, subprocess_connection, target, driver, prefix, open_sync,
            )
            service = open_sync()
            outcome = 'ACK_RECOVERED'
        else:
            outcome = service.resume()
            check(outcome == "PROJECTED", "incremental batch did not project")
        count += len(batch)
        actual = read(driver, target)
        prefix = p.build_snapshot(items[:count], engine, target)
        check(p._same(actual, prefix), "batch exact readback differs")
        check(service.status()["acknowledged_events"] == count and service.status()["pending"] is None,
              "ACK not persisted")
        completed.append({"batch": index + 1, "events": count, "entities": len(actual.entities),
                          "relationships": len(actual.relationships), "outcome": outcome,
                          "fingerprint": actual.fingerprint})

    for batch in reversed(batches):
        service.submit(reversed(batch))
        check(service.resume() == "ACK_RECOVERED", "replay unexpectedly wrote graph")
    check(service.resume() == "IDLE", "idle recovery differs")
    sweep = sync.synchronize_reader(reader, service)
    check(sweep["scanned_events"] == 266 and sweep["batch_outcomes"] == ["ACK_RECOVERED"] * len(batches),
          "reader sweep replay differs")
    actual = read(driver, target)
    check(p._same(actual, expected), "final snapshot differs from D")
    with closing(sqlite3.connect(journal)) as db:
        check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "journal integrity failed")
        check(db.execute("SELECT count(*) FROM intents WHERE status='ACKED'").fetchone()[0] == 3 * len(batches),
              "journal ACK count differs")
        check(db.execute("SELECT count(*) FROM intents WHERE status='PENDING'").fetchone()[0] == 0,
              "journal still has a pending intent")
    prior = json.loads((root / 'docs/fix06d_projection_readback_audit.json').read_text(encoding='utf-8'))
    props = {x["props"]["record_id"]: x["props"] for x in actual.events}
    entities = {x["props"]["entity_id"]: SimpleNamespace(properties=x["props"]) for x in actual.entities}
    edges = {x["props"]["rel_id"]: SimpleNamespace(relationship_type=x["type"], record_id=x["record_id"],
                                                     entity_id=x["entity_id"], properties=x["props"])
             for x in actual.relationships}
    raw_views, graph_views, sources, producers = [], [], {}, {}
    producers_by_source = {a.source_id: a.producer for a in load_scope_plan(
        root / 'resources/source_registry/development-ds02-scopes.json').assignments}
    lineage = {}
    for rid, item in records.items():
        e, scope = item.handoff.event, item.scope
        eid = str(e.event_id)
        event = props[eid]
        sources[eid], producers[eid] = event["source_id"], producers_by_source[e.source_id]
        refs = [json.loads(ref.reference_json) for ref in item.handoff.raw_references]
        check([[ref['raw_record_id'], ref['sha256']] for ref in refs]
              == [json.loads(pin) for pin in event['raw_reference_pins']]
              == [[str(proof.raw_record_id), proof.payload_sha256] for proof in scope.evidence],
              'archived raw reference provenance differs')
        check(event['scope_provenance_sha256'] == scope.provenance_sha256 == target.provenance_sha256,
              'archived scope provenance differs')
        lineage[eid] = event['normalized_lineage_sha256']
        raw_views.append(Event(rid, eid, str(e.environment_id), MAPPINGS[e.mapping_ref.mapping_id][0],
                               json.loads(e.payload_json), scope.status, scope.sensor_scope, scope.host_scope,
                               scope.account_observation_scope))
        graph_views.append(Event(rid, eid, event["environment_id"], MAPPINGS[event["mapping_id"]][0],
                                 correlation_view(SimpleNamespace(event_properties=event)), event["scope_status"],
                                 event.get("sensor_scope"), event.get("host_scope"), event.get("account_observation_scope")))
    a, b = predict(raw_views), predict(graph_views)
    check(a == b and sum(map(len, b.values())) == 3294, "correlation parity differs")
    rules = evaluate(b, load_references(dataset, set(records)))
    check(rules["EC.01"]["status"] == rules["EC.02"]["status"] == "PASS_MS"
          and len(rules["EC.03-O"]["recovered"]) == 6 and not rules["EC.03-O"]["additional"], "rule baseline differs")
    stats = graph_statistics(set(props), entities, edges, sources, producers)
    check(stats == prior['graph_statistics'] and sorted(entities) == prior['entity_ids']
          and sorted(edges) == prior['relationship_ids']
          and {rid: str(item.handoff.event.event_id) for rid, item in records.items()} == prior['event_ids'],
          'exact graph identity sets or topology differ from FIX.06D')
    check(json.dumps(rules, sort_keys=True) == json.dumps(prior['correlation'], sort_keys=True),
          'exact correlation reference outcomes differ from FIX.06D')
    unchanged_lineage = {eid for eid in lineage if lineage[eid] == prior['event_lineage_sha256'][eid]}
    check(all(props[eid]['projection_fingerprint'] == prior['event_fingerprints'][eid] for eid in unchanged_lineage),
          'fingerprint changed for identical archived lineage')
    check((stats["events_without_edges"], stats["weak_components"], stats["largest_component_nodes"],
           stats["shared_entities"], stats["multi_producer_entities"]) == (9, 31, 84, 54, 4), "component baseline differs")
    result = {"milestone": "FIX.06E", "status": "PASS", "mode": "bounded isolated DS.02",
              "database_id": target.database_id, "sync_version": sync.SYNC_VERSION,
              "batches": completed, "fault_probes": faults, "journal_status": service.status(),
              "journal_integrity": "PASS", "replay_batches": len(batches), "reader_sweep": sweep, "exact_readback": True,
              "graph_statistics": stats, "correlation_pair_parity": 3294, "correlation": rules,
              "class_counts": dict(Counter(x["class_uid"] for x in props.values())),
              "event_ids": {rid: str(item.handoff.event.event_id) for rid, item in records.items()},
              "entity_ids": sorted(entities), "relationship_ids": sorted(edges),
              "event_fingerprints": {eid: value["projection_fingerprint"] for eid, value in props.items()},
              "event_lineage_sha256": lineage, "snapshot_fingerprint": actual.fingerprint,
              "identical_lineage_events_vs_fix06d": len(unchanged_lineage), "target_pin_rejection": pin_rejection,
              "production_activation": False, "v1_ack": False}
    Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
