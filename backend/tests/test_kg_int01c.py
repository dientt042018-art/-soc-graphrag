"""Real SQLite/job transitions + pinned v2.1 code; transactional graph double.

Fixtures are synthetic normalized events, not Toolkit or live Cypher tests.
"""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from threading import Event
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from neo4j.exceptions import ServiceUnavailable
from test_fix06d_projection_v21 import DATA, Driver, Result
from test_fix06d_projection_v21 import engine as projection_engine
from test_kg08r3_scope_handoff import _archive
from test_kg08r3_scope_handoff import case as replay_case

from soc_graphrag.cdm_core.contracts import MappingReference
from soc_graphrag.modules.knowledge_graph import projection_v21 as p
from soc_graphrag.modules.knowledge_graph import runtime_sync_v21 as c
from soc_graphrag.modules.knowledge_graph import schema_v21 as s
from soc_graphrag.modules.knowledge_graph.runtime_retrieval_v21 import (
    RuntimeEvidenceReader,
)
from soc_graphrag.modules.knowledge_graph.synchronization import target as t
from soc_graphrag.modules.knowledge_graph.synchronization.models import (
    JobStatus,
    SyncBlocked,
    SyncStorageError,
    TargetMismatch,
)
from soc_graphrag.modules.normalized_storage.models import (
    NormalizedEvent,
    NormalizedRawReference,
)
from soc_graphrag.modules.normalized_storage.repository import NormalizedEventRepository

engine = projection_engine
case = replay_case

class Rows(Result):
    def single(self, strict=False):
        if strict and len(self.rows) != 1:
            raise AssertionError("expected one row")
        return self.data()[0] if self.rows else None


class RuntimeDriver(Driver):
    def __init__(self):
        super().__init__()
        self.lose_reply = False
        self.fail_transaction = False
        self.read_event_calls = 0
        self.write_transactions = 0

    def execute_read(self, fn):
        return fn(self)

    def execute_write(self, fn):
        result = super().execute_write(fn)
        self.write_transactions += 1
        if self.lose_reply:
            self.lose_reply = False
            raise ServiceUnavailable("fixture lost commit reply")
        return result

    def run(self, query, **params):
        if query.startswith("MATCH (n:GraphSyncTarget)-"):
            return Rows()
        if query.startswith("MATCH (n:GraphSyncTarget)"):
            return Rows({"labels": n["labels"], "binding": n["props"]}
                        for n in self.nodes if "GraphSyncTarget" in n["labels"])
        if query.startswith("MATCH (n) WHERE NOT n:GraphSyncTarget"):
            return Rows([{"present": 1}] if any("GraphSyncTarget" not in n["labels"] for n in self.nodes) else [])
        if query.startswith("MATCH (n) RETURN 1"):
            return Rows([{"present": 1}] if self.nodes else [])
        if query.startswith("CREATE (n:GraphSyncTarget)"):
            self.nodes.append({"labels": ["GraphSyncTarget"], "props": deepcopy(params["marker"])})
            self.writes += 1
            return Rows()
        if query.startswith("MATCH (n:Event {record_id:"):
            self.read_event_calls += 1
            return Rows(n for n in self.nodes if n["props"].get("record_id") == params["id"])
        if query.startswith("MATCH (n:Entity {entity_id:"):
            return Rows(n for n in self.nodes if n["props"].get("entity_id") == params["id"])
        if query.startswith("MATCH (a:Event {record_id:"):
            return Rows({"type": e["type"], "outgoing": True, "labels": n["labels"],
                         "entity": n["props"], "props": e["props"]}
                        for e in self.edges if e["record_id"] == params["id"]
                        for n in self.nodes if n["props"].get("entity_id") == e["entity_id"])
        if query.startswith("MATCH (e:Event {record_id:$id})-[r]"):
            return Rows({"type": e["type"], "props": e["props"], "entity_labels": n["labels"],
                         "entity_props": n["props"]}
                        for e in self.edges if e["record_id"] == params["id"]
                        for n in self.nodes if n["props"].get("entity_id") == e["entity_id"])
        if query.startswith("MATCH (e:Event {record_id:$id}) WHERE"):
            return Rows(n for n in self.nodes if n["props"].get("record_id") == params["id"]
                        and n["props"]["environment_id"] == params["env"])
        if query.startswith("MATCH (e:Event) RETURN e.record_id"):
            return Rows({"id": n["props"]["record_id"]} for n in self.nodes if "Event" in n["labels"])
        if query.startswith("MATCH (n) WHERE NOT n:Event"):
            return Rows(dict(n, eid=str(i), linked=any(e["entity_id"] == n["props"].get("entity_id") for e in self.edges))
                        for i, n in enumerate(self.nodes) if not ({"Event", "GraphSyncTarget"} & set(n["labels"])))
        if query.startswith("MATCH (a)-[r]->(b) WHERE"):
            return Rows()
        if query.startswith("MATCH (e:Event) WHERE"):
            rows = [n for n in self.nodes if "Event" in n["labels"] and n["props"]["environment_id"] == params["env"]]
            for key, field in (("source_id", "source_id"), ("class_uid", "class_uid"), ("source_event_type", "source_event_type")):
                if params.get(key) is not None:
                    rows = [n for n in rows if n["props"].get(field) == params[key]]
            if params.get("account") is not None:
                rows = [n for n in rows if params["account"] in n["props"].get("observed_account_labels", [])]
            rows.sort(key=lambda n: (n["props"].get("record_time_ms", 2**63-1), n["props"]["record_id"]))
            skip = params.get("skip", 0)
            return Rows(rows[skip:skip+params["take"]])
        if query.startswith("UNWIND"):
            if self.fail_transaction:
                raise ServiceUnavailable("fixture write failure")
            if "MERGE (n:" in query:
                field = "record_id" if "MERGE (n:Event" in query else "entity_id"
                ids = {row["id"] for row in params["rows"]}
                self.nodes = [n for n in self.nodes if n["props"].get(field) not in ids]
        result = super().run(query, **params)
        return Rows(result.data())


def store(db, context, raw, index, engine, *, mapping="linux_auth.ssh_login_accepted"):
    raw_id = _archive(db, context, raw, index)
    cid = s.SOURCE_TYPES[mapping][0]
    pin = engine.configs[cid][0]["source_mappings"][mapping]
    activity = pin["activities"][0]
    timestamp = 1642723200000
    payload = json.dumps({"class_uid": cid, "activity_id": activity, "type_uid": cid*100+activity,
                          "time": timestamp, **DATA})
    report = b'{"fixture":true}'
    rid = uuid5(NAMESPACE_URL, f"int01c-{index}")
    event = NormalizedEvent(
        event_id=rid, processing_run_id="int01c", processing_unit_id=str(index),
        environment_id=context.environment_id, source_id=context.source_id, class_uid=cid,
        event_time=timestamp, payload_json=payload, payload_sha256=sha256(payload.encode()).hexdigest(),
        mapping_ref=MappingReference(mapping_id=mapping, mapping_version=pin["version"],
            config_sha256=pin["digests"][0], config_format_version=1, schema_version="1.7.0",
            class_uid=cid, activity_id=activity, type_uid=cid*100+activity),
        schema_version="1.7.0", schema_compile_version=1, schema_sha256=engine.schema_sha256,
        transform_revisions=(), validation_report=report, validation_report_sha256=sha256(report).hexdigest(),
        validation_correlation_id="fixture", validation_status="VALID", toolkit_version="fixture",
        evidence_quality_status="NOT_ASSESSED", evidence_policy_id="technical-integrity", evidence_policy_version="1.0.0",
        decision_policy_version="2.0.0", graph_eligible=True, stored_at=datetime.now(UTC),
    )
    ref = NormalizedRawReference(raw_id, 0, json.dumps({
        "kind": "cdm.raw.record.v1", "raw_record_id": str(raw_id),
        "environment_id": str(context.environment_id), "source_id": str(context.source_id),
        "sha256": sha256(raw).hexdigest(), "adaptation_pointer": "",
    }))
    NormalizedEventRepository(db).store(event, (ref,))
    return rid


@pytest.fixture
def setup(case, engine, monkeypatch, tmp_path):  # noqa: F811
    db, _, _, plan, dataset, raws, before, contexts, _ = case
    monkeypatch.setattr(t, "_lock_directory", lambda: tmp_path / "locks")
    driver = RuntimeDriver()
    service = c.RuntimeSyncService(db, driver, "neo4j", "test-db", engine,
                                  replay_plan=plan, replay_dataset=dataset)
    return service, driver, uuid4(), plan, raws, before, contexts


def create(setup, *, initialize=True):
    service, _, tid, plan, *_ = setup
    return service.create_job(tid, plan.environment_id, initialize_target=initialize).job.job_id


def advance(service):
    service.state.clock = lambda: datetime.now(UTC) + timedelta(minutes=2)


def test_mixed_scope_incremental_job_and_empty_replay(setup, engine):
    service, driver, tid, plan, raws, before, contexts = setup
    a = store(service.state.database, contexts[0], raws[0], 1, engine)
    b = store(service.state.database, before, raws[0], 2, engine)
    job = create(setup)
    late = store(service.state.database, before, raws[0], 3, engine)
    assert service.run_job(job, Event()).counts == {"PROJECTED": 2}
    assert len(driver.nodes) == 6 and len(driver.edges) == 3  # marker + 2 Event + 3 Entity
    result = service.verify_target(tid)
    assert result.confirmed == result.present == 2 and not result.findings
    q = RuntimeEvidenceReader(service, tid, plan.environment_id)
    assert q.event(str(a))["relationships"] and not q.event(str(b))["relationships"]
    assert q.event(str(late)) is None
    second = create(setup, initialize=False)
    assert service.run_job(second, Event()).counts == {"PROJECTED": 1}
    writes = driver.writes
    third = create(setup, initialize=False)
    assert service.run_job(third, Event()).job.status == JobStatus.COMPLETED
    assert driver.writes == writes
    assert len(q.events(source_id=str(before.source_id), observed_account="jhall")["items"]) == 3


def test_real_scope_matches_accepted_entity_and_relationship_ids(setup, engine):
    service, _, _, plan, raws, _, contexts = setup
    rid = store(service.state.database, contexts[0], raws[0], 1, engine)
    item = service.scope_reader.read_graph_event(rid, plan.environment_id)
    replay_target = p.IsolatedReplayTarget("neo4j", "test-db", str(plan.environment_id), plan.provenance_sha256, True)
    old = p.build_snapshot([item], engine, replay_target)
    new = c.prepare_record(item, engine, service.artifacts).snapshot
    assert new.entities == old.entities and new.relationships == old.relationships
    assert new.events[0]["props"]["projection_version"] == c.VERSION
    assert new.fingerprint != old.fingerprint


def test_commit_reply_lost_recovers_same_record_without_writing(setup, engine):
    service, driver, tid, plan, raws, _, contexts = setup
    store(service.state.database, contexts[0], raws[0], 1, engine)
    job = create(setup)
    driver.lose_reply = True
    first = service.run_job(job, Event())
    assert first.job.status == JobStatus.BLOCKED and first.counts == {"COMMIT_UNKNOWN": 1}
    assert len(driver.edges) == 3
    assert service.state.audit_rows(str(tid))[0] == ()
    writes = driver.writes
    advance(service)
    assert service.run_job(job, Event(), resume=True).counts == {"PROJECTED": 1}
    assert driver.writes == writes
    assert service.state.items(job)[0].outcome == "UNCHANGED"


def test_ack_failure_recovers_without_duplicate_write(setup, engine, monkeypatch):
    service, driver, _, _, raws, before, _ = setup
    store(service.state.database, before, raws[0], 1, engine)
    job = create(setup)
    real_ack = service.state.acknowledge
    def fail(*args, **kwargs):
        raise SyncStorageError("fixture")
    monkeypatch.setattr(service.state, "acknowledge", fail)
    assert service.run_job(job, Event()).counts == {"COMMIT_UNKNOWN": 1}
    writes = driver.writes
    monkeypatch.setattr(service.state, "acknowledge", real_ack)
    advance(service)
    assert service.run_job(job, Event(), resume=True).counts == {"PROJECTED": 1}
    assert driver.writes == writes


def test_rollback_then_resume(setup, engine):
    service, driver, _, _, raws, _, contexts = setup
    store(service.state.database, contexts[0], raws[0], 1, engine)
    job = create(setup)
    driver.fail_transaction = True
    assert service.run_job(job, Event()).counts == {"COMMIT_UNKNOWN": 1}
    assert len(driver.nodes) == 1 and not driver.edges
    driver.fail_transaction = False
    advance(service)
    assert service.run_job(job, Event(), resume=True).counts == {"PROJECTED": 1}


def test_graph_conflict_blocks_before_ack(setup, engine):
    service, driver, tid, _, raws, _, contexts = setup
    store(service.state.database, contexts[0], raws[0], 1, engine)
    job = create(setup)
    driver.lose_reply = True
    service.run_job(job, Event())
    driver.edges.pop()
    advance(service)
    assert service.run_job(job, Event(), resume=True).job.status == JobStatus.BLOCKED
    assert service.state.audit_rows(str(tid))[0] == ()


def test_missing_claim_proof_fails_one_event_not_others(setup, engine):
    service, driver, tid, _, raws, before, contexts = setup
    store(service.state.database, contexts[0], raws[1], 1, engine)  # wrong raw partition
    store(service.state.database, before, raws[0], 2, engine)
    job = create(setup)
    assert service.run_job(job, Event()).counts == {"FAILED": 1, "PROJECTED": 1}
    assert len(driver.nodes) == 2 and not driver.edges
    assert not service.verify_target(tid).findings


def test_wrong_id_and_legacy_marker_rejected(setup):
    service, driver, *_ = setup
    driver.identity["id"] = "other"
    with pytest.raises(TargetMismatch):
        create(setup)
    driver.identity["id"] = "test-db"
    driver.nodes.append({"labels": ["GraphSyncTarget"], "props": {"marker_version": 1}})
    with pytest.raises(TargetMismatch):
        create(setup)


def test_v1_marker_reader_rejects_v2(setup):
    service, driver, *_ = setup
    create(setup)
    # Existing v1 marker parser has a different Cypher return alias shape.
    with pytest.raises(TargetMismatch):
        t._marker(driver)
    assert service.target.inspect()[1] is not None


def test_pending_intent_blocks_retrieval(setup, engine):
    service, driver, tid, plan, raws, before, _ = setup
    store(service.state.database, before, raws[0], 1, engine)
    job = create(setup)
    driver.lose_reply = True
    service.run_job(job, Event())
    q = RuntimeEvidenceReader(service, tid, plan.environment_id)
    with pytest.raises(SyncBlocked):
        q.events()


def test_query_rejects_tampered_record(setup, engine):
    service, driver, tid, plan, raws, before, _ = setup
    rid = store(service.state.database, before, raws[0], 1, engine)
    job = create(setup)
    service.run_job(job, Event())
    n = next(n for n in driver.nodes if "Event" in n["labels"])
    n["props"]["observed_account_labels"] = ["tampered"]
    q = RuntimeEvidenceReader(service, tid, plan.environment_id)
    with pytest.raises(s.SchemaV21Error):
        q.event(str(rid))
    assert service.verify_target(tid).findings


def test_more_than_266_events_no_total_capacity_limit(setup, engine):
    service, driver, tid, plan, raws, before, _ = setup
    for index in range(1, 268):
        store(service.state.database, before, raws[0], index, engine)
    job = create(setup)
    assert service.run_job(job, Event()).counts == {"PROJECTED": 267}
    assert len(driver.nodes) == 268 and not driver.edges
    # Per-record write does not read whole graph or full snapshot.
    assert driver.read_event_calls == 3 * 267
    q = RuntimeEvidenceReader(service, tid, plan.environment_id)
    assert len(q.events(offset=265)["items"]) == 2


def test_process_exit_after_commit_and_before_ack(setup, engine, monkeypatch, tmp_path):
    service, driver, tid, plan, raws, before, _ = setup
    store(service.state.database, before, raws[0], 1, engine)
    job = create(setup)
    def exit_process(*args, **kwargs):
        raise SystemExit(99)
    monkeypatch.setattr(service.state, "acknowledge", exit_process)
    with pytest.raises(SystemExit):
        service.run_job(job, Event())
    assert service.state.summary(job).counts == {"PROJECTING": 1}
    writes = driver.writes
    # New service instance over the same durable SQLite and already committed graph.
    reopened = c.RuntimeSyncService(service.state.database, driver, "neo4j", "test-db", engine,
                                    replay_plan=plan, replay_dataset=tmp_path / "dataset")
    assert reopened.run_job(job, Event(), resume=True).counts == {"PROJECTED": 1}
    assert driver.writes == writes and not reopened.verify_target(tid).findings


def test_initialization_commit_reply_lost_recovers(setup):
    service, driver, tid, *_ = setup
    driver.lose_reply = True
    with pytest.raises(SyncStorageError):
        create(setup)
    with service.state.database.read_only() as conn:
        jid, = conn.execute("SELECT job_id FROM graph_sync_jobs").fetchone()
    from uuid import UUID
    job = UUID(jid)
    assert service.state.summary(job).job.initialization_pending
    assert service.run_job(job, Event(), resume=True).job.status == JobStatus.COMPLETED
    assert len(driver.nodes) == 1 and not service.verify_target(tid).findings


def test_policy_change_is_not_silent_rebind(setup, engine):
    service, driver, tid, plan, *_ = setup
    job = create(setup)
    service.run_job(job, Event())
    no_plan = c.RuntimeSyncService(service.state.database, driver, "neo4j", "test-db", engine)
    with pytest.raises(TargetMismatch):
        no_plan.create_job(tid, plan.environment_id)
    with pytest.raises(SyncBlocked):
        no_plan.run_job(job, Event(), resume=True)


def test_retry_exhaustion_does_not_write_again(setup, engine):
    service, driver, _, _, raws, before, _ = setup
    store(service.state.database, before, raws[0], 1, engine)
    job = create(setup)
    driver.fail_transaction = True
    now = datetime.now(UTC)
    for attempt in range(6):
        service.state.clock = lambda attempt=attempt: now + timedelta(minutes=2*attempt)
        summary = service.run_job(job, Event(), resume=attempt > 0)
        assert summary.counts == {"COMMIT_UNKNOWN": 1}
    item = service.state.items(job)[0]
    assert item.retry_count == 5 and item.error_code == "COMMIT_RETRY_EXHAUSTED"
    driver.fail_transaction = False
    transactions = driver.write_transactions
    assert service.run_job(job, Event(), resume=True).job.status == JobStatus.BLOCKED
    assert driver.write_transactions == transactions and len(driver.nodes) == 1
