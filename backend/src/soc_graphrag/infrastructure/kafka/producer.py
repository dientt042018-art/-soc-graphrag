from dataclasses import dataclass
from time import monotonic

from confluent_kafka import KafkaError, KafkaException, Message, Producer

from soc_graphrag.core.config import Settings

from .errors import (
    KafkaBufferFull,
    KafkaDeliveryError,
    KafkaDeliveryTimeout,
    KafkaShutdownTimeout,
    exception_error,
    finite_timeout,
)


@dataclass(frozen=True, slots=True)
class DeliveryMetadata:
    topic: str
    partition: int
    offset: int


class Delivery:
    """One locally enqueued message, resolved by a producer delivery callback."""

    def __init__(self, owner: object) -> None:
        self._owner = owner
        self._metadata: DeliveryMetadata | None = None
        self._error: KafkaError | None = None

    @property
    def done(self) -> bool:
        return self._metadata is not None or self._error is not None

    def _complete(self, error: KafkaError | None, message: Message) -> None:
        if error is not None:
            self._error = error
        else:
            self._metadata = DeliveryMetadata(message.topic(), message.partition(), message.offset())


class KafkaProducer:
    """Poll-based producer for use by one application caller at a time."""

    def __init__(self, settings: Settings) -> None:
        self._client: Producer | None = Producer({
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "client.id": settings.kafka_producer_client_id,
            "allow.auto.create.topics": False,
            "acks": "all",
            "enable.idempotence": True,
            "delivery.timeout.ms": settings.kafka_delivery_timeout_ms,
        })
        self._timeout = settings.kafka_delivery_timeout_ms / 1000
        self._identity = object()
        self._closing = False

    def enqueue(
        self, topic: str, key: bytes, value: bytes, *, headers: list[tuple[str, bytes | None]] | None = None
    ) -> Delivery:
        if self._closing or self._client is None:
            raise RuntimeError("Kafka producer is closing or closed")
        if not isinstance(key, bytes) or not isinstance(value, bytes):
            raise TypeError("Kafka producer key and value must be bytes")
        delivery = Delivery(self._identity)
        try:
            self._client.produce(topic, key=key, value=value, headers=headers, on_delivery=delivery._complete)
        except BufferError as exc:
            raise KafkaBufferFull("Kafka producer buffer is full. This message was not queued.") from exc
        except KafkaException as exc:
            raise exception_error("Kafka enqueue", exc) from exc
        return delivery

    def poll(self, timeout_s: float = 0) -> int:
        if self._client is None:
            raise RuntimeError("Kafka producer is closed")
        timeout = finite_timeout(timeout_s)
        try:
            return self._client.poll(timeout)
        except KafkaException as exc:
            raise exception_error("Kafka producer poll", exc) from exc

    def wait_for_delivery(self, delivery: Delivery, timeout_s: float | None = None) -> DeliveryMetadata:
        if delivery._owner is not self._identity:
            raise ValueError("Delivery belongs to a different Kafka producer")
        deadline = monotonic() + finite_timeout(self._timeout if timeout_s is None else timeout_s)
        while not delivery.done:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise KafkaDeliveryTimeout("Kafka delivery was not confirmed before the caller deadline")
            self.poll(min(remaining, 0.1))
        metadata = self.delivery_result(delivery)
        assert metadata is not None
        return metadata

    def delivery_result(self, delivery: Delivery) -> DeliveryMetadata | None:
        """Read the callback result without polling or blocking the owner thread."""
        if delivery._owner is not self._identity:
            raise ValueError("Delivery belongs to a different Kafka producer")
        if delivery._error is not None:
            raise KafkaDeliveryError(f"Kafka delivery failed ({delivery._error.name()})", delivery._error)
        return delivery._metadata

    def close(self, timeout_s: float | None = None) -> None:
        """Drain once. On timeout reject new sends while allowing poll and a later close."""
        if self._client is None:
            return
        timeout = finite_timeout(self._timeout if timeout_s is None else timeout_s)
        self._closing = True
        try:
            pending = self._client.flush(timeout)
        except KafkaException as exc:
            raise exception_error("Kafka producer shutdown", exc) from exc
        if pending:
            raise KafkaShutdownTimeout(pending)
        self._client = None
