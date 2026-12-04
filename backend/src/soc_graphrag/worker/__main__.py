import logging
import signal
from threading import Event

from soc_graphrag.bootstrap import open_infrastructure
from soc_graphrag.core.config import Settings

logger = logging.getLogger("soc_graphrag.worker")


def main() -> None:
    settings = Settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(message)s")
    stop = Event()

    def request_shutdown(_signum: int, _frame: object) -> None:
        stop.set()

    shutdown_signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        shutdown_signals.append(signal.SIGBREAK)
    previous = {signum: signal.signal(signum, request_shutdown) for signum in shutdown_signals}
    try:
        with open_infrastructure(settings):
            logger.info("Worker started (%s)", settings.app_env)
            # A bounded wait lets Python dispatch Windows console signals.
            while not stop.wait(0.5):
                pass
        logger.info("Worker stopped")
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


if __name__ == "__main__":
    main()
