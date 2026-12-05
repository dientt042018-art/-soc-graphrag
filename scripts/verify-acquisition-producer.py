"""Read Kafka receipts back from the dedicated INT.03B test topic."""

import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic, sleep
from uuid import uuid4

from confluent_kafka import KafkaError, KafkaException, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic, OffsetSpec
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka.consumer import KafkaConsumer
from soc_graphrag.infrastructure.kafka.coordinator import ProducerCoordinator
from soc_graphrag.infrastructure.kafka.producer import DeliveryMetadata
from soc_graphrag.modules.acquisition.contracts import (
    build_envelope,
    build_partition_key,
    deserialize_envelope,
    serialize_envelope,
    validate_external_message,
)
from soc_graphrag.modules.acquisition.limits import MAX_RAW_PAYLOAD_BYTES
from soc_graphrag.modules.source_registry.service_models import AuthorizedSourceContext

TOPIC = "soc.test.int03b.v1"
RAW_TOPIC = "soc.raw.logs.v1"
PARTITION_COUNT = 3


@dataclass(frozen=True)
class Fixture:
    message_id: str
    context: AuthorizedSourceContext
    key: bytes = field(repr=False)
    value: bytes = field(repr=False)
    raw: bytes = field(repr=False)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def ensure_test_topic(admin: AdminClient) -> str:
    metadata = admin.list_topics(timeout=5)
    created = TOPIC not in metadata.topics
    if created:
        topics = admin.create_topics([NewTopic(TOPIC, num_partitions=PARTITION_COUNT, replication_factor=1)],
                                     operation_timeout=5, request_timeout=7)
        try:
            topics[TOPIC].result(8)
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise
            created = False

    deadline = monotonic() + 8
    while monotonic() < deadline:
        topic = admin.list_topics(timeout=3).topics.get(TOPIC)
        if topic is not None and topic.error is None:
            require(set(topic.partitions) == set(range(PARTITION_COUNT)), "Unexpected test topic partition count")
            require(all(len(part.replicas) == 1 for part in topic.partitions.values()), "Unexpected replication factor")
            if all(part.leader >= 0 for part in topic.partitions.values()):
                return "created" if created else "existing"
        sleep(0.2)
    raise RuntimeError("Test topic leaders were not available")


def raw_latest(admin: AdminClient) -> dict[int, int]:
    topic = admin.list_topics(timeout=5).topics.get(RAW_TOPIC)
    require(topic is not None and topic.error is None and len(topic.partitions) == PARTITION_COUNT,
            "Cannot verify raw topic offsets")
    offsets = admin.list_offsets({TopicPartition(RAW_TOPIC, partition): OffsetSpec.latest()
                                 for partition in topic.partitions}, request_timeout=5)
    return {partition.partition: future.result(6).offset for partition, future in offsets.items()}


def make_context(run_id: str, index: int) -> AuthorizedSourceContext:
    return AuthorizedSourceContext(
        environment_id=uuid4(), client_id=uuid4(), source_id=uuid4(), binding_id=uuid4(), credential_id=uuid4(),
        external_source_id=f"synthetic-{index}", producer_hint="integration fixture", source_type_hint="synthetic",
        source_config_json=json.dumps({"fixture": {"run_id": run_id, "source": index}}),
        authorized_at=datetime.now(UTC),
    )


def make_fixture(context: AuthorizedSourceContext, message_id: str, raw: bytes) -> Fixture:
    message = validate_external_message({
        "contract_version": "1.0", "message_id": message_id, "external_source_id": context.external_source_id,
        "content_type": "application/octet-stream", "payload_encoding": "base64",
        "payload": base64.b64encode(raw).decode("ascii"), "log_type_hint": "synthetic",
    })
    envelope = build_envelope(message, context, received_at=datetime.now(UTC))
    return Fixture(message_id, context, build_partition_key(envelope.environment_id, envelope.source_id),
                   serialize_envelope(envelope), raw)


def read_receipt(consumer: KafkaConsumer, receipt: DeliveryMetadata, fixture: Fixture) -> str:
    require(receipt.topic == TOPIC, "Delivery receipt points outside the test topic")
    consumer.assign(TOPIC, receipt.partition, receipt.offset)
    deadline = monotonic() + 8
    while (remaining := deadline - monotonic()) > 0:
        record = consumer.poll(min(0.2, remaining))
        if record is not None:
            break
    else:
        raise RuntimeError("Timed out reading the delivery receipt")
    require((record.topic, record.partition, record.offset) == (TOPIC, receipt.partition, receipt.offset),
            "Read record does not match receipt coordinates")
    require(record.key == fixture.key and record.value == fixture.value, "Read record bytes do not match the submitter")
    assert record.value is not None
    envelope = deserialize_envelope(record.value)
    require(envelope.validated_payload.raw == fixture.raw and envelope.payload_size_bytes == len(fixture.raw),
            "Decoded raw payload does not match fixture")
    require(envelope.payload_sha256 == hashlib.sha256(fixture.raw).hexdigest(), "Raw SHA-256 mismatch")
    context = fixture.context
    fields = ("environment_id", "client_id", "source_id", "binding_id", "credential_id", "external_source_id",
              "producer_hint", "source_type_hint", "source_config", "authorized_at")
    require(envelope.message_id == fixture.message_id
            and all(getattr(envelope, name) == getattr(context, name) for name in fields), "Source metadata mismatch")
    return f"{receipt.partition}:{receipt.offset} raw_bytes={len(fixture.raw)}"


def main() -> None:
    settings = Settings()
    require(settings.kafka_bootstrap_servers == "127.0.0.1:9092" and settings.kafka_raw_topic == RAW_TOPIC,
            "Expected the local broker and the project raw topic")
    admin = AdminClient({"bootstrap.servers": settings.kafka_bootstrap_servers})
    run_id = uuid4().hex
    group_id = f"soc-int03b-{run_id}"
    before = raw_latest(admin)
    print(f"run={run_id} group={group_id} raw_before={before}", flush=True)
    try:
        change = ensure_test_topic(admin)
        print(f"topic={TOPIC} status={change} partitions=3 rf=1", flush=True)
        context = make_context(run_id, 0)
        second_context = make_context(run_id, 1)
        small = make_fixture(context, f"{run_id}-small", b"Synthetic\r\n\x00\xff")
        raw = (bytes(range(256)) * (MAX_RAW_PAYLOAD_BYTES // 256 + 1))[:MAX_RAW_PAYLOAD_BYTES]
        at_cap = make_fixture(context, f"{run_id}-cap", raw)
        parallel = [make_fixture(context if i % 2 == 0 else second_context, f"{run_id}-{i}", b"row\x00" + bytes([i]))
                    for i in range(6)]
        producer = ProducerCoordinator(settings)
        producer.start()
        try:
            consumer = KafkaConsumer(settings, group_id=group_id)
            try:
                def send(fixture: Fixture) -> DeliveryMetadata:
                    return producer.submit(TOPIC, fixture.key, fixture.value).wait()

                print(f"PC-22 PASS {read_receipt(consumer, send(small), small)}", flush=True)
                print(f"PC-23 PASS {read_receipt(consumer, send(at_cap), at_cap)}", flush=True)
                with ThreadPoolExecutor(max_workers=len(parallel)) as executor:
                    receipts = list(executor.map(send, parallel))
                require(len({(receipt.partition, receipt.offset) for receipt in receipts}) == len(parallel),
                        "Concurrent submissions share a receipt")
                results = [read_receipt(consumer, receipt, fixture) for receipt, fixture in zip(receipts, parallel, strict=True)]
                print(f"PC-24 PASS {results}", flush=True)
            finally:
                consumer.close()
        finally:
            producer.close()
    finally:
        after = raw_latest(admin)
        print(f"raw_after={after}", flush=True)
        require(before == after, "Raw topic latest offsets changed during verification")


if __name__ == "__main__":
    main()
