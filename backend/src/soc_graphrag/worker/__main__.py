import logging
import signal
from threading import Event, Thread

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.raw_ingestion.repository import RawRepository

from .raw_consumer import RawConsumerWorker, WorkerStopped

logger = logging.getLogger("soc_graphrag.worker")


def main() -> None:
    settings = Settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(message)s")
    stop = Event()
    finished = Event()

    def request_shutdown(_signum: int, _frame: object) -> None:
        stop.set()

    def observe_shutdown() -> None:
        stop.wait()
        if not finished.wait(settings.raw_worker_shutdown_warning_s):
            logger.error("Raw worker shutdown incomplete; owner has not exited")

    shutdown_signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        shutdown_signals.append(signal.SIGBREAK)
    previous = {signum: signal.signal(signum, request_shutdown) for signum in shutdown_signals}
    observer = Thread(target=observe_shutdown, name="raw-shutdown-observer", daemon=True)
    observer.start()
    try:
        logger.info("Raw worker starting")
        worker = RawConsumerWorker(settings, RawRepository(SQLiteDatabase(settings.sqlite_database)))
        worker.run(stop)
        logger.info("Worker stopped")
    except WorkerStopped as exc:
        logger.error("Raw worker stopped: %s", exc)
        raise SystemExit(1) from None
    except Exception as exc:
        logger.error("Raw worker stopped with %s", type(exc).__name__)
        raise SystemExit(1) from None
    finally:
        finished.set()
        stop.set()
        observer.join()
        for signum, handler in previous.items():
            signal.signal(signum, handler)


if __name__ == "__main__":
    main()
