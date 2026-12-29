"""Durable retry, process-crash recovery and compare-and-set graph acceptance."""

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from shutil import copyfile
from threading import Event
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from test_entity_resolution import entry
from test_graph_projection import approved, build
from test_graph_projection_integration import initialize
from test_graph_projection_integration import state as graph_state
from test_graph_schema import disposable_neo4j as disposable_neo4j
from test_graph_synchronization import (
    _MANIFEST,
    clone,
    create,
    retain_empty,
    state_rows,
)
from test_graph_synchronization import prepared as prepared
from test_graph_synchronization import registry as registry
from test_graph_synchronization import sync as sync
from test_graph_synchronization import writer_root as writer_root

from soc_graphrag.infrastructure.migrations import MIGRATIONS_DIR, apply_migrations
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.knowledge_graph.projection import (
    CommitOutcomeUnknown,
    GraphProjectionRepository,
    GraphProjectionService,
    ProjectionArtifacts,
    ProjectionConflict,
    ProjectionContractError,
    ProjectionStorageError,
)
from soc_graphrag.modules.knowledge_graph.synchronization import (
    GraphSyncRepository,
    GraphSyncService,
    Neo4jSyncTarget,
)
from soc_graphrag.modules.knowledge_graph.synchronization.models import (
    ItemStatus,
    JobStatus,
    JobType,
    RetryPhase,
    SyncBlocked,
    SyncStateError,
    SyncStorageError,
    TargetMismatch,
)
from soc_graphrag.modules.knowledge_graph.synchronization.repository import policy_time
from soc_graphrag.modules.raw_ingestion.repository import RawRepository


@pytest.mark.parametrize("uncertain", [False, True])
def test_retry_budget_persists_across_restart(sync, monkeypatch, uncertain):
    service, graph, event, target = sync
    start = datetime(2026, 12, 13, tzinfo=UTC)
    moment = [start]
    monkeypatch.setattr(service.state, "clock", lambda: moment[0])
    job = create(service, event, target, initialize_target=True).job
    calls = []

    def fail(unit, **_):
        calls.append(unit.fingerprint)
        if uncertain:
            raise CommitOutcomeUnknown("controlled synthetic commit uncertainty")
        raise ProjectionStorageError(
            "controlled synthetic transient rejection", retryable=True
        )

    def desired_absent(*args, **kwargs):
        raise ProjectionConflict("controlled missing desired state")

    monkeypatch.setattr(graph, "write", fail)
    monkeypatch.setattr(graph, "verify_applied", desired_absent, raising=False)
    delays = (2, 4, 8, 16, 32)
    for idx in range(6):
        if idx:
            # The new service and repository read the retry budget and deadline from disk.
            service = GraphSyncService(
                GraphSyncRepository(service.state.database, clock=lambda: moment[0]),
                service.projection,
                service.target,
            )
        result = service.run_job(job.job_id, Event(), resume=bool(idx))
        [item] = service.state.items(job.job_id)
        assert item.attempts == idx + 1
        assert len(set(calls)) == 1 and len(calls) == idx + 1
        if idx < 5:
            assert item.next_retry_at == policy_time(
                moment[0] + timedelta(seconds=delays[idx])
            )
            assert item.retry_count == idx + 1
            assert item.status is (
                ItemStatus.COMMIT_UNKNOWN if uncertain else ItemStatus.RETRY_WAIT
            )
            assert result.job.status is (
                JobStatus.BLOCKED if uncertain else JobStatus.INTERRUPTED
            )
            service.run_job(job.job_id, Event(), resume=True)
            assert len(calls) == idx + 1
            moment[0] += timedelta(seconds=delays[idx])
    assert item.retry_count == 5 and item.next_retry_at is None
    assert result.job.status is (
        JobStatus.BLOCKED if uncertain else JobStatus.COMPLETED_WITH_ERRORS
    )
    assert item.status is (
        ItemStatus.COMMIT_UNKNOWN if uncertain else ItemStatus.FAILED
    )
    assert state_rows(service.state.database) == []
    if uncertain:
        assert item.error_code == "COMMIT_RETRY_EXHAUSTED"
        assert (
            service.run_job(job.job_id, Event(), resume=True).job.status
            is JobStatus.BLOCKED
        )
        assert (
            len(calls) == 6
        )  # Exhausted unknown intent permits a read, never another write.
        with pytest.raises(SyncBlocked):
            create(service, event, target)


def test_sqlite_ack_retry_does_not_write_graph_again(sync, monkeypatch):
    service, graph, event, target = sync
    moment = [datetime(2026, 12, 13, tzinfo=UTC)]
    monkeypatch.setattr(service.state, "clock", lambda: moment[0])
    job = create(service, event, target, initialize_target=True).job
    acknowledge = service.state.acknowledge
    seen = []

    def retry_ack(*args):
        if not seen:
            seen.append("temporary")
            raise SyncStorageError("synthetic SQLite failure after graph confirmation")
        acknowledge(*args)

    def verify(unit, *, check_target):
        check_target(None)
        assert graph.calls[0] == unit
        seen.append("verified read-only graph state")

    monkeypatch.setattr(service.state, "acknowledge", retry_ack)
    monkeypatch.setattr(graph, "verify_applied", verify, raising=False)
    assert service.run_job(job.job_id, Event()).job.status is JobStatus.BLOCKED
    [item] = service.state.items(job.job_id)
    assert (
        item.retry_phase is RetryPhase.ACK and item.status is ItemStatus.COMMIT_UNKNOWN
    )
    assert state_rows(service.state.database) == []
    moment[0] += timedelta(seconds=2)
    assert service.run_job(job.job_id, Event(), resume=True).counts == {"PROJECTED": 1}
    [item] = service.state.items(job.job_id)
    assert item.attempts == 2 and item.outcome == "UNCHANGED" and len(graph.calls) == 1
    assert seen == ["temporary", "verified read-only graph state"]
    acknowledge(item, item.desired_fingerprint, "UNCHANGED")
    assert len(state_rows(service.state.database)) == 1


def test_explicit_failed_retry_only_and_frozen_intent(sync, monkeypatch):
    service, graph, event, target = sync
    job = create(service, event, target, initialize_target=True).job
    with monkeypatch.context() as patch:

        def reject(*args, **kwargs):
            raise ProjectionContractError("synthetic rejection")

        patch.setattr(graph, "write", reject)
        assert service.run_job(job.job_id, Event()).counts == {"FAILED": 1}
    before = service.state.items(job.job_id)[0]
    with pytest.raises(SyncBlocked):
        service.run_job(job.job_id, Event(), resume=True)
    assert service.run_job(
        job.job_id, Event(), resume=True, retry_failed=True
    ).counts == {"PROJECTED": 1}
    after = service.state.items(job.job_id)[0]
    assert (
        after.desired_fingerprint == before.desired_fingerprint and after.attempts == 2
    )


def test_initialization_and_unprepared_claim_recover_only_same_job(sync, monkeypatch):
    service, graph, event, target = sync
    with monkeypatch.context() as patch:

        def unavailable(_):
            raise SyncStorageError("injected crash before creating marker")

        patch.setattr(service.target, "initialize", unavailable)
        with pytest.raises(SyncStorageError):
            create(service, event, target, initialize_target=True)
    with service.state.database.read_only() as connection:
        key = connection.execute("SELECT job_id FROM graph_sync_jobs").fetchone()[0]
    job_id = UUID(key)
    assert service.state.summary(job_id).job.initialization_pending
    assert service.target.marker is None
    with pytest.raises(TargetMismatch):
        create(service, event, target, initialize_target=True)
    # Finish the same initialization, then leave an actual SQLite claim with no fingerprint.
    stopped = Event()
    stopped.set()
    assert (
        service.run_job(job_id, stopped, resume=True).job.status
        is JobStatus.INTERRUPTED
    )
    service.state.start(job_id, resume=True)
    claimed = service.state.claim(job_id)
    assert claimed.desired_fingerprint is None
    assert service.run_job(job_id, Event(), resume=True).counts == {"PROJECTED": 1}
    assert (
        len(graph.calls) == 1
        and not service.state.summary(job_id).job.initialization_pending
    )


def test_migration_0006_preserves_confirmed_state_and_legacy_unknown_intent(
    sync, tmp_path
):
    service, graph, event, target_id = sync
    first = create(service, event, target_id, initialize_target=True).job
    assert service.run_job(first.job_id, Event()).counts == {"PROJECTED": 1}
    handoff = service.normalized.read_graph_event(
        event.event_id, event.environment_id, event.source_id
    )
    clone(service.normalized, handoff, "legacy-intent")
    second = create(service, event, target_id).job
    graph.result_mode = "unknown"
    assert service.run_job(second.job_id, Event()).counts == {"COMMIT_UNKNOWN": 1}
    legacy = SQLiteDatabase(tmp_path / "legacy-v5.sqlite3")
    prior = tmp_path / "catalog-v5"
    prior.mkdir()
    for migration in sorted(MIGRATIONS_DIR.glob("*.sql"))[:5]:
        copyfile(migration, prior / migration.name)
    # Populate the exact column sets present in V5, including both ledger situations.
    tables = (
        "environments",
        "ingestion_clients",
        "data_sources",
        "source_bindings",
        "client_credentials",
        "raw_records",
        "normalized_events",
        "normalized_event_raw_refs",
        "graph_sync_jobs",
        "graph_sync_job_items",
        "graph_projection_state",
    )
    with (
        legacy.connect(immediate=True) as old,
        service.state.database.read_only() as source,
    ):
        assert apply_migrations(old, prior) == (1, 2, 3, 4, 5)
        for table in tables:
            columns = ",".join(
                row[1] for row in old.execute(f"PRAGMA table_info({table})")
            )
            placeholders = ",".join("?" for _ in columns.split(","))
            rows = source.execute(f"SELECT {columns} FROM {table}").fetchall()
            if table == "normalized_events":
                # V5 required SATISFIED before the later policy simplification.
                index = columns.split(",").index("evidence_quality_status")
                rows = [tuple("SATISFIED" if i == index else value
                              for i, value in enumerate(row)) for row in rows]
            old.executemany(
                f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", rows
            )
    before = state_rows(legacy)
    recovery = MIGRATIONS_DIR / "0006_graph_sync_recovery.sql"
    copyfile(recovery, prior / recovery.name)
    with legacy.connect(immediate=True) as connection:
        assert apply_migrations(connection, prior) == (6,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    migrated = GraphSyncRepository(legacy)
    [pending] = migrated.items(second.job_id)
    assert (
        pending.status is ItemStatus.COMMIT_UNKNOWN
        and pending.desired_fingerprint == graph.calls[-1].fingerprint
    )
    assert pending.retry_phase is None and pending.next_retry_at is None
    assert migrated.summary(first.job_id).job.job_type is JobType.INCREMENTAL
    assert state_rows(legacy) == before
    with legacy.connect(immediate=True) as connection:
        assert apply_migrations(connection) == tuple(range(7, 11))
        assert apply_migrations(connection) == ()
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert migrated.items(second.job_id) == (pending,)
    assert migrated.summary(first.job_id).job.job_type is JobType.INCREMENTAL
    assert state_rows(legacy) == before


_CRASH_WORKER = """
import os, sys
from pathlib import Path
from threading import Event
from uuid import UUID
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.knowledge_graph.projection import GraphProjectionRepository, GraphProjectionService, ProjectionArtifacts
from soc_graphrag.modules.knowledge_graph.synchronization import GraphSyncRepository, GraphSyncService, Neo4jSyncTarget, target
database, artifact_path, lock_root, job_id, side = sys.argv[1:]
target._lock_directory = lambda: Path(lock_root)
class CrashAtBoundary(GraphProjectionRepository):
    def write(self, unit, **params):
        if side == 'before':
            os._exit(31)
        super().write(unit, **params)
        os._exit(32)
with open_driver(Settings()) as driver:
    projection = GraphProjectionService(CrashAtBoundary(driver, ProjectionArtifacts(Path(artifact_path))))
    service = GraphSyncService(GraphSyncRepository(SQLiteDatabase(Path(database))), projection, Neo4jSyncTarget(driver, 'neo4j'))
    service.run_job(UUID(job_id), Event(), resume=True)
"""


def _kill_at_boundary(settings, writer_root, service, job_id, side):
    child = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            _CRASH_WORKER,
            str(service.state.database.path),
            str(service.artifacts.directory),
            str(writer_root),
            str(job_id),
            side,
        ],
        capture_output=True,
        text=True,
        timeout=25,
        env={
            **os.environ,
            "SOC_NEO4J_URI": settings.neo4j_uri,
            "SOC_NEO4J_USERNAME": settings.neo4j_username,
            "SOC_NEO4J_PASSWORD": settings.neo4j_password.get_secret_value(),
        },
    )
    assert child.returncode == (31 if side == "before" else 32), (
        child.stderr + child.stdout
    )
    [item] = service.state.items(job_id)
    assert item.status is ItemStatus.PROJECTING and item.desired_fingerprint
    return item


def _node_root(session, event):
    return session.run(
        "MATCH (n:NormalizedRecord {record_id:$id}) RETURN properties(n) AS properties",
        id=str(event.event_id),
    ).single()


def _canonical(session, event):
    return (
        session.run(
            """
        MATCH (:NormalizedRecord {record_id:$id})-[:HAS_PARTICIPANT {role:'source_endpoint'}]->(ref)
        OPTIONAL MATCH (ref)-[:RESOLVED_TO]->(target)
        RETURN ref.ref_id AS ref, ref.resolution_status AS status, target.entity_id AS entity,
            ref.network_scope_id AS scope
    """,
            id=str(event.event_id),
        )
        .single(strict=True)
        .data()
    )


def reproject(service, event, target_id, snapshot, *, ids=None):
    return service.create_job(
        target_id,
        event.environment_id,
        source_id=event.source_id,
        approved_sha256=snapshot.reference.sha256,
        job_type=JobType.REPROJECT,
        event_ids=ids if ids is not None else (event.event_id,),
    ).job


def test_real_crash_reconciliation_reprojection_and_target_audit(
    disposable_neo4j, prepared, writer_root, tmp_path, monkeypatch
):
    initialize(disposable_neo4j)
    database, normalized, validate = prepared
    flow = normalized.persist(validate()).event
    artifacts = ProjectionArtifacts(tmp_path / "evidence")
    retain_empty(artifacts)
    target_id = uuid4()
    with (
        open_driver(disposable_neo4j) as driver,
        driver.session(database="neo4j") as session,
    ):
        projection = GraphProjectionService(
            GraphProjectionRepository(driver, artifacts)
        )
        service = GraphSyncService(
            GraphSyncRepository(database), projection, Neo4jSyncTarget(driver, "neo4j")
        )
        with monkeypatch.context() as patch:

            def lost_initialization_ack(_):
                raise SyncStorageError("synthetic loss after actual marker commit")

            patch.setattr(
                service.state, "confirm_initialization", lost_initialization_ack
            )
            with pytest.raises(SyncStorageError):
                create(service, flow, target_id, initialize_target=True)
        with database.read_only() as connection:
            initial = UUID(
                connection.execute("SELECT job_id FROM graph_sync_jobs").fetchone()[0]
            )
        assert service.state.summary(initial).job.initialization_pending
        assert (
            session.run("MATCH (n:GraphSyncTarget) RETURN count(n) AS count").single()[
                "count"
            ]
            == 1
        )
        intent = _kill_at_boundary(
            disposable_neo4j, writer_root, service, initial, "before"
        )
        assert _node_root(session, flow) is None and state_rows(database) == []
        with pytest.raises(SyncBlocked):
            create(service, flow, target_id)
        assert service.run_job(initial, Event(), resume=True).counts == {"PROJECTED": 1}
        assert state_rows(database)[0][2] == intent.desired_fingerprint
        assert service.state.items(initial)[0].outcome == "CREATED"

        handoff = service.normalized.read_graph_event(
            flow.event_id, flow.environment_id, flow.source_id
        )
        with RawRepository(database).read() as reader:
            raw = reader.get_raw_record(handoff.raw_references[0].raw_record_id)
        pair = handoff, raw
        later = clone(service.normalized, handoff, "crash-after-graph-commit")
        incremental = create(service, flow, target_id).job
        intent = _kill_at_boundary(
            disposable_neo4j, writer_root, service, incremental.job_id, "after"
        )
        observed = graph_state(session)
        audit = service.verify_target(target_id)
        assert (audit.confirmed, audit.present, audit.pending, audit.findings) == (
            1,
            2,
            1,
            (),
        )
        assert (
            _node_root(session, later)["properties"]["projection_fingerprint"]
            == intent.desired_fingerprint
        )
        assert service.run_job(incremental.job_id, Event(), resume=True).counts == {
            "PROJECTED": 1
        }
        assert service.state.items(incremental.job_id)[0].outcome == "UNCHANGED"
        assert graph_state(session) == observed and len(state_rows(database)) == 2

        validity = {
            "valid_from": "2022-01-21T00:00:00Z",
            "valid_until": "2022-01-22T00:00:00Z",
        }
        pinned_a = approved(
            artifacts, entry("e2-a", pair, scope="recovery:scope-a", **validity)
        )
        pinned_b = approved(
            artifacts, entry("e2-b", pair, scope="recovery:scope-b", **validity)
        )
        empty_new = retain_empty(
            artifacts, _MANIFEST.replace(b"2026-12-13", b"2026-12-14")
        )
        with pytest.raises(SyncStateError, match="projected and in the selected scope"):
            reproject(
                service,
                flow,
                target_id,
                pinned_a,
                ids=(flow.event_id, uuid5(NAMESPACE_URL, "untracked-event")),
            )
        to_a = reproject(service, flow, target_id, pinned_a)
        expected_a = service.state.items(to_a.job_id)[0].expected_fingerprint
        assert (
            expected_a
            == _node_root(session, flow)["properties"]["projection_fingerprint"]
        )
        _kill_at_boundary(disposable_neo4j, writer_root, service, to_a.job_id, "before")
        assert (
            _node_root(session, flow)["properties"]["projection_fingerprint"]
            == expected_a
        )
        assert service.run_job(to_a.job_id, Event(), resume=True).counts == {
            "PROJECTED": 1
        }
        assert service.state.items(to_a.job_id)[0].outcome == "REPLACED"
        a = _canonical(session, flow)
        assert a["scope"] == "recovery:scope-a" and a["status"] == "RESOLVED"

        to_b = reproject(service, flow, target_id, pinned_b)
        intent = _kill_at_boundary(
            disposable_neo4j, writer_root, service, to_b.job_id, "after"
        )
        b = _canonical(session, flow)
        assert b["entity"] != a["entity"] and b["ref"] == a["ref"]
        assert service.verify_target(target_id).findings == ()
        assert service.run_job(to_b.job_id, Event(), resume=True).counts == {
            "PROJECTED": 1
        }
        assert service.state.items(to_b.job_id)[0].outcome == "UNCHANGED"
        assert (
            _node_root(session, flow)["properties"]["projection_fingerprint"]
            == intent.desired_fingerprint
        )

        to_empty = reproject(service, flow, target_id, empty_new)
        assert service.run_job(to_empty.job_id, Event()).counts == {"PROJECTED": 1}
        removed = _canonical(session, flow)
        assert removed == {
            "ref": a["ref"],
            "status": "UNRESOLVED",
            "entity": None,
            "scope": None,
        }
        assert len(state_rows(database)) == 2

        _rollback_and_stale(session, service, pair, target_id, pinned_a, pinned_b)
        _audit_drift(session, service, flow, later, target_id, pinned_b)


def _rollback_and_stale(session, service, pair, target_id, pinned_a, pinned_b):
    handoff, _ = pair
    event = handoff.event

    class RejectAfterWrites(GraphProjectionRepository):
        def _write_transaction(self, tx, unit, expected):
            super()._write_transaction(tx, unit, expected)
            raise ProjectionContractError(
                "injected rollback inside the actual Neo4j transaction"
            )

    before = graph_state(session), state_rows(service.state.database)
    failing = GraphSyncService(
        service.state,
        GraphProjectionService(
            RejectAfterWrites(service.target.driver, service.artifacts)
        ),
        service.target,
    )
    job = reproject(service, event, target_id, pinned_a)
    assert failing.run_job(job.job_id, Event()).counts == {"FAILED": 1}
    assert (graph_state(session), state_rows(service.state.database)) == before

    stale = reproject(service, event, target_id, pinned_b)
    [item] = service.state.items(stale.job_id)
    unit = build(pair, pinned_a)
    # Actual graph moved after membership got its compare-and-set fingerprint.
    service.projection.apply(
        unit, pinned_a, expected_current_fingerprint=item.expected_fingerprint
    )
    changed = graph_state(session)
    assert service.run_job(stale.job_id, Event()).counts == {"FAILED": 1}
    assert (
        graph_state(session) == changed
        and state_rows(service.state.database) == before[1]
    )
    assert (
        str(event.event_id),
        "CONFIRMED_FINGERPRINT_MISMATCH",
    ) in service.verify_target(target_id).findings


def _audit_drift(session, service, flow, later, target_id, pinned_b):
    handoff = service.normalized.read_graph_event(
        flow.event_id, flow.environment_id, flow.source_id
    )
    extra = clone(service.normalized, handoff, "untracked-graph-projection")
    extra_handoff = service.normalized.read_graph_event(
        extra.event_id, extra.environment_id, extra.source_id
    )
    with RawRepository(service.state.database).read() as raw:
        prepared = service.projection.prepare(
            extra_handoff, pinned_b, raw.get_raw_record
        )
    service.projection.apply(prepared, pinned_b)
    ref = _canonical(session, flow)["ref"]
    session.run(
        "MATCH (n:EntityRef {ref_id:$id}) SET n.observed_name='external change'", id=ref
    ).consume()
    session.run(
        "MATCH (n:NormalizedRecord {record_id:$id}) DETACH DELETE n",
        id=str(later.event_id),
    ).consume()
    before = graph_state(session), state_rows(service.state.database)
    assert service.verify_target(target_id).findings == tuple(
        sorted(
            [
                (str(flow.event_id), "INVALID_GRAPH_SHAPE"),
                (str(later.event_id), "MISSING_CONFIRMED_PROJECTION"),
                (str(extra.event_id), "UNTRACKED_GRAPH_RECORD"),
            ]
        )
    )
    missing = reproject(service, later, target_id, pinned_b)
    assert service.run_job(missing.job_id, Event()).counts == {"FAILED": 1}
    assert (graph_state(session), state_rows(service.state.database)) == before
    damaged = reproject(service, flow, target_id, pinned_b)
    assert service.run_job(damaged.job_id, Event()).job.status is JobStatus.BLOCKED
    assert service.state.items(damaged.job_id)[0].desired_fingerprint
    assert (graph_state(session), state_rows(service.state.database)) == before
    session.run(
        "MATCH (n:GraphSyncTarget) SET n.generation=$id", id=str(uuid4())
    ).consume()
    with pytest.raises(TargetMismatch):
        service.verify_target(target_id)
