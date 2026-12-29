import runpy
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from shutil import copyfile
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock

import pytest
from cdm_core.test_toolkit_adapter import FakeToolkit, mock_toolkit
from test_mapping_input_builder import FLOW, producer_evidence
from test_raw_persistence import migrate, persist, provision

from soc_graphrag.cdm_core.contracts import ConfigurationError
from soc_graphrag.cdm_core.mapping_engine.toolkit_adapter import ToolkitAdapter
from soc_graphrag.cdm_core.resources import WORKSPACE_ROOT
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.migrations import MIGRATIONS_DIR
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.normalization.mapping import MappingRegistry
from soc_graphrag.modules.normalization.models import (
    NormalizationEvidence,
    Outcome,
    PipelineResult,
    Stage,
)
from soc_graphrag.modules.normalization.pipeline import NormalizationPipeline
from soc_graphrag.modules.normalization.state import NormalizationStateRepository
from soc_graphrag.modules.normalization.validation import ValidationService
from soc_graphrag.modules.normalized_storage import (
    NormalizedEventRepository,
    NormalizedStorageService,
    NormalizedStorageUnavailable,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.worker.normalization_worker import (
    NormalizationWorker,
    NormalizationWorkerActive,
)

ARCHIVE = runpy.run_path(str(WORKSPACE_ROOT / "scripts/verify-source-adapter.py"))
NOW = datetime(2026, 12, 15, tzinfo=UTC)


@pytest.fixture(scope="module")
def registry():
    return MappingRegistry.from_directory(allow_draft=True)


@pytest.fixture
def archive(tmp_path):
    db = SQLiteDatabase(tmp_path / "worker.sqlite3")
    repo, contexts = ARCHIVE["open_temporary_archive"](db.path)

    def seed(payload=FLOW, offset=0):
        fixture = ARCHIVE["FixtureRecord"](
            "suricata-01", "application/json", "flow", payload
        )
        (raw_id,) = ARCHIVE["archive"](repo, [fixture], contexts, start_offset=offset)
        return raw_id

    return db, repo, seed


def attested(parsed):
    return NormalizationEvidence(producer=producer_evidence(parsed))


def state_for(repo, raw_id):
    with repo.read() as reader:
        return reader.get_processing_state(raw_id)


def raw_for(repo, raw_id):
    with repo.read() as reader:
        return reader.get_raw_record(raw_id)


def wait_until(predicate, seconds=5):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        if predicate():
            return
        sleep(0.01)
    raise AssertionError("Worker did not reach the expected state")


def test_draft_opt_in_and_recognized_producer(registry, archive):
    with pytest.raises(ConfigurationError, match="DRAFT_NOT_ALLOWED"):
        MappingRegistry.from_directory()
    db, raw, seed = archive
    storage = NormalizedStorageService(NormalizedEventRepository(db))
    raw_id = seed()
    with mock_toolkit(FakeToolkit()) as toolkit:
        pipeline = NormalizationPipeline(
            registry, storage, validator=ValidationService(toolkit)
        )
        claim = NormalizationStateRepository(db).claim(
            raw_id, NOW, pipeline.snapshot_sha256
        )
        ready = pipeline.process(raw_for(raw, raw_id), claim.identity)
    assert ready.quality_decision == "READY"
    assert ready.stage is Stage.PERSIST and ready.outcome is Outcome.COMPLETED
    assert "PRODUCER_EVIDENCE_MISSING" in ready.diagnostics
    assert ready.validation.build.mapping.source_evidence.attribution_refs == ()
    assert ready.validation.build.mapping.preparation.producer_attestation is None
    assert ready.persistence.event is not None


def test_pipeline_ready_and_temporary_persistence_error(registry, archive):
    db, raw, seed = archive
    repository = NormalizedEventRepository(db)
    storage = NormalizedStorageService(repository)
    raw_id = seed()
    record = raw_for(raw, raw_id)
    with mock_toolkit(FakeToolkit()) as toolkit:
        pipeline = NormalizationPipeline(
            registry,
            storage,
            evidence_provider=attested,
            validator=ValidationService(toolkit),
        )
        claim = NormalizationStateRepository(db).claim(
            raw_id, NOW, pipeline.snapshot_sha256
        )
        ready = pipeline.process(record, claim.identity)
        assert ready.quality_decision == "READY" and ready.outcome is Outcome.COMPLETED
        assert ready.persistence.status == "STORED"
        replay = pipeline.process(record, claim.identity)
        assert replay.persistence.status == "ALREADY_STORED"
        assert replay.persistence.event.event_id == ready.persistence.event.event_id

        failing = Mock(spec=NormalizedStorageService)
        failing.persist.side_effect = NormalizedStorageUnavailable()
        pipeline = NormalizationPipeline(
            registry,
            failing,
            evidence_provider=attested,
            validator=ValidationService(toolkit),
        )
        next_id = seed(offset=1)
        pending_claim = NormalizationStateRepository(db).claim(
            next_id, NOW, pipeline.snapshot_sha256
        )
        worker = NormalizationWorker(
            Settings(_env_file=None), db, pipeline, clock=lambda: NOW
        )
        pending = worker._process(pending_claim)
        assert pending.stage is Stage.PERSIST and pending.outcome is Outcome.RETRY
        assert pending.quality_decision == "READY"
        worker._finish(pending_claim, pending)
        pending_row = state_for(raw, next_id)
        assert (pending_row.status, pending_row.quality_decision) == (
            "RETRY_WAIT",
            "READY",
        )
        assert pending_row.next_retry_at == NOW + timedelta(seconds=2)


def test_worker_polls_late_raw_handles_failures_and_locks(archive, registry):
    db, raw, seed = archive
    first = seed(payload=b"{")
    stop = Event()
    pipeline = NormalizationPipeline(
        registry, NormalizedStorageService(NormalizedEventRepository(db))
    )
    worker = NormalizationWorker(
        Settings(_env_file=None, normalization_idle_ms=10), db, pipeline
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(worker.run, stop)
        try:
            wait_until(lambda: state_for(raw, first).status == "FAILED")
            second = seed(offset=1)
            with pytest.raises(NormalizationWorkerActive):
                worker.run(Event())
            wait_until(lambda: state_for(raw, second).status == "COMPLETED")
        finally:
            stop.set()
        task.result(timeout=5)
    first_state, second_state = state_for(raw, first), state_for(raw, second)
    assert (first_state.stage, first_state.quality_decision) == (
        "DECODE",
        "NOT_EVALUATED",
    )
    assert "INVALID_JSON" in first_state.diagnostics
    assert (second_state.attempt_count, second_state.quality_decision) == (1, "READY")
    assert second_state.normalized_event_id is not None


def test_graceful_shutdown_finishes_claim_without_claiming_next(archive):
    db, raw, seed = archive
    ids = {seed(), seed(offset=1)}
    stop = Event()
    pipeline = Mock(snapshot_sha256="a" * 64)

    def process(record, _identity):
        stop.set()
        return PipelineResult(Stage.DECODE, Outcome.FAILED, ("TEST",))

    pipeline.process.side_effect = process
    worker = NormalizationWorker(Settings(_env_file=None), db, pipeline)
    worker.run(stop)
    assert sorted(state_for(raw, raw_id).status for raw_id in ids) == [
        "FAILED",
        "PENDING",
    ]
    pipeline.process.assert_called_once()


def test_retry_delay_cap_and_exhaustion(archive, registry, tmp_path):
    db, raw, seed = archive
    raw_id = seed()
    state = NormalizationStateRepository(db)
    validator = ValidationService(ToolkitAdapter(executable=tmp_path / "absent.exe"))
    pipeline = NormalizationPipeline(
        registry,
        NormalizedStorageService(NormalizedEventRepository(db)),
        evidence_provider=attested,
        validator=validator,
    )
    current = NOW
    settings = Settings(_env_file=None, normalization_max_retry_s=6)
    worker = NormalizationWorker(settings, db, pipeline, clock=lambda: current)
    identities = set()
    for attempt, delay in enumerate((2, 4, 6, 6, 6, None), start=1):
        assert state.available(current, 50) == [raw_id]
        claim = state.claim(raw_id, current, pipeline.snapshot_sha256)
        identities.add(claim.identity)
        worker._finish(claim, worker._process(claim))
        stored = state_for(raw, raw_id)
        assert stored.attempt_count == attempt and stored.quality_decision == "RETRY"
        assert "EXECUTABLE_UNAVAILABLE" in stored.diagnostics
        if delay is not None:
            assert stored.status == "RETRY_WAIT"
            assert stored.next_retry_at == current + timedelta(seconds=delay)
            assert not state.available(current, 50)
            current = stored.next_retry_at
        else:
            assert stored.status == "FAILED"
            assert "RETRY_LIMIT_EXHAUSTED" in stored.diagnostics
    assert len(identities) == 1


@pytest.mark.parametrize("committed", [False, True])
def test_restart_before_or_after_normalized_commit(archive, registry, committed):
    db, raw, seed = archive
    raw_id = seed()
    state = NormalizationStateRepository(db)
    stop = Event()
    settings = Settings(_env_file=None, normalization_idle_ms=10)
    repository = NormalizedEventRepository(db)
    with mock_toolkit(FakeToolkit()) as toolkit:
        pipeline = NormalizationPipeline(
            registry,
            NormalizedStorageService(repository),
            evidence_provider=attested,
            validator=ValidationService(toolkit),
        )
        claim = state.claim(raw_id, NOW, pipeline.snapshot_sha256)
        if committed:
            event = pipeline.process(
                raw_for(raw, raw_id), claim.identity
            ).persistence.event

        process = Mock(wraps=pipeline.process)
        pipeline.process = process
        worker = NormalizationWorker(settings, db, pipeline)
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(worker.run, stop)
            try:
                wait_until(lambda: state_for(raw, raw_id).status == "COMPLETED")
            finally:
                stop.set()
            task.result(timeout=5)
    row = state_for(raw, raw_id)
    assert (row.processing_run_id, row.processing_unit_id) == (
        claim.identity.run_id,
        claim.identity.unit_id,
    )
    assert row.quality_decision == "READY"
    if committed:
        process.assert_not_called()
        assert row.normalized_event_id == event.event_id and row.attempt_count == 1
        assert "RECOVERED_COMMIT" in row.diagnostics
    else:
        process.assert_called_once()
        assert row.attempt_count == 2
    with db.read_only() as connection:
        assert connection.execute(
            "SELECT count(*) FROM normalized_events"
        ).fetchone() == (1,)


def test_snapshot_change_fails_interrupted_identity(archive):
    db, raw, seed = archive
    raw_id = seed()
    state = NormalizationStateRepository(db)
    original = state.claim(raw_id, NOW, "a" * 64)
    pipeline = Mock(snapshot_sha256="b" * 64)
    stop = Event()
    worker = NormalizationWorker(
        Settings(_env_file=None, normalization_idle_ms=10), db, pipeline
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(worker.run, stop)
        try:
            wait_until(lambda: state_for(raw, raw_id).status == "FAILED")
        finally:
            stop.set()
        task.result(timeout=5)
    row = state_for(raw, raw_id)
    assert row.processing_run_id == original.identity.run_id
    assert row.diagnostics == ("NORMALIZATION_SNAPSHOT_CONFLICT",)
    pipeline.process.assert_not_called()


def test_migration_from_v3_keeps_pending_and_raw_evidence(tmp_path):
    db = SQLiteDatabase(tmp_path / "upgrade.sqlite3")
    directory = tmp_path / "old"
    directory.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql"))[:3]:
        copyfile(path, directory / path.name)
    assert migrate(db, directory) == (1, 2, 3)
    _, _, context = provision(db)
    repo = RawRepository(db)
    raw_id = persist(repo, context).receipt.raw_record_id
    before = ARCHIVE["read_snapshot"](repo, [raw_id])
    assert migrate(db) == tuple(range(4, 11))
    assert ARCHIVE["read_snapshot"](repo, [raw_id]) == before
    assert migrate(db) == ()
    with db.read_only() as connection:
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()
