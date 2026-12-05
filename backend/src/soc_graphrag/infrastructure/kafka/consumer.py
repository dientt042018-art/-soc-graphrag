from collections.abc import Callable
from dataclasses import dataclass

from confluent_kafka import OFFSET_INVALID, Consumer, KafkaException, TopicPartition

from soc_graphrag.core.config import Settings

from .errors import KafkaAdapterError, exception_error, finite_timeout, operation_error


@dataclass(frozen=True, slots=True)
class KafkaRecord:
    topic: str
    partition: int
    offset: int
    key: bytes | None
    value: bytes | None
    headers: tuple[tuple[str, bytes | None], ...] | None


class KafkaConsumer:
    def __init__(self, settings: Settings, *, group_id: str | None = None, managed_offsets: bool = False) -> None:
        self._metadata_timeout = settings.kafka_metadata_timeout_s
        self._client: Consumer | None = Consumer({
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "group.id": settings.kafka_consumer_group_id if group_id is None else group_id,
            "allow.auto.create.topics": False,
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "auto.offset.reset": "error",
            "socket.timeout.ms": round(settings.kafka_metadata_timeout_s * 1000),
            **({
                "group.protocol": "classic",
                "partition.assignment.strategy": "range",
                "max.poll.interval.ms": settings.raw_worker_max_poll_interval_ms,
                "queued.max.messages.kbytes": 16_384,
                "fetch.max.bytes": 8_388_608,
            } if managed_offsets else {}),
        })

    def _open_client(self) -> Consumer:
        if self._client is None:
            raise RuntimeError("Kafka consumer is closed")
        return self._client

    def subscribe(self, topics: list[str]) -> None:
        try:
            self._open_client().subscribe(topics)
        except KafkaException as exc:
            raise exception_error("Kafka subscribe", exc) from exc

    def assign(self, topic: str, partition: int, offset: int) -> None:
        """Assign one partition at an explicit absolute offset."""
        if partition < 0 or offset < 0:
            raise ValueError("Kafka partition and absolute offset must be nonnegative")
        try:
            self._open_client().assign([TopicPartition(topic, partition, offset)])
        except KafkaException as exc:
            raise exception_error("Kafka assignment", exc) from exc

    def subscribe_managed(
        self, topic: str, resolve: Callable[[frozenset[int]], dict[int, int]], revoke: Callable[[], None],
    ) -> None:
        """Resolve absolute offsets on the owner during classic eager assignment."""
        def on_assign(consumer, partitions):
            if any(part.topic != topic for part in partitions):
                raise KafkaAdapterError("Unexpected Kafka assignment topic")
            starts = resolve(frozenset(part.partition for part in partitions))
            consumer.assign([TopicPartition(topic, p, offset) for p, offset in starts.items()])

        def on_revoke(_consumer, _partitions):
            revoke()

        try:
            self._open_client().subscribe([topic], on_assign=on_assign, on_revoke=on_revoke, on_lost=on_revoke)
        except KafkaException as exc:
            raise exception_error("Kafka subscribe", exc) from exc

    def committed_offsets(self, topic: str, partitions: frozenset[int]) -> dict[int, int | None]:
        try:
            results = self._open_client().committed(
                [TopicPartition(topic, p) for p in sorted(partitions)], timeout=self._metadata_timeout,
            )
        except KafkaException as exc:
            raise exception_error("Kafka committed offsets", exc) from exc
        offsets = {}
        for result in results:
            if result.error is not None:
                raise operation_error("Kafka committed offsets", result.error)
            if result.topic != topic or result.partition in offsets or (
                result.offset < 0 and result.offset != OFFSET_INVALID
            ):
                raise KafkaAdapterError("Invalid committed offset response")
            offsets[result.partition] = None if result.offset == OFFSET_INVALID else result.offset
        if offsets.keys() != partitions:
            raise KafkaAdapterError("Incomplete committed offset response")
        return offsets

    def watermarks(self, topic: str, partition: int) -> tuple[int, int]:
        try:
            result = self._open_client().get_watermark_offsets(
                TopicPartition(topic, partition), timeout=self._metadata_timeout, cached=False,
            )
        except KafkaException as exc:
            raise exception_error("Kafka watermarks", exc) from exc
        if result is None or not 0 <= result[0] <= result[1]:
            raise KafkaAdapterError("Invalid Kafka watermarks")
        return result

    def owns(self, topic: str, partitions: set[int]) -> bool:
        return {(topic, p) for p in partitions} <= {
            (entry.topic, entry.partition) for entry in self._open_client().assignment()
        }

    def poll(self, timeout_s: float) -> KafkaRecord | None:
        try:
            message = self._open_client().poll(finite_timeout(timeout_s))
        except KafkaException as exc:
            raise exception_error("Kafka consumer poll", exc) from exc
        if message is None:
            return None
        if (error := message.error()) is not None:
            raise operation_error("Kafka consumer poll", error)
        headers = message.headers()
        return KafkaRecord(
            message.topic(), message.partition(), message.offset(), message.key(), message.value(),
            None if headers is None else tuple(headers),
        )

    def commit(self, record: KafkaRecord) -> int:
        """Synchronously commit the next offset after a record the caller has processed."""
        if record.partition < 0 or record.offset < 0:
            raise ValueError("Kafka record must have a nonnegative partition and offset")
        next_offset = record.offset + 1
        try:
            offsets = self._open_client().commit(
                offsets=[TopicPartition(record.topic, record.partition, next_offset)], asynchronous=False
            )
        except KafkaException as exc:
            raise exception_error("Kafka offset commit", exc) from exc
        for offset in offsets or ():
            if offset.error is not None:
                raise operation_error("Kafka offset commit", offset.error)
            if (offset.topic, offset.partition, offset.offset) == (record.topic, record.partition, next_offset):
                return next_offset
        raise KafkaAdapterError("Kafka offset commit returned no confirmation for the requested partition and offset")

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except KafkaException as exc:
                raise exception_error("Kafka consumer shutdown", exc) from exc
            finally:
                self._client = None
