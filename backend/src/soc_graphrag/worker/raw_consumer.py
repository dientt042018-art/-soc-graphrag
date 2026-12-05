import logging
from collections import Counter
from collections.abc import Callable
from threading import Event
from time import monotonic

from pydantic import ValidationError

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka.admin import KafkaAdmin
from soc_graphrag.infrastructure.kafka.consumer import KafkaConsumer, KafkaRecord
from soc_graphrag.infrastructure.kafka.errors import (
    KafkaAdapterError,
    KafkaOffsetUnavailable,
)
from soc_graphrag.modules.acquisition.contracts import (
    IngestionError,
    InternalEnvelope,
    build_partition_key,
    deserialize_envelope,
)
from soc_graphrag.modules.raw_ingestion.errors import IntegrityCode, RawIntegrityError
from soc_graphrag.modules.raw_ingestion.models import (
    MAX_OFFSET,
    KafkaCoordinates,
    KafkaStreamIdentity,
    PersistenceStatus,
    QuarantineReason,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository, RawTransaction

logger = logging.getLogger(__name__)


class WorkerStopped(RuntimeError):
    """A safe operational error. The worker must stop before advancing more offsets."""


def _record_size(record: KafkaRecord) -> int:
    return (len(record.key or b"") + len(record.value or b"")
            + sum(len(name.encode("utf-8")) + len(value or b"") for name, value in record.headers or ()))


def _prepare(record: KafkaRecord) -> InternalEnvelope | QuarantineReason:
    if record.value is None:
        logger.debug("Raw quarantine classification: tombstone")
        return QuarantineReason.MALFORMED_ENVELOPE
    try:
        envelope = deserialize_envelope(record.value)
    except IngestionError as exc:
        logger.debug("Raw quarantine classification: %s", exc.code.value)
        return QuarantineReason.MALFORMED_ENVELOPE
    if record.key != build_partition_key(envelope.environment_id, envelope.source_id):
        return QuarantineReason.INVALID_PARTITION_KEY
    return envelope


def _persist(transaction: RawTransaction, stream: KafkaStreamIdentity, record: KafkaRecord,
             prepared: InternalEnvelope | QuarantineReason) -> PersistenceStatus:
    if isinstance(prepared, QuarantineReason):
        return transaction.persist_quarantine(stream, record, prepared).status
    try:
        return transaction.persist_validated(stream, record, prepared).status
    except RawIntegrityError as exc:
        if exc.code is not IntegrityCode.SOURCE_CONTEXT:
            raise
    return transaction.persist_quarantine(stream, record, QuarantineReason.INVALID_SOURCE_CONTEXT).status


class RawConsumerWorker:
    """One owner for subscribe, poll, assignment, commit and close."""

    def __init__(
        self, settings: Settings, repository: RawRepository, *,
        consumer_factory: Callable[[], KafkaConsumer] | None = None, admin: KafkaAdmin | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self._factory = consumer_factory or (lambda: KafkaConsumer(settings, managed_offsets=True))
        self._admin = admin
        self._clock = clock
        self._epoch = 0
        self._next: dict[int, int] = {}
        self._verified_at = float("-inf")
        self._last_poll = float("-inf")
        self._running = False
        self.stats: Counter[str] = Counter()

    def _verify(self) -> frozenset[int]:
        assert self._admin is not None
        try:
            observed = self._admin.topic_identity(self.settings.kafka_raw_topic)
        except KafkaAdapterError:
            raise WorkerStopped("Kafka stream identity unavailable") from None
        if (observed.cluster_id, observed.topic_id) != (self._stream.cluster_id, self._stream.topic_incarnation):
            raise WorkerStopped("Kafka stream identity changed or does not match configuration")
        self._verified_at = self._clock()
        return observed.partitions

    def _revoke(self) -> None:
        self._epoch += 1
        self._next.clear()

    def _resolve(self, consumer: KafkaConsumer, partitions: frozenset[int]) -> dict[int, int]:
        self._revoke()
        if not partitions <= self._verify():
            raise WorkerStopped("Kafka assigned a partition outside the verified topic")
        topic = self.settings.kafka_raw_topic
        committed = consumer.committed_offsets(topic, partitions) if partitions else {}
        bounds = {partition: consumer.watermarks(topic, partition) for partition in partitions}
        starts = {}
        with self.repository.read() as reader:
            for partition, offset in sorted(committed.items()):
                low, high = bounds[partition]
                if offset is None:
                    has_history = reader.latest_receipt_offset(self._stream, topic, partition) is not None
                    if not self.settings.raw_worker_allow_bootstrap or has_history or low != 0:
                        raise WorkerStopped("Missing Kafka offset requires explicit recovery or verified bootstrap")
                    starts[partition] = 0
                    continue
                if not low <= offset <= high:
                    raise WorkerStopped("Kafka offset out of range or retention gap")
                if offset:
                    anchor = KafkaCoordinates(stream=self._stream, topic=topic, partition=partition, offset=offset - 1)
                    if reader.get_receipt(anchor) is None:
                        raise WorkerStopped("Committed Kafka offset has no matching durable receipt")
                starts[partition] = offset
        self._next = starts.copy()
        return starts

    def _collect(self, consumer: KafkaConsumer, stop: Event) -> tuple[list[KafkaRecord], dict[int, int]]:
        topic = self.settings.kafka_raw_topic
        window = self.settings.raw_worker_batch_window_ms / 1000
        batch: list[KafkaRecord] = []
        gaps: dict[int, int] = {}
        size = 0
        epoch = self._epoch
        deadline = self._clock() + window
        while not stop.is_set():
            remaining = deadline - self._clock()
            if remaining <= 0:
                break
            self._last_poll = self._clock()
            record = consumer.poll(min(window, remaining))
            if batch and epoch != self._epoch:
                raise WorkerStopped("Kafka assignment changed while collecting a batch")
            if record is None:
                break
            if not batch:
                epoch = self._epoch
                deadline = self._clock() + window
            previous = self._next.get(record.partition)
            if (record.topic != topic or previous is None or record.offset < previous or record.offset >= MAX_OFFSET):
                raise WorkerStopped("Kafka record outside its assigned partition or offset order")
            if record.offset > previous:
                gaps.setdefault(record.partition, previous)
            self._next[record.partition] = record.offset + 1
            batch.append(record)
            size += _record_size(record)
            if len(batch) >= self.settings.raw_worker_batch_size or size >= self.settings.raw_worker_batch_bytes:
                break
        return batch, gaps

    def _commit(self, consumer: KafkaConsumer, last: dict[int, KafkaRecord]) -> None:
        topic = self.settings.kafka_raw_topic
        for partition, record in sorted(last.items()):
            if (partition not in self._verify() or not consumer.owns(topic, {partition})
                    or self._clock() - self._last_poll >= self.settings.raw_worker_max_poll_interval_ms / 1000):
                raise WorkerStopped("Kafka ownership or poll budget lost; durable batch left for redelivery")
            try:
                if consumer.commit(record) != record.offset + 1:
                    raise KafkaAdapterError("Unexpected Kafka commit acknowledgement")
            except KafkaAdapterError:
                self.stats["offset_commit_failure"] += 1
                logger.error("Raw offset commit unconfirmed partition=%d next=%d", partition, record.offset + 1)
                raise WorkerStopped("Kafka commit outcome unconfirmed; reconcile broker offsets and SQLite receipts") \
                    from None

    def _process(self, consumer: KafkaConsumer, batch: list[KafkaRecord], gaps: dict[int, int]) -> None:
        last = {record.partition: record for record in batch}
        topic = self.settings.kafka_raw_topic
        try:
            if not last.keys() <= self._verify() or not consumer.owns(topic, set(last)):
                raise WorkerStopped("Collected records no longer belong to the verified assignment")
            for partition, expected in gaps.items():
                if consumer.watermarks(topic, partition)[0] > expected:
                    raise WorkerStopped("Kafka retention gap while collecting records")
            prepared = [_prepare(record) for record in batch]
            with self.repository.transaction() as transaction:
                outcomes = [_persist(transaction, self._stream, record, item)
                            for record, item in zip(batch, prepared, strict=True)]
        except Exception:
            self.stats["batch_failure"] += 1
            raise
        self.stats.update(outcome.value for outcome in outcomes)
        logger.info("Raw batch durable records=%d outcomes=%s", len(batch), dict(Counter(x.value for x in outcomes)))
        self._commit(consumer, last)

    def run(self, stop: Event) -> None:
        if self._running:
            raise WorkerStopped("Raw worker already has an owner")
        self._running = True
        self._revoke()
        try:
            self._run(stop)
        finally:
            self._running = False
            logger.info("Raw worker counters %s", dict(self.stats))

    def _run(self, stop: Event) -> None:
        try:
            self._stream = KafkaStreamIdentity(
                cluster_id=self.settings.raw_worker_cluster_id, topic_incarnation=self.settings.raw_worker_topic_id,
            )
        except ValidationError:
            raise WorkerStopped("Raw worker requires verified cluster and topic IDs in Settings") from None
        if self._admin is None:
            self._admin = KafkaAdmin(self.settings)
        self._verify()
        if stop.is_set():
            return
        consumer = self._factory()
        try:
            consumer.subscribe_managed(self.settings.kafka_raw_topic, lambda parts: self._resolve(consumer, parts),
                                       self._revoke)
            while not stop.is_set():
                if self._clock() - self._verified_at >= self.settings.raw_worker_identity_interval_s:
                    self._verify()
                batch, gaps = self._collect(consumer, stop)
                if batch:
                    self._process(consumer, batch, gaps)
        except KafkaOffsetUnavailable:
            raise WorkerStopped("Kafka offset unavailable; offset reset requires explicit recovery") from None
        finally:
            try:
                consumer.close()
            except KafkaAdapterError:
                raise WorkerStopped("Raw consumer shutdown did not complete") from None
