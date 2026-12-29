"""Synchronization invariants and a bounded, real Neo4j acceptance workload."""

import json
import os
import runpy
import sqlite3
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from test_graph_projection_integration import initialize
from test_graph_schema import PROJECT_ROOT
from test_graph_schema import disposable_neo4j as disposable_neo4j
from test_normalized_storage import prepared as prepared
from test_normalized_storage import registry as registry

from soc_graphrag.infrastructure.migrations import MIGRATIONS_DIR, apply_migrations
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.infrastructure.sqlite_backup import backup_database
from soc_graphrag.modules.knowledge_graph.projection import (
    CommitOutcomeUnknown,
    GraphProjectionRepository,
    GraphProjectionService,
    ProjectionArtifacts,
    ProjectionResult,
    ProjectionStatus,
)
from soc_graphrag.modules.knowledge_graph.synchronization import (
    GraphSyncRepository,
    GraphSyncService,
    Neo4jSyncTarget,
)
from soc_graphrag.modules.knowledge_graph.synchronization import target as target_module
from soc_graphrag.modules.knowledge_graph.synchronization.models import (
    ItemStatus,
    JobStatus,
    SyncBlocked,
    SyncStateError,
    SyncStorageError,
    TargetMismatch,
    compatibility_pin,
)
from soc_graphrag.modules.knowledge_graph.synchronization.target import DatabaseIdentity
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.provisioning import load_config
from soc_graphrag.modules.source_registry.repository import SourceRepository

_MANIFEST = b'{"schema_version":1,"as_of":"2026-12-13T00:00:00Z","policies":[],"registry_sha256":[],"artifacts":[]}'
_PIN = sha256(_MANIFEST).hexdigest()


def retain_empty(artifacts, manifest=_MANIFEST):
    return artifacts.retain_snapshot(
        manifest,
        approved_sha256=sha256(manifest).hexdigest(),
        policy_documents={},
        registry_documents={},
        evidence_artifacts={},
    )


def state_rows(database):
    with database.read_only() as connection:
        return connection.execute("""
            SELECT target_id,event_id,fingerprint,policy_sha256 FROM graph_projection_state ORDER BY event_id
        """).fetchall()


def clone(repository, handoff, name, **changes):
    event = replace(
        handoff.event,
        event_id=uuid5(NAMESPACE_URL, f"int08e1:{name}"),
        processing_run_id="int08e1-synthetic-arrival",
        processing_unit_id=name,
        stored_at=datetime.now(UTC),
        **changes,
    )
    assert repository.store(event, handoff.raw_references)[0] == "STORED"
    return event


@pytest.fixture
def writer_root(tmp_path, monkeypatch):
    root = tmp_path / "os-locks"
    monkeypatch.setattr(target_module, "_lock_directory", lambda: root)
    return root


class FixtureTarget:
    """The application tests below simulate only the Neo4j boundary."""

    database = "neo4j"

    def __init__(self):
        self.driver = object()
        self.marker = None
        self.empty = True
        self.id = DatabaseIdentity("fixture-store", self.database)

    def identity(self):
        return self.id

    def inspect(self):
        return self.id, self.marker, self.empty

    def initialize(self, expected):
        assert self.empty and self.marker is None
        self.marker = expected
        self.empty = False

    def assert_in_transaction(self, _tx, expected):
        if expected != self.marker:
            raise TargetMismatch("Fixture marker changed")


class CheckedProjectionRepository:
    database = "neo4j"

    def __init__(self, state, target, artifacts):
        self.driver = target.driver
        self.artifacts = artifacts
        self.state = state
        self.calls = []
        self.result_mode = "confirmed"
        self.stop = None

    def write(self, unit, *, expected_current_fingerprint, snapshot, check_target):
        assert expected_current_fingerprint is None
        self.artifacts.verify_unit(unit, snapshot)
        check_target(None)
        self.calls.append(unit)
        # A separate connection sees the committed intent, and can immediately acquire a writer lock.
        with self.state.database.connect(immediate=True) as db:
            [intent] = db.execute(
                """
                SELECT status,desired_fingerprint,attempts FROM graph_sync_job_items
                WHERE event_id=? AND status='PROJECTING'
            """,
                (unit.record_id,),
            ).fetchall()
            assert intent[:2] == ("PROJECTING", unit.fingerprint) and intent[2] >= 1
            assert (
                db.execute(
                    "SELECT 1 FROM graph_projection_state WHERE event_id=?",
                    (unit.record_id,),
                ).fetchone()
                is None
            )
        if self.stop is not None:
            self.stop.set()
        if self.result_mode == "unknown":
            raise CommitOutcomeUnknown("Injected loss of Neo4j acknowledgement")
        reported = (
            "f" * 64 if self.result_mode == "wrong-fingerprint" else unit.fingerprint
        )
        return ProjectionResult(unit.record_id, ProjectionStatus.CREATED, reported)


@pytest.fixture
def sync(prepared, writer_root, tmp_path):
    database, normalized, validate = prepared
    event = normalized.persist(validate()).event
    state = GraphSyncRepository(database)
    artifacts = ProjectionArtifacts(tmp_path / "retained")
    retain_empty(artifacts)
    target = FixtureTarget()
    graph = CheckedProjectionRepository(state, target, artifacts)
    service = GraphSyncService(state, GraphProjectionService(graph), target)
    return service, graph, event, uuid4()


def create(service, event, target, **params):
    return service.create_job(
        target, event.environment_id, approved_sha256=_PIN, **params
    )


def test_upgrade_from_0004_and_atomic_membership_constraints(tmp_path, sync):
    service, _, event, target = sync
    db = SQLiteDatabase(tmp_path / "upgrade.sqlite3")
    prior = tmp_path / "v4"
    prior.mkdir()
    for migration in sorted(MIGRATIONS_DIR.glob("*.sql"))[:4]:
        copyfile(migration, prior / migration.name)
    with db.connect(immediate=True) as connection:
        assert apply_migrations(connection, prior) == (1, 2, 3, 4)
        connection.execute("CREATE TABLE preservation_marker(value TEXT)")
        connection.execute("INSERT INTO preservation_marker VALUES ('kept')")
    with db.connect(immediate=True) as connection:
        assert apply_migrations(connection) == tuple(range(5, 11))
        assert connection.execute(
            "SELECT value FROM preservation_marker"
        ).fetchall() == [("kept",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    database = service.state.database
    with database.connect(immediate=True) as connection:
        connection.execute("""CREATE TRIGGER fault_membership BEFORE INSERT ON graph_sync_job_items
            BEGIN SELECT RAISE(ABORT, 'synthetic transaction fault'); END""")
    with pytest.raises(SyncStateError):
        create(service, event, target, initialize_target=True)
    assert service.target.marker is None
    with database.connect(immediate=True) as connection:
        assert connection.execute(
            "SELECT count(*) FROM graph_sync_jobs"
        ).fetchone() == (0,)
        connection.execute("DROP TRIGGER fault_membership")
    job = create(service, event, target, initialize_target=True).job
    assert service.state.items(job.job_id)[0].event_id == event.event_id
    with (
        database.connect(immediate=True) as connection,
        pytest.raises(sqlite3.IntegrityError),
    ):
        connection.execute(
            "UPDATE graph_sync_job_items SET status='PROJECTED' WHERE job_id=?",
            (str(job.job_id),),
        )


def test_scope_skip_failure_and_graceful_resume(sync):
    service, graph, event, target = sync
    db = service.state.database
    with SourceRepository.transaction(db, write=True) as repo:
        empty_source = repo.create_source(
            environment_id=event.environment_id, metadata=SourceMetadata(name="empty")
        )
    zero = create(
        service, event, target, source_id=empty_source.source_id, initialize_target=True
    )
    assert zero.counts == {}
    assert service.run_job(zero.job.job_id, Event()).job.status is JobStatus.COMPLETED
    assert graph.calls == []

    with RawRepository(db).read() as reader:
        assert (
            reader.get_raw_record(
                service.normalized.list_raw_references(event.event_id)[0].raw_record_id
            )
            is not None
        )
    handoff = service.normalized.read_graph_event(
        event.event_id, event.environment_id, event.source_id
    )
    ineligible = clone(
        service.normalized, handoff, "not-eligible", graph_eligible=False
    )
    added = clone(service.normalized, handoff, "resume")
    job = create(service, event, target, source_id=event.source_id).job
    assert {item.event_id for item in service.state.items(job.job_id)} == {
        event.event_id,
        added.event_id,
    }
    with pytest.raises(SyncBlocked, match="active job"):
        create(service, event, target)
    graph.stop = Event()
    assert service.run_job(job.job_id, graph.stop).job.status is JobStatus.INTERRUPTED
    assert len(graph.calls) == 1 and len(state_rows(db)) == 1
    with pytest.raises(SyncBlocked, match="active job"):
        create(service, event, target)
    graph.stop = None
    assert service.run_job(job.job_id, Event()).counts == {"PROJECTED": 2}
    assert all(row[1] != str(ineligible.event_id) for row in state_rows(db))

    skipped_event = clone(service.normalized, handoff, "skip-event")
    failed_event = clone(service.normalized, handoff, "failed-event")
    history = create(service, event, target).job
    service.state.start(history.job_id)
    first = service.state.claim(history.job_id)
    if first.event_id == skipped_event.event_id:
        service.state.skip(first, "UNSUPPORTED_PROFILE")
        service.state.fail(
            service.state.claim(history.job_id), ItemStatus.FAILED, "TEST_FAILURE"
        )
    else:
        service.state.fail(first, ItemStatus.FAILED, "TEST_FAILURE")
        service.state.skip(service.state.claim(history.job_id), "UNSUPPORTED_PROFILE")
    assert {item.event_id for item in service.state.items(history.job_id)} == {
        skipped_event.event_id,
        failed_event.event_id,
    }
    assert (
        service.state.finish(history.job_id, stopped=False).job.status
        is JobStatus.COMPLETED_WITH_ERRORS
    )
    empty = create(service, event, target).job
    assert service.run_job(empty.job_id, Event()).counts == {}
    next_version = service.state.create(
        empty.target,
        event.environment_id,
        event.source_id,
        retain_empty(service.artifacts).reference,
        '{"future":true}',
    )
    assert [item.event_id for item in service.state.items(next_version.job.job_id)] == [
        skipped_event.event_id
    ]
    assert len(state_rows(db)) == 2


@pytest.mark.parametrize(
    "fault",
    ["unknown", "wrong-fingerprint", "ack-before", "ack-after", "ack-storage-down"],
)
def test_durable_intent_and_acknowledgement_failure(sync, monkeypatch, fault):
    service, graph, event, target = sync
    queued = create(service, event, target, initialize_target=True).job
    if fault.startswith("ack-"):
        acknowledge = service.state.acknowledge

        def fail(*args):
            if fault == "ack-after":
                acknowledge(*args)
            raise SyncStorageError("Injected SQLite acknowledgement failure")

        monkeypatch.setattr(service.state, "acknowledge", fail)
        if fault == "ack-storage-down":
            monkeypatch.setattr(
                service.state, "defer", lambda *args, **kwargs: fail(*args)
            )
    else:
        graph.result_mode = fault

    if fault == "ack-storage-down":
        with pytest.raises(SyncStorageError):
            service.run_job(queued.job_id, Event())
        ended = service.state.summary(queued.job_id).job
        assert ended.status is JobStatus.RUNNING
    else:
        ended = service.run_job(queued.job_id, Event()).job
        assert ended.status is (
            JobStatus.COMPLETED if fault == "ack-after" else JobStatus.BLOCKED
        )
    [item] = service.state.items(queued.job_id)
    assert item.desired_fingerprint == graph.calls[0].fingerprint and item.attempts == 1
    if fault == "ack-after":
        assert item.status is ItemStatus.PROJECTED
        assert len(state_rows(service.state.database)) == 1
    else:
        assert item.status is (
            ItemStatus.PROJECTING
            if fault == "ack-storage-down"
            else ItemStatus.COMMIT_UNKNOWN
        )
        assert state_rows(service.state.database) == []
    if fault != "ack-after":
        with pytest.raises(SyncBlocked):
            create(service, event, target)
    with pytest.raises(SyncBlocked):
        service.run_job(queued.job_id, Event())
    assert len(graph.calls) == 1


def test_policy_pinning_and_missing_marker_fail_closed(sync, tmp_path):
    service, graph, event, target = sync
    service.target.empty = False
    with pytest.raises(TargetMismatch, match="empty"):
        create(service, event, target, initialize_target=True)
    service.target.empty = True
    job = create(service, event, target, initialize_target=True).job
    alternative = retain_empty(
        service.artifacts, _MANIFEST.replace(b"2026-12-13", b"2026-12-14")
    )
    assert alternative.reference.sha256 != job.policy_sha256 == _PIN
    assert job.compatibility == compatibility_pin()
    assert service.run_job(job.job_id, Event()).counts == {"PROJECTED": 1}
    assert graph.calls[0].policy_snapshot_ref.sha256 == _PIN

    copied = tmp_path / "copied.sqlite3"
    backup_database(service.state.database.path, copied)
    other_state = GraphSyncRepository(SQLiteDatabase(copied))
    other_graph = CheckedProjectionRepository(
        other_state, service.target, service.artifacts
    )
    other_service = GraphSyncService(
        other_state, GraphProjectionService(other_graph), service.target
    )
    with pytest.raises(TargetMismatch, match="ownership"):
        create(other_service, event, target)

    to_block = create(service, event, target).job
    (service.artifacts.directory / _PIN).write_bytes(b"intentionally damaged")
    assert (
        service.run_job(to_block.job_id, Event()).job.block_reason
        == "POLICY_UNAVAILABLE"
    )
    assert len(graph.calls) == 1
    with pytest.raises(SyncBlocked, match="snapshot"):
        create(service, event, target)
    (service.artifacts.directory / _PIN).unlink()
    retain_empty(service.artifacts)
    with pytest.raises(SyncBlocked):
        create(service, event, target)
    assert (
        service.run_job(to_block.job_id, Event(), resume=True).job.status
        is JobStatus.COMPLETED
    )
    pending = create(service, event, target).job
    service.target.marker = None
    service.target.empty = True
    with pytest.raises(TargetMismatch):
        service.run_job(pending.job_id, Event())
    with pytest.raises(TargetMismatch, match="missing"):
        create(service, event, target, initialize_target=True)
    assert service.target.marker is None and len(graph.calls) == 1


def test_os_lock_same_physical_target_across_two_processes(writer_root, tmp_path):
    child = """
import sys
from pathlib import Path
from soc_graphrag.modules.knowledge_graph.synchronization import target
from soc_graphrag.modules.knowledge_graph.synchronization.models import SyncBlocked
target._lock_directory = lambda: Path(sys.argv[1])
target.sqlite_owner_pin(Path(sys.argv[3]))
try:
    with target.target_writer_lock(sys.argv[2]):
        print('WRITER ACQUIRED')
except SyncBlocked:
    print('SECOND WRITER BLOCKED')
"""

    def try_child(identity):
        return subprocess.check_output(
            [
                sys.executable,
                "-B",
                "-c",
                child,
                str(writer_root),
                identity,
                str(tmp_path / "another.sqlite3"),
            ],
            text=True,
            timeout=12,
        ).strip()

    with target_module.target_writer_lock("same-database-id"):
        assert try_child("same-database-id") == "SECOND WRITER BLOCKED"
        assert try_child("different-database-id") == "WRITER ACQUIRED"
    assert try_child("same-database-id") == "WRITER ACQUIRED"


def domain_snapshot(database):
    tables = (
        "normalized_events",
        "normalized_event_raw_refs",
        "raw_records",
        "raw_processing_state",
        "raw_delivery_receipts",
    )
    with database.read_only() as reader:
        return {
            table: reader.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            for table in tables
        }


def assert_second_cli_blocked(settings, writer_root, root, target, target_id):
    child = """
import runpy, sys
from pathlib import Path
from soc_graphrag.modules.knowledge_graph.synchronization import target
lock_dir, cli = sys.argv[1:3]
target._lock_directory = lambda: Path(lock_dir)
sys.argv = [cli, *sys.argv[3:]]
runpy.run_path(cli, run_name='__main__')
"""
    with target_module.target_writer_lock(target.identity().id):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                child,
                str(writer_root),
                str(PROJECT_ROOT / "scripts/update-knowledge-graph.py"),
                "--sqlite",
                str(root / "second-source.sqlite3"),
                "create",
                "--database",
                "neo4j",
                "--artifacts",
                str(root / "evidence"),
                "--target-id",
                str(target_id),
                "--environment-id",
                str(uuid4()),
                "--approved-sha256",
                _PIN,
            ],
            capture_output=True,
            text=True,
            timeout=18,
            env={
                **os.environ,
                "SOC_NEO4J_URI": settings.neo4j_uri,
                "SOC_NEO4J_USERNAME": settings.neo4j_username,
                "SOC_NEO4J_PASSWORD": settings.neo4j_password.get_secret_value(),
            },
        )
    assert (
        result.returncode == 1 and "graph writer is already active" in result.stderr
    ), result.stderr
    assert not (root / "second-source.sqlite3").exists()


def test_real_incremental_graph_sync(
    disposable_neo4j, writer_root, russell_sample, russell_archive
):
    initialize(disposable_neo4j)
    worker = runpy.run_path(
        str(PROJECT_ROOT / "scripts/verify-normalization-worker.py")
    )
    extraction = runpy.run_path(
        str(PROJECT_ROOT / "scripts/verify-entity-extraction.py")
    )
    projection = runpy.run_path(
        str(PROJECT_ROOT / "scripts/verify-graph-projection.py")
    )
    environment = load_config(
        PROJECT_ROOT / "resources/source_registry/development.json"
    ).environment.environment_id
    with (
        TemporaryDirectory(prefix="soc-int08e1-") as folder,
        open_driver(disposable_neo4j) as driver,
    ):
        root = Path(folder)
        database = SQLiteDatabase(root / "normalized.sqlite3")
        worker["verify"](
            russell_sample,
            russell_archive,
            database.path,
            attribution=False,
        )
        artifacts = ProjectionArtifacts(root / "evidence")
        approved_source = ProjectionArtifacts(root / "approved")
        retain_empty(approved_source)
        state = GraphSyncRepository(database)
        posted = []

        class RecordingProjection(GraphProjectionRepository):
            def write(self, unit, **kwargs):
                with database.read_only() as connection:
                    assert connection.execute(
                        """
                        SELECT desired_fingerprint FROM graph_sync_job_items WHERE event_id=? AND status='PROJECTING'
                    """,
                        (unit.record_id,),
                    ).fetchone() == (unit.fingerprint,)
                result = super().write(unit, **kwargs)
                posted.append(result)
                return result

        target = Neo4jSyncTarget(driver, "neo4j")
        service = GraphSyncService(
            state,
            GraphProjectionService(RecordingProjection(driver, artifacts)),
            target,
        )
        target_id = uuid4()
        original = domain_snapshot(database)
        handoffs = tuple(extraction["read_handoff"](database, environment))
        assert len(handoffs) == 131
        # No mutation is authorized before explicit first-time empty target initialization.
        with pytest.raises(TargetMismatch):
            service.create_job(
                target_id,
                environment,
                approved_sha256=_PIN,
                approved_artifacts=approved_source,
            )
        started = perf_counter()
        initial = service.create_job(
            target_id, environment, approved_sha256=_PIN, initialize_target=True
        )
        creation_seconds = perf_counter() - started
        assert initial.counts == {"PENDING": 131}
        assert artifacts.read(_PIN) == _MANIFEST
        assert_second_cli_blocked(
            disposable_neo4j, writer_root, root, target, target_id
        )
        started = perf_counter()
        completed = service.run_job(initial.job.job_id, Event())
        update_seconds = perf_counter() - started
        assert (completed.job.status, completed.counts) == (
            JobStatus.COMPLETED,
            {"PROJECTED": 131},
        )
        assert len(posted) == 131 and all(
            item.status is ProjectionStatus.CREATED for item in posted
        )
        confirmed = {
            event: fingerprint
            for _, event, fingerprint, pin in state_rows(database)
            if pin == _PIN
        }
        assert len(confirmed) == 131
        with (
            driver.session(database="neo4j") as session,
            RawRepository(database).read() as raw,
        ):
            initial_graph = projection["_read_graph"](session)
            domain_nodes = [
                node
                for node in initial_graph[0]
                if "GraphSyncTarget" not in node["labels"]
            ]
            assert len(initial_graph[0]) == 396
            graph_counts = projection["_check_graph"](
                (domain_nodes, initial_graph[1]),
                handoffs,
                raw,
                confirmed,
                extraction["require"],
            )
            info = session.run(
                "CALL dbms.components() YIELD versions, edition RETURN versions[0] AS version, edition"
            ).single(strict=True)
            assert (info["version"], info["edition"]) == ("5.26.34", "community")
            before = perf_counter()
            empty = service.create_job(target_id, environment, approved_sha256=_PIN)
            assert (
                empty.counts == {}
                and service.run_job(empty.job.job_id, Event()).job.status
                is JobStatus.COMPLETED
            )
            no_change_seconds = perf_counter() - before
            assert (
                len(posted) == 131
                and projection["_read_graph"](session) == initial_graph
            )
            assert domain_snapshot(database) == original

            # Synthetic storage-boundary arrivals reuse untouched, Toolkit-validated event bytes.
            earliest = min(
                (item for item in handoffs if item.event.class_uid == 4001),
                key=lambda item: item.event.event_time,
            )
            assert earliest.event.event_time < max(
                item.event.event_time
                for item in handoffs
                if item.event.event_time is not None
            )
            late = clone(service.normalized, earliest, "real-late")
            before = perf_counter()
            incremental = service.create_job(
                target_id, environment, approved_sha256=_PIN
            )
            later = clone(service.normalized, earliest, "real-next-membership")
            with_arrivals = domain_snapshot(database)
            assert incremental.counts == {"PENDING": 1}
            assert [item.event_id for item in state.items(incremental.job.job_id)] == [
                late.event_id
            ]
            assert service.run_job(incremental.job.job_id, Event()).counts == {
                "PROJECTED": 1
            }
            assert [item.record_id for item in posted[131:]] == [str(late.event_id)]
            assert (
                session.run(
                    "MATCH (n:NormalizedRecord {record_id:$id}) RETURN n",
                    id=str(later.event_id),
                ).single()
                is None
            )
            subsequent = service.create_job(
                target_id, environment, approved_sha256=_PIN
            )
            assert [item.event_id for item in state.items(subsequent.job.job_id)] == [
                later.event_id
            ]
            assert service.run_job(subsequent.job.job_id, Event()).counts == {
                "PROJECTED": 1
            }
            incremental_seconds = perf_counter() - before
            assert [item.record_id for item in posted[131:]] == [
                str(late.event_id),
                str(later.event_id),
            ]
            final_nodes, final_edges = projection["_read_graph"](session)
            assert len(final_nodes) == 402 and len(final_edges) == 270
            assert domain_snapshot(database) == with_arrivals
            assert len(state_rows(database)) == 133
            assert all(
                event_id in confirmed
                and confirmed[event_id] == fingerprint
                or event_id in {str(late.event_id), str(later.event_id)}
                for _, event_id, fingerprint, _ in state_rows(database)
            )

        saved = subprocess.run(
            [
                sys.executable,
                "-B",
                str(PROJECT_ROOT / "scripts/update-knowledge-graph.py"),
                "--sqlite",
                str(database.path),
                "status",
                "--job-id",
                str(initial.job.job_id),
                "--items",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert json.loads(saved.stdout)["counts"] == {"PROJECTED": 131}
        print(
            json.dumps(
                {
                    "neo4j": [info["version"], info["edition"]],
                    "initial": graph_counts,
                    "admin_nodes": 1,
                    "selected": [131, 0, 1, 1],
                    "confirmed_state_rows": 133,
                    "final_domain_nodes": 401,
                    "final_relationships": 270,
                    "domain_sqlite_unchanged": True,
                    "creation_seconds": round(creation_seconds, 4),
                    "initial_update_seconds": round(update_seconds, 4),
                    "initial_records_per_second": round(131 / update_seconds, 2),
                    "no_change_seconds": round(no_change_seconds, 4),
                    "two_incremental_updates_seconds": round(incremental_seconds, 4),
                },
                sort_keys=True,
            ),
            flush=True,
        )
