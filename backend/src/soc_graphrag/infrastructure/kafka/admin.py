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
from .topic_metadata import read_topic_metadata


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
        self._bootstrap = settings.kafka_bootstrap_servers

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
        # Retain the SDK cluster/partition check, but obtain the incarnation
        # from the broker's 16-byte UUID, not the Windows native conversion.
        metadata = self._metadata()
        sdk_topic = metadata.topics.get(topic)
        if sdk_topic is None:
            raise TopicUnavailable(f"Topic {topic!r} is absent from broker metadata")
        if sdk_topic.error is not None:
            raise operation_error(f"Metadata for topic {topic!r}", sdk_topic.error)
        cluster_id, topic_id, partitions = read_topic_metadata(self._bootstrap, topic, self._timeout)
        if cluster_id != metadata.cluster_id or partitions != frozenset(sdk_topic.partitions):
            raise TopicUnavailable("SDK and wire metadata disagree on cluster or partitions")
        return TopicIdentity(cluster_id, topic_id, partitions)
