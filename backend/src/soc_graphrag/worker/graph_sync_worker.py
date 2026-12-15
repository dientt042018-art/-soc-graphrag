"""Finite graph worker with signal-driven graceful shutdown."""

import signal
from threading import Event
from uuid import UUID

from soc_graphrag.modules.knowledge_graph.synchronization import GraphSyncService
from soc_graphrag.modules.knowledge_graph.synchronization.models import JobSummary


def run_graph_sync_worker(
    service: GraphSyncService, job_id: UUID, *, resume=False, retry_failed=False
) -> JobSummary:
    stop = Event()

    def request_stop(_signum, _frame):
        stop.set()

    signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        signals.append(signal.SIGBREAK)
    previous = {signum: signal.signal(signum, request_stop) for signum in signals}
    try:
        return service.run_job(job_id, stop, resume=resume, retry_failed=retry_failed)
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
