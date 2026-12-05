"""INT.04D live loopback HTTP, Kafka and temporary SQLite verification."""

import argparse
import asyncio
import hashlib
import re
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from confluent_kafka import OFFSET_INVALID, KafkaException
from confluent_kafka.admin import OffsetSpec
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.kafka.admin import KafkaAdmin
from soc_graphrag.modules.acquisition.contracts import deserialize_envelope
from soc_graphrag.modules.raw_ingestion.models import (
    KafkaCoordinates,
    KafkaStreamIdentity,
    QuarantineReason,
    ReceiptOutcome,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.raw_ingestion.transport import record_fingerprint

SCRIPT = Path(__file__).resolve()
CACHE = PROJECT_ROOT / "backend/.pytest_cache"
BROKER = "127.0.0.1:9092"
RAW_TOPIC = "soc.raw.logs.v1"
RAW_GROUP = "soc-raw-ingestion-v1"
RAW = runpy.run_path(str(SCRIPT.with_name("verify-raw-consumer.py")))


class VerificationError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise VerificationError(message)


def http_harness(workspace):
    require(workspace.parent == CACHE.resolve(), "Expected an isolated workspace inside the test cache")
    match = re.fullmatch(r"int04d-([a-f0-9]{16})-[a-z0-9_]+", workspace.name)
    require(match is not None, "Expected a fresh INT.04D workspace name")
    run_id = match[1]
    topic = f"soc.test.int04d.{run_id}"
    http = runpy.run_path(str(SCRIPT.with_name("verify-http-acquisition.py")))
    # Configure the isolated script namespace. Its subprocess re-enters --serve in this file.
    http["serve"].__globals__.update(TOPIC=topic, __file__=str(SCRIPT))
    return http, run_id, topic


class Readback:
    """Retain exactly the broker record that the HTTP harness checks against the receipt."""

    def __init__(self, consumer):
        self.consumer = consumer
        self.record = None

    def assign(self, topic, partition, offset):
        self.record = None
        self.consumer.assign(topic, partition, offset)

    def poll(self, timeout):
        self.record = self.consumer.poll(timeout)
        return self.record


def offsets(admin, group, topic):
    return {p: None if offset == OFFSET_INVALID else offset for p, offset in RAW["committed"](admin, group, topic).items()}


def production(admin):
    return RAW["ends"](admin, RAW_TOPIC, OffsetSpec.latest()), offsets(admin, RAW_GROUP, RAW_TOPIC)


def protected_hashes(database):
    require(database == (PROJECT_ROOT / "data/metadata/soc-graphrag.sqlite3").resolve(), "Unexpected SOC SQLite path")
    migrations = PROJECT_ROOT / "backend/src/soc_graphrag/infrastructure/migrations"
    paths = [database, migrations / "0001_source_registry.sql", migrations / "0002_raw_persistence.sql"]
    paths.extend(database.with_name(database.name + suffix) for suffix in ("-wal", "-shm"))
    return {path: hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None for path in paths}


def archive_receipt(repository, stream, record, outcome):
    address = KafkaCoordinates(stream=stream, topic=record.topic, partition=record.partition, offset=record.offset)
    wire = deserialize_envelope(record.value)
    with repository.read() as reader:
        receipt = reader.get_receipt(address)
        require(receipt is not None and receipt.outcome is outcome and receipt.coordinates == address,
                "SQLite receipt does not match HTTP and Kafka coordinates")
        require(receipt.fingerprint == record_fingerprint(record)
                and receipt.value_sha256 == hashlib.sha256(record.value).hexdigest(),
                "SQLite fingerprint or original Kafka value hash differs")
        require(receipt.metadata is not None
                and receipt.metadata.model_dump() == wire.model_dump(exclude={"payload"}),
                "SQLite per-delivery metadata differs from the Kafka envelope")
        raw = reader.get_raw_record(receipt.raw_record_id)
        state = reader.get_processing_state(receipt.raw_record_id)
        require(raw is not None and state is not None and state.status == "PENDING", "Missing raw record or PENDING state")
        if outcome is ReceiptOutcome.QUARANTINED:
            evidence = reader.get_quarantine(receipt.receipt_id)
            require(evidence is not None and evidence.reason is QuarantineReason.MESSAGE_ID_CONFLICT
                    and evidence.existing_raw_record_id == raw.raw_record_id
                    and (evidence.value_bytes, evidence.key_bytes, evidence.headers) ==
                        (record.value, record.key, record.headers), "Quarantine lost original conflicting evidence")
        else:
            require(raw.raw_payload == wire.validated_payload.raw
                    and raw.payload_size_bytes == wire.payload_size_bytes
                    and raw.payload_sha256 == hashlib.sha256(raw.raw_payload).hexdigest(),
                    "Archived raw bytes, size or SHA-256 differs")
        if outcome is ReceiptOutcome.ARCHIVED:
            require(raw.source.model_dump() == {field: getattr(wire, field) for field in type(raw.source).model_fields},
                    "First archive source snapshot differs from the Kafka envelope")
        return receipt, raw, state


class Integration:
    def __init__(self, workspace):
        self.http, self.run_id, self.topic = http_harness(workspace)
        self.workspace = workspace
        self.fixture = self.http["Verification"](workspace, self.run_id)
        self.repository = RawRepository(self.fixture.database)
        self.admin = self.http["native_admin"]()
        self.group = f"soc-int04d-{self.run_id}"
        self.http["ensure_topic"](self.admin)
        identity = KafkaAdmin(self.fixture.settings).topic_identity(self.topic)
        self.stream = KafkaStreamIdentity(cluster_id=identity.cluster_id, topic_incarnation=identity.topic_id)
        self.settings = self.fixture.settings.model_copy(update={
            "kafka_consumer_group_id": self.group,
            "kafka_metadata_timeout_s": 3.0,
            "raw_worker_allow_bootstrap": True,
            "raw_worker_cluster_id": self.stream.cluster_id,
            "raw_worker_topic_id": self.stream.topic_incarnation,
        })
        require(self.settings.sqlite_database == workspace / "test.sqlite3"
                and self.settings.sqlite_database == self.fixture.database.path
                and self.settings.kafka_raw_topic == self.topic and self.settings.kafka_bootstrap_servers == BROKER
                and self.settings.kafka_consumer_group_id != RAW_GROUP and self.topic != RAW_TOPIC,
                "Gateway and worker isolation settings differ")
        require(identity.partitions == frozenset(range(3)), "Unexpected Kafka topic partitions")
        low = self.http["wait_until"](self.empty_topic, 10, "Test topic did not become empty and readable")
        require(low == {0: 0, 1: 0, 2: 0} and offsets(self.admin, self.group, self.topic) == dict.fromkeys(range(3))
                and self.counts() == (0, 0, 0, 0), "Expected fresh topic, group and raw storage")
        print(f"run={self.run_id} topic={self.topic} group={self.group} stream={self.stream}", flush=True)
        self.expected = dict.fromkeys(range(3))

    def counts(self):
        return RAW["counts"](self.fixture.database)

    def empty_topic(self):
        try:
            earliest = RAW["ends"](self.admin, self.topic, OffsetSpec.earliest())
            latest = self.http["offsets"](self.topic, self.admin)
        except KafkaException:
            return None
        return earliest if earliest == latest else None

    def submit(self, client, consumer, fixture):
        coordinates = self.fixture.confirmed(consumer, fixture, self.fixture.send(client, fixture))
        record = consumer.record
        next_offset = 0 if self.expected[record.partition] is None else self.expected[record.partition]
        require(record.offset == next_offset, "Fresh test topic contains an unexpected record or offset")
        self.expected[record.partition] = record.offset + 1
        print(f"HTTP 202 {fixture['message_id'].removeprefix(self.run_id + '-')} {coordinates}", flush=True)
        return record

    def wait_committed(self, owner):
        def observed():
            require(owner.is_alive(), "Raw worker exited before committing all expected records")
            try:
                actual = offsets(self.admin, self.group, self.topic)
            except KafkaException:
                return None
            return actual if actual == self.expected else None

        return self.http["wait_until"](observed, 28, "Expected broker committed offsets were not observed")

    def rejected(self, client):
        begin = self.http["offsets"](self.topic, self.admin)
        committed = offsets(self.admin, self.group, self.topic)
        counts = self.counts()
        invalid = self.fixture.fixture("rejected", b'{"synthetic":"rejected"}')
        results = (
            client.post(self.http["LOGS"], json=invalid, headers={"Authorization": "Bearer fixture-invalid"}),
            client.post(self.http["LOGS"], json={**invalid, "external_source_id": "synthetic-unbound"},
                        headers=self.fixture.headers()),
        )
        for response, status, code in zip(
            results, (401, 403), ("authentication_rejected", "authorization_rejected"), strict=True,
        ):
            self.fixture.rejected(response, status, code, payload=invalid["payload"])
        require(self.http["offsets"](self.topic, self.admin) == begin
                and offsets(self.admin, self.group, self.topic) == committed and self.counts() == counts,
                "Rejected HTTP request changed Kafka or SQLite state")
        print(f"PASS HTTP 401/403 not_enqueued; latest offsets unchanged={begin}", flush=True)

    def verify(self):
        normal = (
            self.fixture.fixture("suricata", b'{"event_type":"flow","src_ip":"192.0.2.12"}\n'),
            self.fixture.fixture("openssh", "synthetic sshd: phiên mở\r\n".encode(),
                                 source="linux-auth-01", content_type="text/plain"),
            self.fixture.fixture("ansible", b'{"hosts":["fixture.example"],"inventory":true}', source="ansible-01"),
        )
        with self.http["test_consumer"](self.settings, f"{self.group}-receipt") as verifier:
            readback = Readback(verifier)
            first_phase = self.verify_initial(readback, normal)
            with self.http["test_server"](self.workspace, "gateway-restart") as (client, _, _):
                self.fixture.readiness(client)
                self.verify_restart(client, readback, first_phase)
        with self.fixture.database.read_only() as connection:
            require(connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                    and connection.execute("PRAGMA foreign_key_check").fetchall() == [],
                    "Temporary SQLite integrity or foreign keys failed")

    def verify_initial(self, readback, normal):
        with self.http["test_server"](self.workspace, "initial-gateway") as (client, _, _):
            self.fixture.readiness(client)
            with RAW["running"](self.settings, self.repository) as (owner, _, stats):
                original = [self.submit(client, readback, fixture) for fixture in normal]
                self.wait_committed(owner)
                archived = [archive_receipt(self.repository, self.stream, record, ReceiptOutcome.ARCHIVED)
                            for record in original]
                require(self.counts() == (3, 3, 0, 3), "Expected three archived sources and PENDING states")
                print("PASS Suricata/OpenSSH/Ansible SQLite bytes, hashes, source snapshots and PENDING", flush=True)

                first = normal[0]
                retry = self.submit(client, readback, first)
                changed = self.fixture.fixture("suricata", b'{"event_type":"different"}')
                conflict = self.submit(client, readback, changed)
                distinct = self.submit(client, readback, {**first, "message_id": f"{self.run_id}-same-bytes"})
                committed = self.wait_committed(owner)
                prior, raw, state = archived[0]
                retry_receipt, retry_raw, retry_state = archive_receipt(
                    self.repository, self.stream, retry, ReceiptOutcome.DUPLICATE,
                )
                conflict_receipt, conflict_raw, _ = archive_receipt(
                    self.repository, self.stream, conflict, ReceiptOutcome.QUARANTINED,
                )
                distinct_receipt, distinct_raw, _ = archive_receipt(
                    self.repository, self.stream, distinct, ReceiptOutcome.ARCHIVED,
                )
                require(retry_raw == conflict_raw == raw and retry_state == state
                        and distinct_raw.raw_record_id != raw.raw_record_id and distinct_raw.raw_payload == raw.raw_payload
                        and distinct_raw.message_id != raw.message_id, "Retry, conflict or separate identity altered history")
                with self.repository.read() as reader:
                    require({item.receipt_id for item in reader.list_receipts(raw.raw_record_id)} ==
                            {prior.receipt_id, retry_receipt.receipt_id, conflict_receipt.receipt_id},
                            "Original raw record does not retain all three receipts")
                require(self.counts() == (4, 6, 1, 4) and stats == {"ARCHIVED": 4, "DUPLICATE": 1, "QUARANTINED": 1},
                        "Unexpected final outcomes before restart")
                print(f"PASS duplicate/conflict/distinct counts={self.counts()} broker_committed={committed}", flush=True)
                self.rejected(client)
        return committed, (*archived, (retry_receipt, retry_raw, retry_state),
                           (conflict_receipt, conflict_raw, state), (distinct_receipt, distinct_raw, None))

    def verify_restart(self, client, readback, initial):
        committed, previous = initial
        require(offsets(self.admin, self.group, self.topic) == committed, "Shutdown changed broker committed offsets")
        fresh = self.fixture.fixture("post-restart", b'{"synthetic":"queued while worker stopped"}', source="ansible-01")
        queued = self.submit(client, readback, fresh)
        require(self.counts() == (4, 6, 1, 4) and offsets(self.admin, self.group, self.topic) == committed,
                "Archive or consumer commit advanced while its worker was stopped")
        # Some source keys may hash to the same partition. A never-used empty partition has no commit to resume.
        empty = {partition for partition, offset in committed.items() if offset is None}
        earliest = RAW["ends"](self.admin, self.topic, OffsetSpec.earliest())
        require(all(self.expected[partition] is None and earliest[partition] == 0 for partition in empty),
                "Cannot use first-run bootstrap on a previously populated partition")
        resumed = self.settings.model_copy(update={"raw_worker_allow_bootstrap": bool(empty)})
        with RAW["running"](resumed, self.repository) as (owner, _, stats):
            after = self.wait_committed(owner)
            archive_receipt(self.repository, self.stream, queued, ReceiptOutcome.ARCHIVED)
            require(self.counts() == (5, 7, 1, 5) and stats == {"ARCHIVED": 1}, "Restart replayed prior records")
            with self.repository.read() as reader:
                for receipt, raw, state in previous:
                    require(reader.get_receipt(receipt.coordinates) == receipt
                            and reader.get_raw_record(raw.raw_record_id) == raw
                            and (state is None or reader.get_processing_state(raw.raw_record_id) == state),
                            "Restart modified prior evidence")
        require(offsets(self.admin, self.group, self.topic) == after, "Final shutdown changed broker offsets")
        print(f"PASS restart counts={self.counts()} before={committed} after={after} empty_bootstrap={sorted(empty)}",
              flush=True)


def main():
    settings = Settings()
    require((settings.kafka_bootstrap_servers, settings.kafka_raw_topic, settings.kafka_consumer_group_id)
            == (BROKER, RAW_TOPIC, RAW_GROUP), "Expected local workspace broker and production names")
    check = runpy.run_path(str(SCRIPT.with_name("verify-http-acquisition.py")))
    admin = check["native_admin"]()
    before, hashes = production(admin), protected_hashes(settings.sqlite_database)
    print(f"production before latest={before[0]} committed={before[1]}", flush=True)
    CACHE.mkdir(exist_ok=True)
    try:
        with TemporaryDirectory(prefix=f"int04d-{uuid4().hex[:16]}-", dir=CACHE) as folder:
            Integration(Path(folder).resolve()).verify()
    finally:
        after = production(admin)
        require(after == before and protected_hashes(settings.sqlite_database) == hashes, "Production state changed")
        print(f"production after latest={after[0]} committed={after[1]}; DB and migration hashes unchanged", flush=True)
    print("PASS temporary SQLite removed; gateway and worker shut down", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", nargs=3, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.serve:
            folder, capacity, timeout = args.serve
            workspace = Path(folder).resolve()
            asyncio.run(http_harness(workspace)[0]["serve"](workspace, int(capacity), float(timeout)))
        else:
            main()
    except (RAW["VerificationError"], VerificationError) as exc:
        raise SystemExit(f"INT.04D verification failed: {exc}") from None
    except Exception as exc:  # noqa: BLE001 - Avoid leaking fixture or native error details.
        raise SystemExit(f"INT.04D verification failed: {type(exc).__name__}") from None
