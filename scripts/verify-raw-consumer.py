"""Verify INT.04B on the local Kafka broker using only a dedicated topic and fresh group."""

import base64
import hashlib
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from uuid import uuid4

from confluent_kafka import (
    ConsumerGroupTopicPartitions,
    KafkaError,
    KafkaException,
    Producer,
    TopicPartition,
)
from confluent_kafka.admin import AdminClient, NewTopic, OffsetSpec
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.kafka.admin import KafkaAdmin
from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import (
    build_envelope,
    build_partition_key,
    serialize_envelope,
    validate_external_message,
)
from soc_graphrag.modules.raw_ingestion.models import (
    KafkaCoordinates,
    KafkaStreamIdentity,
    QuarantineReason,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.raw_ingestion.transport import record_fingerprint
from soc_graphrag.modules.source_registry.provisioning import (
    load_config,
    provision_sources,
)
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService
from soc_graphrag.worker.raw_consumer import RawConsumerWorker

TOPIC = "soc.test.int04b.v1"
PRODUCTION = "soc.raw.logs.v1"
GROUP = "soc-raw-ingestion-v1"
BROKER = "127.0.0.1:9092"
PARTITIONS = range(3)
TABLES = ("raw_records", "raw_delivery_receipts", "raw_quarantine", "raw_processing_state")


class VerificationError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise VerificationError(message)


def ends(admin, topic, spec):
    futures = admin.list_offsets({TopicPartition(topic, p): spec for p in PARTITIONS}, request_timeout=5)
    return {ref.partition: future.result(6).offset for ref, future in futures.items()}


def committed(admin, group, topic):
    requests = [ConsumerGroupTopicPartitions(group, [TopicPartition(topic, p) for p in PARTITIONS])]
    offsets = admin.list_consumer_group_offsets(
        requests, request_timeout=3,
    )[group].result(4).topic_partitions
    for item in offsets:
        if item.error is not None:
            raise KafkaException(item.error)
    return {item.partition: item.offset for item in offsets}


def counts(database):
    with database.read_only() as connection:
        return tuple(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in TABLES)


@contextmanager
def running(settings, repository):
    worker = RawConsumerWorker(settings, repository)
    stop = Event()
    errors = []

    def run():
        try:
            worker.run(stop)
        except Exception as exc:  # noqa: BLE001 - Log only exception class across the owner boundary.
            errors.append(type(exc).__name__)

    owner = Thread(target=run, name="int04b-kafka-owner", daemon=True)
    owner.start()
    try:
        yield owner, errors, worker.stats
    finally:
        stop.set()
        owner.join(20)
        require(not owner.is_alive(), "Owner shutdown incomplete; a native call may still be pending")
        require(not errors, "Worker stopped with " + ", ".join(errors))


def wait_for_offsets(admin, group, expected, owner):
    deadline = monotonic() + 28
    while monotonic() < deadline:
        require(owner.is_alive(), "Worker stopped before group offsets were verified")
        try:
            actual = committed(admin, group, TOPIC)
        except KafkaException:
            sleep(0.2)
            continue
        if all(actual.get(p) == offset for p, offset in expected.items() if offset != 0):
            return actual
        sleep(0.2)
    raise VerificationError("Broker committed offset observation expired")


@dataclass
class Fixture:
    partition: int
    suffix: str
    value: bytes | None = field(repr=False)
    key: bytes | None = field(repr=False)
    raw: bytes | None = field(default=None, repr=False)
    reason: QuarantineReason | None = None
    headers: tuple[tuple[str, bytes | None], ...] | None = field(default=None, repr=False)
    offset: int | None = None


def provision(path):
    database = SQLiteDatabase(path)
    config = load_config(PROJECT_ROOT / "resources/source_registry/development.json")
    with database.connect(immediate=True) as connection:
        require(apply_migrations(connection) == (1, 2, 3, 4, 5, 6, 7, 8), "Temporary migration catalog differs from 0001–0008")
        require(provision_sources(SourceRepository(connection), config).created == 8, "Fixture provisioning failed")
    registry = SourceRegistryService(database)
    issued = registry.issue_credential(config.client.client_id)
    source = registry.authorize_ingestion(issued.api_key, "suricata-01")
    return database, source


def envelope_fixture(context, run_id, suffix, partition, raw, reason=None):
    message = validate_external_message({
        "contract_version": "1.0", "message_id": f"{run_id}-{suffix}", "external_source_id": context.external_source_id,
        "content_type": "application/octet-stream", "payload_encoding": "base64",
        "payload": base64.b64encode(raw).decode("ascii"),
    })
    envelope = build_envelope(message, context, received_at=datetime.now(UTC))
    return Fixture(partition, suffix, serialize_envelope(envelope),
                   build_partition_key(context.environment_id, context.source_id), raw, reason)


def produce(fixtures):
    producer = Producer({"bootstrap.servers": BROKER, "allow.auto.create.topics": False, "delivery.timeout.ms": 8000})
    failures = []

    def received(fixture, error, message):
        if error is not None or message.topic() != TOPIC or message.partition() != fixture.partition:
            failures.append(fixture.suffix)
        else:
            fixture.offset = message.offset()

    try:
        for fixture in fixtures:
            headers = list(fixture.headers) if fixture.headers is not None else None
            producer.produce(TOPIC, partition=fixture.partition, value=fixture.value, key=fixture.key,
                             headers=headers, on_delivery=lambda error, msg, item=fixture: received(item, error, msg))
    finally:
        pending = producer.flush(10)
    require(pending == 0 and not failures and all(f.offset is not None for f in fixtures), "Fixture delivery did not confirm")


def verify_records(repository, stream, fixtures):
    positions = []
    with repository.read() as reader:
        for item in fixtures:
            address = KafkaCoordinates(stream=stream, topic=TOPIC, partition=item.partition, offset=item.offset)
            receipt = reader.get_receipt(address)
            require(receipt is not None, "Missing SQLite receipt")
            record = KafkaRecord(TOPIC, item.partition, item.offset, item.key, item.value, item.headers)
            require(receipt.fingerprint == record_fingerprint(record), "SQLite receipt fingerprint differs")
            require(receipt.value_sha256 == (hashlib.sha256(item.value).hexdigest() if item.value is not None else None),
                    "SQLite receipt value digest differs")
            if item.reason is not None:
                evidence = reader.get_quarantine(receipt.receipt_id)
                require(evidence is not None and evidence.reason is item.reason and
                        (evidence.value_bytes, evidence.key_bytes, evidence.headers) == (item.value, item.key, item.headers),
                        "Quarantine did not preserve original Kafka evidence")
            else:
                raw = reader.get_raw_record(receipt.raw_record_id)
                require(raw.raw_payload == item.raw and raw.payload_sha256 == hashlib.sha256(item.raw).hexdigest(),
                        "Archived bytes or digest differ")
                require(reader.get_processing_state(raw.raw_record_id).status == "PENDING", "Missing PENDING state")
            positions.append(f"{item.partition}:{item.offset}={receipt.outcome.value}")
    return ",".join(positions)


def verify(admin, run_id, workspace):
    standard = Settings()
    require(standard.kafka_bootstrap_servers == BROKER and standard.kafka_raw_topic == PRODUCTION
            and standard.kafka_consumer_group_id == GROUP, "Unexpected production Kafka settings")
    if TOPIC not in admin.list_topics(timeout=5).topics:
        admin.create_topics([NewTopic(TOPIC, 3, 1)], request_timeout=5)[TOPIC].result(6)
    deadline = monotonic() + 10
    while monotonic() < deadline:
        topic = admin.list_topics(timeout=3).topics.get(TOPIC)
        if topic is not None and topic.error is None and all(p.leader >= 0 for p in topic.partitions.values()):
            try:
                earliest = ends(admin, TOPIC, OffsetSpec.earliest())
                break
            except KafkaException as exc:
                if exc.args[0].code() not in (KafkaError.UNKNOWN_TOPIC_OR_PART, KafkaError.LEADER_NOT_AVAILABLE):
                    raise
        sleep(0.2)
    else:
        raise VerificationError("Test topic metadata did not become ready")
    require(set(topic.partitions) == set(PARTITIONS) and all(len(p.replicas) == 1 for p in topic.partitions.values()),
            "Verification topic must have three partitions with RF 1")
    require(earliest == dict.fromkeys(PARTITIONS, 0),
            "Test topic no longer has earliest offset 0; explicit recovery is required")
    group = f"soc-int04b-{run_id}"
    path = workspace / "raw-test.sqlite3"
    require(path != standard.sqlite_database and not path.exists(), "Verification SQLite path is not isolated")
    database, source = provision(path)
    repository = RawRepository(database)
    identity = KafkaAdmin(standard).topic_identity(TOPIC)
    stream = KafkaStreamIdentity(cluster_id=identity.cluster_id, topic_incarnation=identity.topic_id)
    settings = Settings(_env_file=None, sqlite_path=path, kafka_bootstrap_servers=BROKER, kafka_raw_topic=TOPIC,
                        kafka_consumer_group_id=group, raw_worker_cluster_id=stream.cluster_id,
                        raw_worker_topic_id=stream.topic_incarnation, raw_worker_allow_bootstrap=True)
    require(settings.sqlite_database == path and settings.kafka_raw_topic == TOPIC
            and settings.kafka_consumer_group_id == group, "Verification effective settings differ from isolation pins")
    print(f"run={run_id} topic={TOPIC} group={group} cluster={stream.cluster_id} incarnation={stream.topic_incarnation}",
          flush=True)

    existing = ends(admin, TOPIC, OffsetSpec.latest())
    with running(settings, repository) as (owner, _, stats):
        # On reruns, the isolated group replays earlier fixtures before this run's measurement.
        if any(existing.values()):
            wait_for_offsets(admin, group, existing, owner)
        before = counts(database)
        one = envelope_fixture(source, run_id, "one", 0, b"\x00\xff\nfixture")
        two = envelope_fixture(source, run_id, "two", 1, b"fixture from partition 1")
        retry = Fixture(0, one.suffix, one.value, one.key, one.raw)
        conflict = envelope_fixture(source, run_id, "one", 0, b"changed", QuarantineReason.MESSAGE_ID_CONFLICT)
        malformed = Fixture(2, "invalid", b"\xffbroken", b"\x00", reason=QuarantineReason.MALFORMED_ENVELOPE,
                            headers=(("fixture", None), ("fixture", b"\xff")))
        tombstone = Fixture(2, "tombstone", None, None, reason=QuarantineReason.MALFORMED_ENVELOPE)
        fixtures = [one, retry, conflict, two, malformed, tombstone]
        produce(fixtures)
        expected = {part: max(f.offset for f in fixtures if f.partition == part) + 1 for part in PARTITIONS}
        actual = wait_for_offsets(admin, group, expected, owner)
        after = counts(database)
        require(tuple(a - b for a, b in zip(after, before, strict=True)) == (2, 6, 3, 2), "Unexpected SQLite row delta")
        print("RC-25 PASS", verify_records(repository, stream, fixtures), "sqlite_delta=(2,6,3,2)", flush=True)
        print(f"RC-26 PASS offsets={actual}", flush=True)

    fresh = envelope_fixture(source, run_id, "restart", 1, b"after restart")
    produce([fresh])
    resumed = settings.model_copy(update={"raw_worker_allow_bootstrap": False})
    with running(resumed, repository) as (owner, _, stats):
        after_restart = wait_for_offsets(admin, group, {**expected, 1: fresh.offset + 1}, owner)
        require(stats == {"ARCHIVED": 1}, "Restart unexpectedly replayed earlier broker records")
        require(counts(database) == tuple(x + y for x, y in zip(after, (1, 1, 0, 1), strict=True)),
                "Restart produced an unexpected SQLite row delta")
        print(f"RC-27 PASS {verify_records(repository, stream, [fresh])} offsets={after_restart}", flush=True)
    with database.read_only() as connection:
        require(connection.execute("PRAGMA foreign_key_check").fetchall() == []
                and connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite checks failed")


def main():
    run_id = uuid4().hex
    admin = AdminClient({"bootstrap.servers": BROKER})
    before = ends(admin, PRODUCTION, OffsetSpec.latest())
    group_before = committed(admin, GROUP, PRODUCTION)
    print(f"production before latest={before} group_offsets={group_before}", flush=True)
    cache = PROJECT_ROOT / "backend/.pytest_cache"
    cache.mkdir(exist_ok=True)
    try:
        with TemporaryDirectory(dir=cache, prefix=f"int04b-{run_id}-") as workspace:
            verify(admin, run_id, Path(workspace).resolve())
    finally:
        after = ends(admin, PRODUCTION, OffsetSpec.latest())
        group_after = committed(admin, GROUP, PRODUCTION)
        print(f"production after latest={after} group_offsets={group_after}", flush=True)
        require(after == before and group_after == group_before, "Production Kafka offsets changed")
    print("Verification SQLite and owner threads cleaned up", flush=True)


if __name__ == "__main__":
    try:
        main()
    except VerificationError as exc:
        raise SystemExit(f"INT.04B verification FAIL: {exc}") from None
    except KafkaException as exc:
        raise SystemExit(f"INT.04B verification FAIL: Kafka {exc.args[0].name()}") from None
    except Exception as exc:  # noqa: BLE001 - Keep native exception detail and evidence out of output.
        raise SystemExit(f"INT.04B verification FAIL: {type(exc).__name__}") from None
