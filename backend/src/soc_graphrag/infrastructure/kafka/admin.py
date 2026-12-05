from dataclasses import dataclass

from confluent_kafka import KafkaException, TopicCollection
from confluent_kafka.admin import AdminClient

from soc_graphrag.core.config import Settings

from .errors import (
    BrokerUnavailable,
    KafkaTimeout,
    TopicUnavailable,
    exception_error,
    operation_error,
)


@dataclass(frozen=True, slots=True)
class BrokerMetadata:
    cluster_id: str | None
    broker_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class TopicIdentity:
    cluster_id: str
    topic_id: str
    partitions: frozenset[int]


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

    def topic_identity(self, topic: str) -> TopicIdentity:
        cluster_id = self._metadata().cluster_id
        try:
            request = self._client.describe_topics(TopicCollection([topic]), request_timeout=self._timeout)
            description = request[topic].result(self._timeout + 0.25)
        except KafkaException as exc:
            raise exception_error("Kafka topic identity", exc) from exc
        except TimeoutError:
            raise KafkaTimeout("Kafka topic identity deadline elapsed") from None
        topic_id = str(description.topic_id) if description.topic_id is not None else ""
        if (not cluster_id or not topic_id or topic_id == "AAAAAAAAAAAAAAAAAAAAAA"
                or description.name != topic or not description.partitions):
            raise TopicUnavailable("Broker did not verify an incarnation for the requested topic")
        return TopicIdentity(cluster_id, topic_id, frozenset(partition.id for partition in description.partitions))
