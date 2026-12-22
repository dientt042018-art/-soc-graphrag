import asyncio
from collections.abc import Callable

from anyio import CapacityLimiter
from anyio.to_thread import run_sync

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka import DeliveryMetadata, KafkaAdmin
from soc_graphrag.infrastructure.kafka.coordinator import (
    CoordinatorState,
    ProducerCoordinator,
)
from soc_graphrag.modules.acquisition.service import AcquisitionService

type IngestionResult = tuple[str, DeliveryMetadata]


class AcquisitionRuntime:
    """Per-process gateway resources. Admission and task bookkeeping run on the ASGI loop."""

    def __init__(
        self, settings: Settings, service: AcquisitionService, coordinator: ProducerCoordinator, admin: KafkaAdmin,
    ) -> None:
        self.service = service
        self._coordinator = coordinator
        self._admin = admin
        self._topic = settings.kafka_raw_topic
        self.body_timeout_s = settings.acquisition_body_timeout_s
        self._capacity = settings.acquisition_request_capacity
        self._limiter = CapacityLimiter(self._capacity)
        self._in_use = 0
        self._open = True
        self._work: set[asyncio.Task[IngestionResult]] = set()
        self._probe: asyncio.Task[bool] | None = None

    def admit(self) -> bool:
        if not self._open or self._in_use >= self._capacity:
            return False
        self._in_use += 1
        return True

    def release(self) -> None:
        self._in_use -= 1

    def close_admission(self) -> None:
        self._open = False

    def start_ingestion(self, work: Callable[[], IngestionResult]) -> asyncio.Task[IngestionResult]:
        """Transfer an admitted slot to work that outlives a cancelled HTTP waiter."""
        task = asyncio.create_task(run_sync(work, limiter=self._limiter))
        self._work.add(task)
        task.add_done_callback(self._ingestion_done)
        return task

    def _ingestion_done(self, task: asyncio.Task[IngestionResult]) -> None:
        self._work.discard(task)
        self.release()
        if not task.cancelled():
            # A disconnected HTTP waiter may no longer be present to retrieve the exception.
            task.exception()

    def _probe_topic(self) -> bool:
        try:
            return self._admin.topic_partition_count(self._topic) > 0
        except Exception:
            return False

    async def is_ready(self) -> bool:
        if not self.is_accepting():
            return False
        return await self.is_topic_available() and self.is_accepting()

    async def is_topic_available(self) -> bool:
        """Share the existing coalesced read-only Kafka metadata check."""
        if self._probe is None or self._probe.done():
            self._probe = asyncio.create_task(run_sync(self._probe_topic))
        return await asyncio.shield(self._probe)

    def is_accepting(self) -> bool:
        return self._open and self._coordinator.health().state is CoordinatorState.RUNNING
