import platform
import socket
from contextlib import ExitStack
from importlib.metadata import version
from time import monotonic
from uuid import uuid4

import confluent_kafka
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka import KafkaAdmin, KafkaConsumer, KafkaProducer
from soc_graphrag.infrastructure.kafka.errors import BrokerUnavailable, KafkaTimeout

SMOKE_TOPIC = "soc.test.int01b.v1"


def verify_round_trip(settings: Settings) -> None:
    run_id = uuid4().hex
    records = (
        (f"{run_id}-utf8".encode(), "Xin chào Kafka".encode()),
        (f"{run_id}-binary".encode() + b"\xff", b"\x00\xff\xfe\x80"),
    )
    headers = [("run", run_id.encode()), ("marker", b"\xff"), ("marker", None)]
    group_id = f"soc-int01b-{run_id}"
    print(f"Smoke topic={SMOKE_TOPIC} run_id={run_id} group_id={group_id}")
    with ExitStack() as clients:
        producer = KafkaProducer(settings)
        clients.callback(producer.close)
        deliveries = [producer.enqueue(SMOKE_TOPIC, key, value, headers=headers) for key, value in records]
        metadata = [producer.wait_for_delivery(delivery) for delivery in deliveries]
        print(f"Delivery callbacks: {metadata}")

        consumer = KafkaConsumer(settings, group_id=group_id)
        clients.callback(consumer.close)
        for (key, value), receipt in zip(records, metadata, strict=True):
            consumer.assign(receipt.topic, receipt.partition, receipt.offset)
            record = consumer.poll(10.0)
            if record is None:
                raise RuntimeError("Timed out waiting for the acknowledged Kafka record")
            if (record.topic, record.partition, record.offset, record.key, record.value, record.headers) != (
                receipt.topic, receipt.partition, receipt.offset, key, value, tuple(headers)
            ):
                raise RuntimeError("Kafka record did not match the acknowledged bytes and metadata")
            committed = consumer.commit(record)
            if committed != receipt.offset + 1:
                raise RuntimeError("Kafka did not confirm the expected next offset")
            print(f"Round-trip partition={record.partition} offset={record.offset} committed={committed}")
    print("Producer drain and consumer close completed")


def verify_unavailable_broker() -> None:
    # Reserve a loopback endpoint without listening, so it cannot reach a real broker.
    with socket.socket() as endpoint:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            endpoint.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        endpoint.bind(("127.0.0.1", 0))
        port = endpoint.getsockname()[1]
        settings = Settings(kafka_bootstrap_servers=f"127.0.0.1:{port}", kafka_metadata_timeout_s=1.0)
        admin = KafkaAdmin(settings)
        started = monotonic()
        try:
            admin.broker_metadata()
        except (BrokerUnavailable, KafkaTimeout) as exc:
            elapsed = monotonic() - started
            if elapsed > 3.0:
                raise RuntimeError("Unavailable broker check exceeded its time budget") from exc
            print(f"Isolated unavailable endpoint: {type(exc).__name__} after {elapsed:.2f}s")
        else:
            raise RuntimeError("The reserved non-listening endpoint unexpectedly returned broker metadata")


def main() -> None:
    settings = Settings()
    if settings.kafka_raw_topic == SMOKE_TOPIC:
        raise RuntimeError("The smoke topic must be separate from the configured raw topic")

    print(f"Python {platform.python_version()} {platform.machine()}")
    print(f"confluent-kafka {version('confluent-kafka')}, librdkafka {confluent_kafka.libversion()[0]}")
    admin = KafkaAdmin(settings)
    print(f"Broker metadata: {admin.broker_metadata()}")
    partitions = admin.topic_partition_count(settings.kafka_raw_topic)
    if partitions != 3:
        raise RuntimeError(f"Expected 3 partitions for the raw topic, got {partitions}")
    print(f"{settings.kafka_raw_topic}: {partitions} partitions")
    if admin.topic_partition_count(SMOKE_TOPIC) != 1:
        raise RuntimeError("The smoke topic must have one partition")
    verify_round_trip(settings)
    verify_unavailable_broker()


if __name__ == "__main__":
    main()
