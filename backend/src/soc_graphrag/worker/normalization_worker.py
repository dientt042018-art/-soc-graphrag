"""Run a single local normalization worker against an existing SOC SQLite database."""

import argparse
import logging
import signal
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.file_lock import (
    FileLockUnavailable,
    exclusive_file_lock,
)
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.normalization.mapping import MappingRegistry
from soc_graphrag.modules.normalization.models import Outcome, PipelineResult, Stage
from soc_graphrag.modules.normalization.pipeline import NormalizationPipeline
from soc_graphrag.modules.normalization.state import Claim, NormalizationStateRepository
from soc_graphrag.modules.normalized_storage import (
    NormalizedEventRepository,
    NormalizedStorageService,
)
from soc_graphrag.modules.raw_ingestion.errors import (
    RawIntegrityError,
    RawStorageUnavailable,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository

logger = logging.getLogger(__name__)


class NormalizationWorkerActive(RuntimeError):
    """Another worker holds the local OS lock."""


@contextmanager
def _worker_lock(database: Path) -> Iterator[None]:
    path = database.resolve()
    if not path.is_file():
        raise FileNotFoundError("Normalization requires an existing SQLite database")
    try:
        with exclusive_file_lock(path.with_name(path.name + ".normalization.lock")):
            yield
    except FileLockUnavailable as exc:
        raise NormalizationWorkerActive(
            "Normalization worker lock could not be acquired"
        ) from exc


class NormalizationWorker:
    def __init__(
        self,
        settings: Settings,
        database: SQLiteDatabase,
        pipeline: NormalizationPipeline,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._settings = settings
        self._pipeline = pipeline
        self._state = NormalizationStateRepository(database)
        self._raw = RawRepository(database)
        self._clock = clock

    def run(self, stop: Event) -> None:
        with _worker_lock(self._state.database.path):
            self._state.recover(
                self._clock(), self._settings.normalization_retry_limit + 1
            )
            while not stop.is_set():
                available = self._state.available(
                    self._clock(), self._settings.normalization_batch_size
                )
                if not available:
                    stop.wait(self._settings.normalization_idle_ms / 1000)
                    continue
                for raw_id in available:
                    if stop.is_set():
                        break
                    claim = self._state.claim(
                        raw_id, self._clock(), self._pipeline.snapshot_sha256
                    )
                    if claim is not None:
                        self._finish(claim, self._process(claim))

    def _process(self, claim: Claim) -> PipelineResult:
        if claim.snapshot_sha256 != self._pipeline.snapshot_sha256:
            return PipelineResult(
                Stage.CLAIM, Outcome.FAILED, ("NORMALIZATION_SNAPSHOT_CONFLICT",)
            )
        try:
            with self._raw.read() as reader:
                raw = reader.get_raw_record(claim.raw_id)
        except RawStorageUnavailable:
            return PipelineResult(
                Stage.READ, Outcome.RETRY, ("RAW_STORAGE_UNAVAILABLE",)
            )
        except RawIntegrityError as exc:
            return PipelineResult(Stage.READ, Outcome.FAILED, (exc.code.value,))
        if raw is None:
            return PipelineResult(Stage.READ, Outcome.FAILED, ("RAW_RECORD_MISSING",))
        try:
            return self._pipeline.process(raw, claim.identity)
        except Exception as exc:
            logger.error(
                "Normalization failed for raw record %s (%s)",
                claim.raw_id,
                type(exc).__name__,
            )
            return PipelineResult(
                Stage.CLAIM, Outcome.FAILED, ("UNEXPECTED_NORMALIZATION_ERROR",)
            )

    def _finish(self, claim: Claim, result: PipelineResult) -> None:
        now = self._clock()
        status = result.outcome.value
        diagnostics = result.diagnostics
        retry_at = None
        if result.outcome is Outcome.RETRY:
            if claim.attempt_count <= self._settings.normalization_retry_limit:
                status = "RETRY_WAIT"
                delay = min(
                    self._settings.normalization_max_retry_s,
                    self._settings.normalization_initial_retry_s
                    * 2 ** (claim.attempt_count - 1),
                )
                retry_at = now + timedelta(seconds=delay)
            else:
                status = "FAILED"
                diagnostics += ("RETRY_LIMIT_EXHAUSTED",)
        event = result.persistence.event if result.persistence is not None else None
        quality = result.quality_decision
        self._state.finish(
            claim,
            now,
            status=status,
            stage=result.stage.value,
            diagnostics=diagnostics,
            quality_decision=claim.quality_decision
            if quality == "NOT_EVALUATED"
            else quality,
            event_id=event.event_id if event is not None else None,
            next_retry_at=retry_at,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--allow-draft", action="store_true", help="Opt in to draft mapping evaluation"
    )
    args = parser.parse_args()
    settings = Settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(message)s"
    )
    stop = Event()

    def request_stop(_signum, _frame):
        stop.set()

    signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        signals.append(signal.SIGBREAK)
    previous = {signum: signal.signal(signum, request_stop) for signum in signals}
    try:
        database = SQLiteDatabase(settings.sqlite_database)
        pipeline = NormalizationPipeline(
            MappingRegistry.from_directory(allow_draft=args.allow_draft),
            NormalizedStorageService(NormalizedEventRepository(database)),
        )
        NormalizationWorker(settings, database, pipeline).run(stop)
    except sqlite3.Error:
        logger.error(
            "Normalization SQLite startup or state update failed. Check migration 0004 and database access."
        )
        raise SystemExit(1) from None
    except (OSError, ValueError, RuntimeError) as exc:
        logger.error("Normalization worker stopped (%s): %s", type(exc).__name__, exc)
        raise SystemExit(1) from None
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


if __name__ == "__main__":
    main()
