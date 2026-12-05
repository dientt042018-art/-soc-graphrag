"""INT.01C real-broker checks. Only the dedicated test topic and groups are written."""

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from pathlib import Path
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from confluent_kafka import (
    Consumer,
    ConsumerGroupTopicPartitions,
    KafkaException,
    Producer,
    TopicPartition,
)
from confluent_kafka.admin import AdminClient, OffsetSpec
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka import (
    KafkaAdmin,
    KafkaConsumer,
    KafkaProducer,
    KafkaRecord,
)
from soc_graphrag.infrastructure.kafka.errors import (
    KafkaAdapterError,
    KafkaBufferFull,
    KafkaDeliveryError,
    KafkaDeliveryTimeout,
    KafkaOffsetUnavailable,
    KafkaShutdownTimeout,
    TopicUnavailable,
)

TOPIC = "soc.test.int01c.v1"
RAW_TOPIC = "soc.raw.logs.v1"
PARTITIONS = range(3)
ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ["docker", "compose", "-p", "soc-graphrag-dev"]


def require(condition: bool, description: str) -> None:
    if not condition:
        raise RuntimeError(description)


def run_command(command: list[str], timeout: float = 15) -> str:
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=True).stdout


class TransportChecks:
    def __init__(self) -> None:
        self.settings = Settings(kafka_metadata_timeout_s=2, kafka_delivery_timeout_ms=10_000)
        require(self.settings.kafka_bootstrap_servers == "127.0.0.1:9092", "Expected the local INT.01A broker")
        require(self.settings.kafka_raw_topic == RAW_TOPIC, "Unexpected raw topic configuration")
        self.native_config = {"bootstrap.servers": self.settings.kafka_bootstrap_servers, "socket.timeout.ms": 2000}
        self.admin = AdminClient(self.native_config)
        self.run_id = uuid4().hex
        self.failed = 0

    def group(self, case: str) -> str:
        return f"soc-int01c-{self.run_id}-{case}"

    def check(self, test_id: str, function: Callable[[], str]) -> None:
        try:
            result = function()
        except (RuntimeError, KafkaException, TimeoutError, subprocess.SubprocessError) as exc:
            self.failed += 1
            print(f"{test_id} FAIL {type(exc).__name__}: {exc}", flush=True)
        else:
            print(f"{test_id} PASS {result}", flush=True)

    @contextmanager
    def consumer(self, group: str):
        client = KafkaConsumer(self.settings, group_id=group)
        try:
            yield client
        finally:
            client.close()

    def seed(self, case: str, count: int = 2) -> dict[int, list[KafkaRecord]]:
        """Use the real native producer for deterministic partition placement in test fixtures."""
        producer = Producer({**self.native_config, "acks": "all", "delivery.timeout.ms": 8000})
        records: dict[int, list[KafkaRecord]] = {partition: [] for partition in PARTITIONS}
        errors = []

        def delivered(error, message):
            if error is not None:
                errors.append(error.name())
                return
            records[message.partition()].append(
                KafkaRecord(TOPIC, message.partition(), message.offset(), message.key(), message.value(), None)
            )

        for partition in PARTITIONS:
            for index in range(count):
                key = f"{self.run_id}-{case}-{partition}-{index}".encode()
                producer.produce(TOPIC, key=key, value=b"fixture", partition=partition, on_delivery=delivered)
        pending = producer.flush(10)
        require(not pending and not errors and all(len(items) == count for items in records.values()),
                f"Fixture produce incomplete: pending={pending}, errors={errors}")
        return records

    def baseline(self, group: str, records: dict[int, list[KafkaRecord]]) -> dict[int, int]:
        require(group.startswith(f"soc-int01c-{self.run_id}-"), "Offset initialization requires a fresh test group")
        offsets = {partition: items[0].offset for partition, items in records.items()}
        client = Consumer({**self.native_config, "group.id": group, "enable.auto.commit": False,
                           "enable.auto.offset.store": False, "auto.offset.reset": "error"})
        try:
            entries = client.commit(offsets=[TopicPartition(TOPIC, p, o) for p, o in offsets.items()],
                                    asynchronous=False)
            require(bool(entries) and all(item.error is None for item in entries), "Could not seed group offsets")
        finally:
            client.close()
        require(self.offsets(group) == offsets, "Broker did not retain the explicit initial offsets")
        return offsets

    def offsets(self, group: str) -> dict[int, int]:
        request = ConsumerGroupTopicPartitions(group, [TopicPartition(TOPIC, p) for p in PARTITIONS])
        result = self.admin.list_consumer_group_offsets([request], request_timeout=5)[group].result(6)
        require(all(item.error is None for item in result.topic_partitions), "Offset fetch returned a partition error")
        return {item.partition: item.offset for item in result.topic_partitions}

    def ends(self, topic: str) -> dict[int, int]:
        futures = self.admin.list_offsets({TopicPartition(topic, p): OffsetSpec.latest() for p in PARTITIONS},
                                         request_timeout=5)
        return {partition.partition: future.result(6).offset for partition, future in futures.items()}

    @staticmethod
    def read_heads(client: KafkaConsumer, expected: dict[int, KafkaRecord]) -> dict[int, KafkaRecord]:
        actual: dict[int, KafkaRecord] = {}
        deadline = monotonic() + 15
        while actual.keys() != expected.keys() and monotonic() < deadline:
            record = client.poll(0.2)
            if record is not None and record.partition not in actual:
                actual[record.partition] = record
        require(actual == expected, f"Unexpected first offsets: {[(p, r.offset) for p, r in actual.items()]}")
        return actual

    def order_and_bytes(self) -> str:
        headers = [("run", self.run_id.encode()), ("dup", b"\xff"), ("dup", None)]
        key = self.run_id.encode() + b"\xff"
        values = ["Xin chào Kafka".encode(), b"\x00\xff", b"third"]
        producer = KafkaProducer(self.settings)
        try:
            deliveries = [producer.enqueue(TOPIC, key, value, headers=headers) for value in values]
            receipts = [producer.wait_for_delivery(delivery, 8) for delivery in deliveries]
        finally:
            producer.close(10)
        partition = receipts[0].partition
        start = receipts[0].offset
        require(all(r.topic == TOPIC and r.partition == partition and r.offset == start + i
                    for i, r in enumerate(receipts)), "Delivery receipts did not preserve same-key order")
        with self.consumer(self.group("bytes")) as client:
            client.assign(TOPIC, partition, start)
            for i, value in enumerate(values):
                expected = KafkaRecord(TOPIC, partition, start + i, key, value, tuple(headers))
                require(client.poll(6) == expected, "Delivered bytes, headers, or sequence differ from broker readback")
        return f"partition={partition}, offsets={start}..{start + 2}, 3 byte/header matches in order"

    def replay_resume(self) -> None:
        records = self.seed("offsets")
        group = self.group("offsets")
        baseline = self.baseline(group, records)
        heads = {p: records[p][0] for p in PARTITIONS}

        def replay() -> str:
            for _ in range(2):
                with self.consumer(group) as client:
                    client.subscribe([TOPIC])
                    self.read_heads(client, heads)
                require(self.offsets(group) == baseline, "Poll or close advanced committed offsets")
            return f"two subscriptions read {baseline}; broker offsets remained at the seeded positions"

        def commit_one() -> str:
            with self.consumer(group) as client:
                client.subscribe([TOPIC])
                first = self.read_heads(client, heads)
                require(client.commit(first[1]) == baseline[1] + 1, "Incorrect next offset from commit")
            expected = {**baseline, 1: baseline[1] + 1}
            require(self.offsets(group) == expected, "Explicit commit changed an unrelated partition")
            return f"broker offsets {baseline} -> {expected}; only partition 1 advanced"

        def resume() -> str:
            expected = {**heads, 1: records[1][1]}
            with self.consumer(group) as client:
                client.subscribe([TOPIC])
                actual = self.read_heads(client, expected)
            offsets = {p: r.offset for p, r in sorted(actual.items())}
            return f"new consumer first offsets={offsets}"

        self.check("C-A", replay)
        failed_before = self.failed
        self.check("C-C", commit_one)
        if failed_before == self.failed:
            self.check("C-B", resume)
        else:
            print("C-B BLOCKED explicit offset commit did not pass", flush=True)

    def unavailable(self, *, missing: bool) -> str:
        with self.consumer(self.group("missing" if missing else "range")) as client:
            if missing:
                client.subscribe([TOPIC])
            else:
                client.assign(TOPIC, 0, self.ends(TOPIC)[0] + 10_000)
            deadline = monotonic() + 15
            while monotonic() < deadline:
                try:
                    require(client.poll(0.2) is None, "Consumer silently reset and returned a record")
                except KafkaOffsetUnavailable as exc:
                    return f"{exc.error.name()}; no fallback record returned"
        raise RuntimeError("Consumer never surfaced its missing/out-of-range offset")

    def assignments(self, group: str) -> list[set[int]]:
        description = self.admin.describe_consumer_groups([group], request_timeout=4)[group].result(5)
        return [{item.partition for item in member.assignment.topic_partitions if item.topic == TOPIC}
                for member in description.members]

    def rebalance(self) -> str:
        group = self.group("rebalance")
        records = self.seed("rebalance")
        baseline = self.baseline(group, records)
        heads = {p: records[p][0] for p in PARTITIONS}
        with self.consumer(group) as first:
            first.subscribe([TOPIC])
            self.read_heads(first, heads)
            require(self.assignments(group) == [set(PARTITIONS)], "First consumer did not own all partitions")
            with self.consumer(group) as second:
                second.subscribe([TOPIC])
                deadline = monotonic() + 20
                actual = self.assignments(group)
                observed: dict[int, KafkaRecord] = {}
                while monotonic() < deadline:
                    first.poll(0.1)
                    record = second.poll(0.1)
                    if record is not None:
                        observed.setdefault(record.partition, record)
                    if observed:
                        actual = self.assignments(group)
                        if len(actual) == 2 and all(actual) and set.union(*actual) == set(PARTITIONS):
                            break
                require(len(actual) == 2 and all(actual) and set.union(*actual) == set(PARTITIONS),
                        "Broker did not show a split assignment")
                require(bool(observed) and all(heads[p] == record for p, record in observed.items()),
                        "Second consumer did not replay the uncommitted heads of reassigned partitions")
        require(self.offsets(group) == baseline, "Rebalance or shutdown advanced the group offsets")
        return f"assignment [0, 1, 2] -> {sorted(sorted(a) for a in actual)}; second replayed {sorted(observed)}"

    def rejected_commit(self) -> str:
        group = self.group("commit-rejected")
        baseline = self.baseline(group, self.seed("commit-rejected", count=1))
        with self.consumer(group) as client:
            try:
                client.commit(KafkaRecord(TOPIC, 99, 0, None, None, None))
            except TopicUnavailable as exc:
                require(exc.error is not None and exc.error.name() == "UNKNOWN_TOPIC_OR_PART",
                        "Unexpected rejection from Kafka coordinator")
            else:
                raise RuntimeError("Kafka acknowledged a commit to a nonexistent partition")
        require(self.offsets(group) == baseline, "The rejected commit changed a valid partition offset")
        return f"broker returned UNKNOWN_TOPIC_OR_PART for partition 99; offsets stayed {baseline}"

    def interruption_preflight(self) -> None:
        listings = self.admin.list_consumer_groups(request_timeout=5).result(6)
        require(not listings.errors, "Could not inspect consumer groups")
        require(all(group.state.name in {"EMPTY", "DEAD"} or group.group_id.startswith("soc-int01c-")
                    for group in listings.valid), "A non-INT.01C group appears active")
        neighbors = run_command(["docker", "network", "inspect", "soc-graphrag-dev_default", "--format",
                                 "{{range .Containers}}{{.Name}} {{end}}"]).split()
        require(set(neighbors) == {"soc-graphrag-dev-kafka-1", "soc-graphrag-dev-neo4j-1"},
                "Unexpected services share the broker network")
        if os.name != "nt":
            raise RuntimeError("The interruption preflight requires the Windows host connection check")
        connections = run_command(["pwsh", "-NoProfile", "-Command",
                                   ("Get-NetTCPConnection -ErrorAction Stop | "
                                   "Where-Object { $_.State -eq 'Established' -and $_.RemotePort -eq 9092 "
                                   f"-and $_.OwningProcess -ne {os.getpid()} }} | Select-Object -ExpandProperty OwningProcess")])
        require(not connections.strip(), "Another Windows client appears connected to port 9092")

    def interruptions(self) -> None:
        group = self.group("commit-failure")
        records = self.seed("commit-failure", count=1)
        baseline = self.baseline(group, records)
        with self.consumer(group) as consumer:
            consumer.assign(TOPIC, 0, baseline[0])
            record = consumer.poll(6)
            require(record == records[0][0], "Could not read the commit failure fixture")

        try:
            self.interruption_preflight()
        except (RuntimeError, KafkaException, TimeoutError, subprocess.SubprocessError) as exc:
            self.failed += 1
            for case in ("P-02", "P-03", "P-04", "P-05", "C-E2"):
                print(f"{case} BLOCKED interruption preflight: {exc}", flush=True)
            return

        cluster = KafkaAdmin(self.settings).broker_metadata().cluster_id
        identity_command = ["docker", "inspect", "soc-graphrag-dev-kafka-1", "--format",
                            "{{.Id}} {{range .Mounts}}{{if eq .Destination \"/var/lib/kafka/data\"}}{{.Name}}{{end}}{{end}}"]
        identity = run_command(identity_command).strip()
        require(identity.endswith(" soc-graphrag-dev_kafka-data"), "Unexpected Kafka data volume")
        before = self.ends(TOPIC)
        raw_before = self.ends(RAW_TOPIC)
        recovery_settings = self.settings.model_copy(update={"kafka_delivery_timeout_ms": 90_000})
        error_settings = self.settings.model_copy(update={"kafka_delivery_timeout_ms": 1000})
        key = f"{self.run_id}-recovery".encode()
        rejected_key = f"{self.run_id}-buffer-rejected".encode()
        error_key = f"{self.run_id}-delivery-error".encode()
        delivery = None
        commit_failure = ""
        with ExitStack() as clients:
            # The factory overrides just queue capacity. All broker operations still use a real Producer.
            with patch("soc_graphrag.infrastructure.kafka.producer.Producer",
                       lambda config: Producer({**config, "queue.buffering.max.messages": 1})):
                producer = KafkaProducer(recovery_settings)
            clients.callback(producer.close, 5)
            expiring_producer = KafkaProducer(error_settings)
            clients.callback(expiring_producer.close, 5)
            try:
                run_command([*COMPOSE, "stop", "-t", "8", "kafka"], 25)

                def caller_timeout() -> str:
                    nonlocal delivery
                    delivery = producer.enqueue(TOPIC, key, b"recover me")
                    try:
                        producer.wait_for_delivery(delivery, 0.15)
                    except KafkaDeliveryTimeout:
                        require(not delivery.done, "Delivery resolved before the outage observation")
                        return "enqueued during outage, 0.15s caller deadline, same Delivery remains pending"
                    raise RuntimeError("Pending delivery unexpectedly succeeded while Kafka was stopped")

                def queue_full() -> str:
                    try:
                        producer.enqueue(TOPIC, rejected_key, b"must not enqueue")
                    except KafkaBufferFull:
                        return "native one-message queue rejected second enqueue before it entered the queue"
                    raise RuntimeError("Queue did not reject the second enqueue")

                def expire() -> str:
                    expired = expiring_producer.enqueue(TOPIC, error_key, b"expires during outage")
                    try:
                        expiring_producer.wait_for_delivery(expired, 6)
                    except KafkaDeliveryError as exc:
                        require(expired.done, "Callback failure left Delivery unresolved")
                        return f"terminal callback {exc.error.name()} while the broker was stopped"
                    raise RuntimeError("Expiring producer did not report a delivery error")

                self.check("P-02", caller_timeout)
                self.check("P-03", queue_full)
                self.check("P-04", expire)
                try:
                    producer.close(0.05)
                except KafkaShutdownTimeout as exc:
                    require(exc.pending == 1, "Expected exactly one pending message on bounded close")
                    print(f"P-05 pending shutdown: {exc.pending}", flush=True)
                else:
                    raise RuntimeError("Bounded close did not report the pending message")

                try:
                    commit_failure = run_command([sys.executable, __file__, "--commit-probe", group,
                                                  str(record.offset)], 20).strip()
                except subprocess.TimeoutExpired:
                    commit_failure = "NO CONFIRMATION after the 20s subprocess deadline"
            finally:
                run_command([*COMPOSE, "up", "-d", "--no-deps", "--no-recreate", "--wait", "--wait-timeout", "65",
                             "kafka"], 80)
                require(KafkaAdmin(self.settings).broker_metadata().cluster_id == cluster,
                        "Cluster ID changed during recovery")
                require(run_command(identity_command).strip() == identity, "Kafka container or volume changed")
                print(f"RECOVERY Kafka healthy; unchanged Cluster ID {cluster} and mount {identity}", flush=True)
                # Start with fresh metadata after leadership changes to avoid cached leader epochs.
                self.admin = AdminClient(self.native_config)
                require(self.ends(RAW_TOPIC) == raw_before, "Raw topic offsets changed during interruption")

            def recovered() -> str:
                require(delivery is not None, "First message was not enqueued")
                receipt = producer.wait_for_delivery(delivery, 20)
                producer.close(5)
                after = self.ends(TOPIC)
                require(after == {**before, receipt.partition: before[receipt.partition] + 1}
                        and receipt.offset == before[receipt.partition], "Unexpected broker writes during outage/recovery")
                with self.consumer(self.group("recovery")) as client:
                    client.assign(TOPIC, receipt.partition, receipt.offset)
                    recovered_record = client.poll(8)
                    require(recovered_record == KafkaRecord(TOPIC, receipt.partition, receipt.offset, key,
                                                           b"recover me", None), "Recovered delivery did not match bytes")
                return (f"same Delivery recovered at {receipt.partition}:{receipt.offset}, bounded close finished; "
                        "only this record advanced test offsets (no buffer-rejected or expired record)")

            self.check("P-05", recovered)
            if commit_failure:
                def compare_commit() -> str:
                    require(commit_failure.startswith(("REJECTED ", "NO CONFIRMATION ")),
                            "Commit unexpectedly returned an acknowledgement during the outage")
                    require(self.offsets(group) == baseline, "Commit during the outage advanced a broker offset")
                    return f"{commit_failure}; after recovery offsets still {baseline}"

                self.check("C-E2", compare_commit)


def commit_probe(group: str, offset: int) -> None:
    require(bool(re.fullmatch(r"soc-int01c-[0-9a-f]{32}-commit-failure", group)), "Only a fresh test group is allowed")
    settings = Settings(kafka_bootstrap_servers="127.0.0.1:9092", kafka_metadata_timeout_s=1)
    consumer = KafkaConsumer(settings, group_id=group)
    try:
        consumer.assign(TOPIC, 0, offset)
        try:
            consumer.commit(KafkaRecord(TOPIC, 0, offset, None, None, None))
        except KafkaAdapterError as exc:
            print(f"REJECTED {type(exc).__name__}: {exc}")
        else:
            print("UNEXPECTED ACK")
    finally:
        consumer.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interrupt", action="store_true", help="Stop and recover only the local Kafka service")
    parser.add_argument("--commit-probe", nargs=2, metavar=("TEST_GROUP", "RECORD_OFFSET"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.commit_probe:
        commit_probe(args.commit_probe[0], int(args.commit_probe[1]))
        return 0

    checks = TransportChecks()
    print(f"INT.01C run={checks.run_id}, test_topic={TOPIC}", flush=True)
    admin = KafkaAdmin(checks.settings)
    require(admin.topic_partition_count(TOPIC) == 3 and admin.topic_partition_count(RAW_TOPIC) == 3,
            "Expected three partitions on both the test and raw topics")
    raw_before = checks.ends(RAW_TOPIC)
    print(f"Raw offsets before: {raw_before}", flush=True)
    checks.check("P-01", checks.order_and_bytes)
    checks.replay_resume()
    checks.check("C-D1", lambda: checks.unavailable(missing=True))
    checks.check("C-D2", lambda: checks.unavailable(missing=False))
    checks.check("C-E1", checks.rejected_commit)
    checks.check("C-F", checks.rebalance)
    if args.interrupt:
        checks.interruptions()
    else:
        print("P-02/P-03/P-04/P-05/C-E2 NOT TESTED (run with --interrupt)", flush=True)
    raw_after = checks.ends(RAW_TOPIC)
    require(raw_before == raw_after, "Raw topic offsets changed during transport verification")
    print(f"Raw offsets after: {raw_after}", flush=True)
    return int(checks.failed != 0)


if __name__ == "__main__":
    raise SystemExit(main())
