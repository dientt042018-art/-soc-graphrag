from dataclasses import dataclass

from confluent_kafka import Consumer, KafkaException, TopicPartition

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
    def __init__(self, settings: Settings, *, group_id: str | None = None) -> None:
        self._client: Consumer | None = Consumer({
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "group.id": settings.kafka_consumer_group_id if group_id is None else group_id,
            "allow.auto.create.topics": False,
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "auto.offset.reset": "error",
            "socket.timeout.ms": round(settings.kafka_metadata_timeout_s * 1000),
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
