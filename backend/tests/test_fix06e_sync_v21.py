"""Real SQLite journal and existing A-D code; transactional driver double."""

import sqlite3
from copy import deepcopy

import pytest
from test_fix06c_resolution_v21 import modify_identity
from test_fix06d_projection_v21 import DATA, Driver, Result, checked, target
from test_fix06d_projection_v21 import engine as projection_engine

from soc_graphrag.infrastructure.file_lock import (
    FileLockUnavailable,
    exclusive_file_lock,
)
from soc_graphrag.modules.knowledge_graph import projection_v21 as p
from soc_graphrag.modules.knowledge_graph import schema_v21 as s
from soc_graphrag.modules.knowledge_graph import synchronization_v21 as sync

engine = projection_engine

class SyncDriver(Driver):
    def __init__(self):
        super().__init__()
        self.lose_commit_reply = False
        self.fail_read = False

    def execute_read(self, fn):
        if self.fail_read:
            raise RuntimeError("read failed")
        return fn(self)

    def execute_write(self, fn):
        result = super().execute_write(fn)
        if self.lose_commit_reply:
            self.lose_commit_reply = False
            raise RuntimeError("commit reply lost")
        return result

    def run(self, query, **params):
        if query.startswith("MATCH (a:Event)-[r]->()"):
            self.edges = [x for x in self.edges if x["record_id"] not in params["ids"]]
            self.writes += 1
            return Result()
        if query.startswith("MATCH (n:Entity) WHERE"):
            used = {x["entity_id"] for x in self.edges}
            self.nodes = [x for x in self.nodes if x["props"].get("entity_id") not in set(params["ids"]) - used]
            self.writes += 1
            return Result()
        if query.startswith("UNWIND") and "MERGE (n:" in query:
            # D's double appends; support MERGE of an existing node in E.
            base = "record_id" if "MERGE (n:Event" in query else "entity_id"
            ids = {x["id"] for x in params["rows"]}
            self.nodes = [x for x in self.nodes if x["props"].get(base) not in ids]
        return super().run(query, **params)


@pytest.fixture
def setup(tmp_path, engine):
    d = SyncDriver()
    journal = tmp_path / "sync.sqlite3"
    service = sync.ReplaySynchronization(journal, d, engine, target(), initialize=True)
    return service, d, journal


def test_incremental_batches_and_exact_replay(setup, engine):
    service, d, _ = setup
    a = checked(engine, payload=DATA)
    b = modify_identity(checked(engine, payload=DATA), event_suffix="b")
    service.submit([a])
    assert not d.nodes and service.status()["pending"]["attempts"] == 0
    assert service.resume() == "PROJECTED"
    service.submit([b])
    assert service.resume() == "PROJECTED"
    assert p._same(p.read_snapshot(d), p.build_snapshot([a, b], engine, target()))
    assert len(d.nodes) == 5 and len(d.edges) == 6
    writes = d.writes
    service.submit([b, a])
    assert service.resume() == "ACK_RECOVERED" and d.writes == writes
    assert service.resume() == "IDLE"


def test_restart_before_graph_write(setup, engine):
    service, d, journal = setup
    service.submit([checked(engine, payload=DATA)])
    resumed = sync.ReplaySynchronization(journal, d, engine, target())
    assert resumed.resume() == "PROJECTED"
    assert resumed.status()["acknowledged_events"] == 1


def test_rollback_and_retry(setup, engine):
    service, d, _ = setup
    service.submit([checked(engine, payload=DATA)])
    d.fail_edges = True
    with pytest.raises(RuntimeError, match="injected"):
        service.resume()
    assert not d.nodes and not d.edges and service.status()["pending"]["attempts"] == 1
    d.fail_edges = False
    assert service.resume() == "PROJECTED"


def test_lost_commit_reply_recovery(setup, engine):
    service, d, journal = setup
    service.submit([checked(engine, payload=DATA)])
    d.lose_commit_reply = True
    with pytest.raises(RuntimeError, match="reply lost"):
        service.resume()
    assert service.status()["acknowledged_events"] == 0 and d.nodes
    writes = d.writes
    resumed = sync.ReplaySynchronization(journal, d, engine, target())
    assert resumed.resume() == "ACK_RECOVERED" and d.writes == writes
    assert resumed.status()["pending"] is None


def test_ack_failure(setup, engine):
    service, d, _ = setup
    service.submit([checked(engine, payload=DATA)])

    def fail():
        raise sqlite3.OperationalError("simulated ACK storage failure")

    with pytest.raises(sqlite3.OperationalError):
        service.resume(before_ack=fail)
    assert service.status()["acknowledged_events"] == 0
    writes = d.writes
    assert service.resume() == "ACK_RECOVERED" and d.writes == writes


def test_budget_persistent_and_no_write_after_exhausted(setup, engine):
    service, d, journal = setup
    service.submit([checked(engine, payload=DATA)])
    d.fail_edges = True
    for _ in range(5):
        service = sync.ReplaySynchronization(journal, d, engine, target())
        with pytest.raises(RuntimeError, match="injected"):
            service.resume()
    d.fail_edges = False
    writes = d.writes
    with pytest.raises(sync.RetryExhausted):
        service.resume()
    assert d.writes == writes and service.status()["pending"]["attempts"] == 5


def test_ack_after_final_attempt(setup, engine):
    service, d, _ = setup
    service.submit([checked(engine, payload=DATA)])
    d.fail_edges = True
    for _ in range(4):
        with pytest.raises(RuntimeError):
            service.resume()
    d.fail_edges = False
    d.lose_commit_reply = True
    with pytest.raises(RuntimeError):
        service.resume()
    assert service.status()["pending"]["attempts"] == 5
    writes = d.writes
    assert service.resume() == "ACK_RECOVERED" and d.writes == writes


def test_pending_blocks_new_batch(setup, engine):
    service, _, _ = setup
    a = checked(engine)
    service.submit([a])
    with pytest.raises(s.SchemaV21Error, match="resume pending"):
        service.submit([a])


def test_wrong_target_and_pin(setup, engine):
    service, d, journal = setup
    with pytest.raises(s.SchemaV21Error, match="pin mismatch"):
        sync.ReplaySynchronization(journal, d, engine, target(database_id="other"))
    service.submit([checked(engine)])
    d.identity["id"] = "other"
    with pytest.raises(s.SchemaV21Error, match="database identity"):
        service.resume()
    assert not d.nodes


def test_catalog_mismatch(setup, engine):
    service, d, _ = setup
    service.submit([checked(engine)])
    d.catalog_ok = False
    with pytest.raises(s.SchemaV21Error, match="catalog"):
        service.resume()
    assert not d.nodes


def test_graph_drift_blocks(setup, engine):
    service, d, _ = setup
    a = checked(engine, payload=DATA)
    service.submit([a])
    service.resume()
    service.submit([modify_identity(checked(engine, payload=DATA), event_suffix="b")])
    d.nodes[0]["props"]["projection_fingerprint"] = "b" * 64
    writes = d.writes
    with pytest.raises(sync.SyncConflict, match="both durable"):
        service.resume()
    assert d.writes == writes and service.status()["acknowledged_events"] == 1


def test_drift_idle(setup, engine):
    service, d, _ = setup
    service.submit([checked(engine)])
    service.resume()
    d.nodes.clear()
    with pytest.raises(sync.SyncConflict, match="drift"):
        service.resume()


def test_immutable_record_conflict(setup, engine):
    service, _, _ = setup
    service.submit([checked(engine, payload=DATA)])
    service.resume()
    for replace in (False, True):
        with pytest.raises(sync.SyncConflict, match="immutable"):
            service.submit([checked(engine, payload={"user":{"name":"other"}})], replace_existing=replace)


def test_stale_edge_reconciliation_internal(engine):
    # Controlled fixture of a previously acknowledged shape with stale edge.
    # No production policy migration is implied by this test.
    a = checked(engine, payload=DATA)
    b = modify_identity(checked(engine, payload=DATA), event_suffix="b")
    desired = p.build_snapshot([a, b], engine, target())
    old = deepcopy(desired)
    row = old.events[0]
    rid = row["props"]["record_id"]
    row["props"]["projection_fingerprint"] = "b" * 64
    removed = next(x for x in old.relationships if x["record_id"] == rid)
    before = sync._snapshot(old.events, old.entities, (x for x in old.relationships if x != removed))
    batch = p.build_snapshot([a] if str(a.handoff.event.event_id) == rid else [b], engine, target())
    with pytest.raises(sync.SyncConflict):
        sync._merge(before, batch)
    after = sync._merge(before, batch, replace_existing=True)
    assert p._same(after, desired)
    d = SyncDriver()
    p._write(d, before)
    sync._delta(d, before, after)
    assert p._same(p.read_snapshot(d), desired)


def test_lock(setup):
    service, _, _ = setup
    with exclusive_file_lock(service.lock), pytest.raises(FileLockUnavailable):
        service.status()


def test_journal_tamper(setup, engine):
    service, _, journal = setup
    service.submit([checked(engine)])
    with sqlite3.connect(journal) as db:
        db.execute("UPDATE intents SET after_digest=?", ("b" * 64,))
    with pytest.raises(s.SchemaV21Error, match="integrity"):
        service.resume()


def test_initialization_guard(tmp_path, engine):
    d = SyncDriver()
    with pytest.raises(s.SchemaV21Error, match="initialization"):
        sync.ReplaySynchronization(tmp_path / "x.sqlite3", d, engine, target())
    p.project_snapshot(d, [checked(engine)], engine, target())
    with pytest.raises(s.SchemaV21Error, match="empty target"):
        sync.ReplaySynchronization(tmp_path / "x.sqlite3", d, engine, target(), initialize=True)


def test_batch_limit(setup, engine):
    service, _, _ = setup
    for items in ([], [checked(engine)] * 51):
        with pytest.raises(s.SchemaV21Error, match="batch"):
            service.submit(items)


def test_reader_sweep_late_event(setup, engine):
    from types import SimpleNamespace

    service, d, _ = setup
    a = checked(engine, payload=DATA)
    b = modify_identity(checked(engine, payload=DATA), event_suffix="b")
    ordered = sorted((a, b), key=lambda x: str(x.handoff.event.event_id))

    class Reader:
        rows = [ordered[-1]]

        def read_graph_events(self, env, *, limit, after_event_id):
            assert str(env) == service.target.environment_id and limit == 50
            return SimpleNamespace(items=self.rows, next_after_event_id=None)

    reader = Reader()
    assert sync.synchronize_reader(reader, service)["scanned_events"] == 1
    reader.rows = ordered
    assert sync.synchronize_reader(reader, service)["scanned_events"] == 2
    assert p._same(p.read_snapshot(d), p.build_snapshot(ordered, engine, target()))


def test_pin_changed_engine(setup, engine):
    service, d, journal = setup
    modified = deepcopy(engine)
    modified.configs[3002][0]["version"] = "changed"
    with pytest.raises(s.SchemaV21Error, match="pin mismatch"):
        sync.ReplaySynchronization(journal, d, modified, target())


def test_recovery_on_readback_failure(setup, engine):
    service, d, _ = setup
    service.submit([checked(engine, payload=DATA)])
    d.fail_read = True
    with pytest.raises(RuntimeError, match="read failed"):
        service.resume()
    assert d.nodes and service.status()["pending"] is not None
    d.fail_read = False
    writes = d.writes
    assert service.resume() == "ACK_RECOVERED" and d.writes == writes
