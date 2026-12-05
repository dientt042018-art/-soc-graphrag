from dataclasses import dataclass

from confluent_kafka import KafkaException
from confluent_kafka.admin import AdminClient

from soc_graphrag.core.config import Settings

from .errors import (
    BrokerUnavailable,
    TopicUnavailable,
    exception_error,
    operation_error,
)


@dataclass(frozen=True, slots=True)
class BrokerMetadata:
    cluster_id: str | None
    broker_ids: tuple[int, ...]


class KafkaAdmin:
    def __init__(self, settings: Settings) -> None:
        self._client = AdminClient({"bootstrap.servers": settings.kafka_bootstrap_servers})
        self._timeout = settings.kafka_metadata_timeout_s

    def _metadata(self):
        try:
            # A topic-scoped metadata request can auto-create an unknown topic on some brokers.
            metadata = self._client.list_topics(timeout=self._timeout)
        except KafkaException as exc:
            raise exception_error("Kafka metadata request", exc) from exc
        if not metadata.brokers:
            raise BrokerUnavailable("Kafka metadata did not include any brokers")
        return metadata

    def broker_metadata(self) -> BrokerMetadata:
        metadata = self._metadata()
        return BrokerMetadata(metadata.cluster_id, tuple(sorted(metadata.brokers)))

    def topic_partition_count(self, topic: str) -> int:
        metadata = self._metadata().topics.get(topic)
        if metadata is None:
            raise TopicUnavailable(f"Topic {topic!r} is absent from broker metadata")
        if metadata.error is not None:
            raise operation_error(f"Metadata for topic {topic!r}", metadata.error)
        return len(metadata.partitions)
