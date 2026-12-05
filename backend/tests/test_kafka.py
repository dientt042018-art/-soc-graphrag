from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from confluent_kafka import OFFSET_INVALID, KafkaError, KafkaException, TopicPartition
from pydantic import ValidationError

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka import admin, consumer, producer
from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord
from soc_graphrag.infrastructure.kafka.errors import (
    BrokerUnavailable,
    KafkaBufferFull,
    KafkaDeliveryError,
    KafkaDeliveryTimeout,
    KafkaOffsetUnavailable,
    KafkaShutdownTimeout,
    KafkaTimeout,
    TopicUnavailable,
)


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


def test_default_consumer_group_matches_ingestion_baseline(monkeypatch):
    monkeypatch.delenv("SOC_KAFKA_CONSUMER_GROUP_ID", raising=False)
    assert Settings(_env_file=None).kafka_consumer_group_id == "soc-raw-ingestion-v1"


def test_delivery_result_is_nonblocking_and_checks_owner(monkeypatch, settings):
    native = Mock()
    monkeypatch.setattr(producer, "Producer", Mock(return_value=native))
    client = producer.KafkaProducer(settings)
    other = producer.KafkaProducer(settings)
    delivery = client.enqueue("topic", b"key", b"value")
    assert client.delivery_result(delivery) is None
    native.poll.assert_not_called()
    with pytest.raises(ValueError, match="different Kafka producer"):
        other.delivery_result(delivery)
    callback = native.produce.call_args.kwargs["on_delivery"]
    callback(None, Mock(topic=lambda: "topic", partition=lambda: 1, offset=lambda: 5))
    assert client.delivery_result(delivery) == producer.DeliveryMetadata("topic", 1, 5)
    native.poll.assert_not_called()


def test_managed_consumer_sets_explicit_start_and_fences_revoked_partitions(monkeypatch, settings):
    native = Mock()
    factory = Mock(return_value=native)
    monkeypatch.setattr(consumer, "Consumer", factory)
    adapter = consumer.KafkaConsumer(settings, managed_offsets=True)
    resolve = Mock(return_value={0: 5})
    revoke = Mock()
    adapter.subscribe_managed("test", resolve, revoke)
    callbacks = native.subscribe.call_args.kwargs
    callbacks["on_assign"](native, [TopicPartition("test", 0)])
    resolve.assert_called_once_with(frozenset({0}))
    assert native.assign.call_args.args[0][0].offset == 5
    callbacks["on_revoke"](native, [TopicPartition("test", 0)])
    callbacks["on_lost"](native, [TopicPartition("test", 0)])
    assert revoke.call_count == 2
    config = factory.call_args.args[0]
    assert config["auto.offset.reset"] == "error"
    assert not config["enable.auto.commit"] and not config["enable.auto.offset.store"]
    native.committed.return_value = [TopicPartition("test", 0, OFFSET_INVALID), TopicPartition("test", 1, 7)]
    assert adapter.committed_offsets("test", frozenset({0, 1})) == {0: None, 1: 7}
    native.get_watermark_offsets.return_value = (0, 11)
    assert adapter.watermarks("test", 0) == (0, 11)


def test_settings_read_soc_kafka_environment(monkeypatch):
    monkeypatch.setenv("SOC_KAFKA_BOOTSTRAP_SERVERS", " 127.0.0.1:19092 ")
    monkeypatch.setenv("SOC_KAFKA_RAW_TOPIC", "test-raw")
    monkeypatch.setenv("SOC_KAFKA_PRODUCER_CLIENT_ID", "test-producer")
    monkeypatch.setenv("SOC_KAFKA_CONSUMER_GROUP_ID", "test-group")
    monkeypatch.setenv("SOC_KAFKA_DELIVERY_TIMEOUT_MS", "1500")
    monkeypatch.setenv("SOC_KAFKA_METADATA_TIMEOUT_S", "0.5")
    settings = Settings(_env_file=None)
    assert settings.kafka_bootstrap_servers == "127.0.0.1:19092"
    assert settings.kafka_raw_topic == "test-raw"
    assert settings.kafka_producer_client_id == "test-producer"
    assert settings.kafka_consumer_group_id == "test-group"
    assert settings.kafka_delivery_timeout_ms == 1500
    assert settings.kafka_metadata_timeout_s == 0.5


@pytest.mark.parametrize("values", [
    {"kafka_bootstrap_servers": " "},
    {"kafka_delivery_timeout_ms": 0},
    {"kafka_metadata_timeout_s": float("inf")},
])
def test_settings_reject_invalid_kafka_configuration(values):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


def test_admin_uses_bounded_cluster_metadata_without_topic_autocreation(monkeypatch, settings):
    native = Mock()
    native.list_topics.return_value = SimpleNamespace(
        cluster_id="cluster", brokers={3: object(), 1: object()},
        topics={"topic": SimpleNamespace(error=None, partitions={0: object(), 1: object()})},
    )
    monkeypatch.setattr(admin, "AdminClient", Mock(return_value=native))
    client = admin.KafkaAdmin(settings)
    assert client.broker_metadata() == admin.BrokerMetadata("cluster", (1, 3))
    assert client.topic_partition_count("topic") == 2
    with pytest.raises(TopicUnavailable):
        client.topic_partition_count("missing")
    assert native.list_topics.call_count == 3
    assert all(call.kwargs == {"timeout": settings.kafka_metadata_timeout_s}
               and not call.args for call in native.list_topics.call_args_list)


@pytest.mark.parametrize(("code", "expected"), [
    (KafkaError._TRANSPORT, BrokerUnavailable),
    (KafkaError._TIMED_OUT, KafkaTimeout),
])
def test_admin_distinguishes_transport_and_timeout(monkeypatch, settings, code, expected):
    native = Mock()
    native.list_topics.side_effect = KafkaException(KafkaError(code))
    monkeypatch.setattr(admin, "AdminClient", Mock(return_value=native))
    with pytest.raises(expected) as exc:
        admin.KafkaAdmin(settings).broker_metadata()
    assert exc.value.error.code() == code


def test_producer_enqueue_then_delivery_callback_without_flush(monkeypatch, settings):
    factory = Mock()
    native = factory.return_value
    monkeypatch.setattr(producer, "Producer", factory)
    client = producer.KafkaProducer(settings)
    config = factory.call_args.args[0]
    assert config["acks"] == "all" and config["enable.idempotence"] is True
    assert config["delivery.timeout.ms"] == settings.kafka_delivery_timeout_ms
    delivery = client.enqueue("topic", b"key", b"\xff")
    assert not delivery.done
    args = native.produce.call_args.kwargs
    assert (args["key"], args["value"]) == (b"key", b"\xff")

    def poll(timeout):
        assert 0 <= timeout <= 0.1
        args["on_delivery"](None, Mock(topic=lambda: "topic", partition=lambda: 1, offset=lambda: 7))
        return 1

    native.poll.side_effect = poll
    assert client.wait_for_delivery(delivery) == producer.DeliveryMetadata("topic", 1, 7)
    native.flush.assert_not_called()


def test_producer_timeout_does_not_discard_late_delivery_or_resend(monkeypatch, settings):
    native = Mock()
    monkeypatch.setattr(producer, "Producer", Mock(return_value=native))
    client = producer.KafkaProducer(settings)
    delivery = client.enqueue("topic", b"key", b"value")
    with pytest.raises(KafkaDeliveryTimeout):
        client.wait_for_delivery(delivery, 0)
    assert not delivery.done
    callback = native.produce.call_args.kwargs["on_delivery"]
    callback(None, Mock(topic=lambda: "topic", partition=lambda: 0, offset=lambda: 3))
    assert client.wait_for_delivery(delivery).offset == 3
    assert native.produce.call_count == 1


def test_producer_maps_callback_error_and_buffer_full(monkeypatch, settings):
    native = Mock()
    monkeypatch.setattr(producer, "Producer", Mock(return_value=native))
    client = producer.KafkaProducer(settings)
    delivery = client.enqueue("topic", b"key", b"value")
    callback = native.produce.call_args.kwargs["on_delivery"]
    callback(KafkaError(KafkaError._MSG_TIMED_OUT), None)
    with pytest.raises(KafkaDeliveryError) as exc:
        client.wait_for_delivery(delivery)
    assert exc.value.error.code() == KafkaError._MSG_TIMED_OUT
    native.produce.side_effect = BufferError
    with pytest.raises(KafkaBufferFull):
        client.enqueue("topic", b"key", b"value")


def test_producer_shutdown_is_bounded_and_can_finish_after_timeout(monkeypatch, settings):
    native = Mock()
    native.flush.side_effect = [2, 0]
    monkeypatch.setattr(producer, "Producer", Mock(return_value=native))
    client = producer.KafkaProducer(settings)
    with pytest.raises(KafkaShutdownTimeout) as exc:
        client.close(0.01)
    assert exc.value.pending == 2
    with pytest.raises(RuntimeError, match="closing or closed"):
        client.enqueue("topic", b"key", b"value")
    client.close(0.02)
    client.close(0.02)
    assert [call.args for call in native.flush.call_args_list] == [(0.01,), (0.02,)]


def test_consumer_preserves_bytes_and_headers_and_only_commits_explicitly(monkeypatch, settings):
    factory = Mock()
    native = factory.return_value
    headers = [("dup", b"\xff"), ("dup", None)]
    native.poll.return_value = Mock(
        error=lambda: None, topic=lambda: "topic", partition=lambda: 0, offset=lambda: 12,
        key=lambda: b"\xfe", value=lambda: None, headers=lambda: headers,
    )
    monkeypatch.setattr(consumer, "Consumer", factory)
    client = consumer.KafkaConsumer(settings, group_id="test-group")
    config = factory.call_args.args[0]
    assert config["group.id"] == "test-group"
    assert config["enable.auto.commit"] is False
    assert config["enable.auto.offset.store"] is False
    assert config["auto.offset.reset"] == "error"
    client.assign("topic", 0, 12)
    record = client.poll(1.0)
    assert record == KafkaRecord("topic", 0, 12, b"\xfe", None, tuple(headers))
    native.commit.assert_not_called()
    native.store_offsets.assert_not_called()
    native.commit.return_value = [SimpleNamespace(topic="topic", partition=0, offset=13, error=None)]
    assert client.commit(record) == 13
    commit = native.commit.call_args.kwargs
    assert commit["asynchronous"] is False
    request = commit["offsets"][0]
    assert (request.topic, request.partition, request.offset) == ("topic", 0, 13)
    client.close()
    client.close()
    native.close.assert_called_once_with()
    assert native.commit.call_count == 1


def test_consumer_poll_timeout_and_invalid_offset_have_different_outcomes(monkeypatch, settings):
    native = Mock()
    native.poll.side_effect = [None, Mock(error=lambda: KafkaError(KafkaError._AUTO_OFFSET_RESET))]
    monkeypatch.setattr(consumer, "Consumer", Mock(return_value=native))
    client = consumer.KafkaConsumer(settings)
    assert client.poll(0.01) is None
    with pytest.raises(KafkaOffsetUnavailable):
        client.poll(0.01)
    client.close()
    native.commit.assert_not_called()
    native.assign.assert_not_called()


def test_consumer_commit_raises_on_partition_error(monkeypatch, settings):
    native = Mock()
    native.commit.return_value = [SimpleNamespace(error=KafkaError(KafkaError.REQUEST_TIMED_OUT))]
    monkeypatch.setattr(consumer, "Consumer", Mock(return_value=native))
    client = consumer.KafkaConsumer(settings)
    with pytest.raises(KafkaTimeout):
        client.commit(KafkaRecord("topic", 0, 4, b"key", b"value", None))
