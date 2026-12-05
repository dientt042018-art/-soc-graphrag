"""INT.04C broker/SQLite recovery probes. All mutations are scoped to a fresh test topic and group."""

import argparse
import hashlib
import json
import os
import re
import runpy
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

from confluent_kafka import (
    ConsumerGroupTopicPartitions,
    KafkaException,
    Producer,
    TopicPartition,
)
from confluent_kafka.admin import AdminClient, NewTopic, OffsetSpec
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.kafka.admin import KafkaAdmin
from soc_graphrag.infrastructure.kafka.consumer import KafkaConsumer
from soc_graphrag.infrastructure.kafka.errors import KafkaAdapterError
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.raw_ingestion.errors import RawPersistenceError
from soc_graphrag.modules.raw_ingestion.models import (
    KafkaCoordinates,
    KafkaStreamIdentity,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.worker.raw_consumer import RawConsumerWorker, WorkerStopped

SCRIPTS = Path(__file__).resolve().parent
CACHE = PROJECT_ROOT / "backend/.pytest_cache"
BROKER = "127.0.0.1:9092"
PRODUCTION = "soc.raw.logs.v1"
PRODUCTION_GROUP = "soc-raw-ingestion-v1"
PARTITIONS = range(3)
CASES = ("FR-01", "FR-02", "FR-03", "FR-04", "FR-05", "FR-06", "C-E3", "C-E4-A", "C-E4-B",
         "C-E4-NATIVE", "STREAM-RESTART", "STREAM-RECREATED", "RETENTION")
INT04B = runpy.run_path(str(SCRIPTS / "verify-raw-consumer.py"))
COMPOSE = ("compose", "-p", "soc-graphrag-dev")


class VerificationError(RuntimeError):
    pass


class Blocked(VerificationError):
    pass


def require(condition, message):
    if not condition:
        raise VerificationError(message)


def wait_for(check, seconds, failure):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        value = check()
        if value is not None and value is not False:
            return value
        sleep(0.05)
    raise VerificationError(failure)


def write_marker(path, value):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(value), encoding="utf-8")
    pending.replace(path)


class FaultRepository(RawRepository):
    def __init__(self, database, folder, mode):
        super().__init__(database)
        self.folder = folder
        self.mode = mode

    @contextmanager
    def transaction(self):
        with super().transaction() as tx:
            yield tx
            if self.mode == "before-sqlite-commit":
                write_marker(self.folder / "boundary.json", {"phase": "before_sqlite_commit"})
                os._exit(71)


class FaultConsumer(KafkaConsumer):
    def __init__(self, settings, folder, mode, goals, stop, repository):
        super().__init__(settings, managed_offsets=True)
        self.folder = folder
        self.mode = mode
        self.goals = goals
        self.stop = stop
        self.repository = repository
        self.settings = settings

    def commit(self, record):
        boundary = self.folder / "boundary.json"
        address = {"partition": record.partition, "next": record.offset + 1}
        if self.mode == "after-sqlite-commit":
            write_marker(boundary, {"phase": "after_sqlite_commit", **address})
            os._exit(72)
        if self.mode == "second-unconfirmed" and record.partition == 1:
            write_marker(boundary, {"phase": "second_commit_not_attempted", **address})
            raise KafkaAdapterError("Controlled commit error before second native call")
        if self.mode == "second-unconfirmed" and record.partition == 0:
            stream = KafkaStreamIdentity(cluster_id=self.settings.raw_worker_cluster_id,
                                         topic_incarnation=self.settings.raw_worker_topic_id)
            with self.repository.read() as reader:
                require(all(reader.get_receipt(KafkaCoordinates(
                    stream=stream, topic=record.topic, partition=p, offset=offset - 1,
                )) is not None for p, offset in self.goals.items()), "Fixture did not reach one multi-partition batch")
        if self.mode == "lost-before-native":
            write_marker(boundary, {"phase": "commit_outcome_hidden", **address})
            raise KafkaAdapterError("Controlled unknown outcome before native commit")
        if self.mode == "native-outage":
            write_marker(boundary, {"phase": "ready_for_native_commit", "pid": os.getpid(),
                                    "parent_pid": os.getppid(), **address})
            wait_for(lambda: (self.folder / "go").exists(), 42, "Native gate deadline elapsed")
            write_marker(self.folder / "entered.json", address)
        committed = super().commit(record)
        if self.mode == "lost-app-ack":
            write_marker(boundary, {"phase": "broker_ack_withheld_from_worker", **address})
            raise KafkaAdapterError("Controlled loss of acknowledgement at worker boundary")
        if self.goals.get(record.partition) == committed:
            del self.goals[record.partition]
        if not self.goals:
            self.stop.set()
        return committed


def child(folder, mode):
    config = json.loads((folder / "input.json").read_text(encoding="utf-8"))
    topic, group = config["topic"], config["group"]
    require(folder.is_relative_to(CACHE.resolve()) and re.fullmatch(r"soc\.test\.int04c\.[a-f0-9]+\.[a-z0-9-]+", topic)
            and re.fullmatch(r"soc-int04c-[a-f0-9]+-[a-z0-9-]+", group), "Invalid test scope")
    database = SQLiteDatabase(folder / "raw.sqlite3")
    require(database.path.is_file() and database.path != Settings().sqlite_database, "Invalid test database")
    settings = Settings(
        _env_file=None, sqlite_path=database.path, kafka_bootstrap_servers=BROKER, kafka_raw_topic=topic,
        kafka_consumer_group_id=group, raw_worker_cluster_id=config["cluster"], raw_worker_topic_id=config["incarnation"],
        raw_worker_allow_bootstrap=config["bootstrap"],
    )
    stop = Event()
    goals = {int(p): o for p, o in config["goals"].items()}
    repository = FaultRepository(database, folder, mode)
    worker = RawConsumerWorker(
        settings, repository, consumer_factory=lambda: FaultConsumer(settings, folder, mode, goals, stop, repository),
    )
    try:
        worker.run(stop)
    except WorkerStopped as exc:
        error = str(exc)
    except RawPersistenceError as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001 - Child sends only an exception class for unexpected errors.
        error = type(exc).__name__
    else:
        error = None
    write_marker(folder / "result.json", {"error": error, "stats": dict(worker.stats)})
    return int(error is not None)


def stop_tree(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        # The Windows venv launcher is the parent of the interpreter. Use only the PID we spawned.
        subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                       check=False, capture_output=True, timeout=8)
    else:
        process.kill()
    process.wait(timeout=8)


def check_child_exited(pid):
    if os.name == "nt":
        result = subprocess.run(["tasklist.exe", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                check=True, capture_output=True, text=True, timeout=6)
        require(f'","{pid}","' not in result.stdout, "Native commit interpreter is still running")


class Trial:
    def __init__(self, root, run_id, name):
        self.folder = root / name
        self.folder.mkdir()
        self.topic = f"soc.test.int04c.{run_id}.{name}"
        self.group = f"soc-int04c-{run_id}-{name}"
        self.admin = AdminClient({"bootstrap.servers": BROKER})
        self.database, self.source = INT04B["provision"](self.folder / "raw.sqlite3")
        self.repository = RawRepository(self.database)
        self.make_topic()
        identity = self.identity()
        self.stream = KafkaStreamIdentity(cluster_id=identity.cluster_id, topic_incarnation=identity.topic_id)
        require(identity.partitions == frozenset(PARTITIONS), "Unexpected fixture topology")

    def identity(self):
        return KafkaAdmin(Settings(_env_file=None, kafka_bootstrap_servers=BROKER)).topic_identity(self.topic)

    def make_topic(self):
        self.admin.create_topics([NewTopic(self.topic, 3, 1)], request_timeout=6)[self.topic].result(7)

        def ready():
            return _read_when_ready(lambda: self.identity())

        wait_for(ready, 10, "Topic incarnation did not become visible")

    def offsets(self):
        raw = INT04B["committed"](self.admin, self.group, self.topic)
        return {p: o if o >= 0 else None for p, o in raw.items()}

    def watermarks(self):
        return (INT04B["ends"](self.admin, self.topic, OffsetSpec.earliest()),
                INT04B["ends"](self.admin, self.topic, OffsetSpec.latest()))

    def counts(self):
        return INT04B["counts"](self.database)

    def receipt(self, partition, offset):
        with self.repository.read() as reader:
            return reader.get_receipt(KafkaCoordinates(
                stream=self.stream, topic=self.topic, partition=partition, offset=offset,
            ))

    def produce(self, suffix, partition=0, raw=b"synthetic recovery fixture", malformed=False):
        return self.produce_many([(suffix, partition, raw, malformed)])[0]

    def produce_many(self, fixtures):
        producer = Producer({"bootstrap.servers": BROKER, "allow.auto.create.topics": False,
                             "delivery.timeout.ms": 8000})
        offsets = {}

        def delivered(error, message, index):
            if error is None and message.topic() == self.topic:
                offsets[index] = message.offset()

        for index, (suffix, partition, raw, malformed) in enumerate(fixtures):
            envelope = INT04B["envelope_fixture"](self.source, self.topic, suffix, partition, raw)
            producer.produce(self.topic, partition=partition, key=envelope.key,
                             value=b"\x00\xff" if malformed else envelope.value,
                             on_delivery=lambda e, m, i=index: delivered(e, m, i))
        require(producer.flush(10) == 0 and len(offsets) == len(fixtures), "Fixture produce was not confirmed")
        return [offsets[i] for i in range(len(fixtures))]

    @contextmanager
    def launch(self, goals, mode="normal", *, bootstrap=False):
        for name in ("boundary.json", "result.json", "entered.json", "go"):
            (self.folder / name).unlink(missing_ok=True)
        write_marker(self.folder / "input.json", {
            "topic": self.topic, "group": self.group, "cluster": self.stream.cluster_id,
            "incarnation": self.stream.topic_incarnation, "goals": goals, "bootstrap": bootstrap,
        })
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--child", str(self.folder), mode],
                                   cwd=PROJECT_ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        try:
            yield process
        finally:
            stop_tree(process)
            print(f"process {self.topic} mode={mode} launcher={process.pid} exit={process.returncode}", flush=True)

    def run(self, goals, mode="normal", *, bootstrap=False, code=0):
        with self.launch(goals, mode, bootstrap=bootstrap) as process:
            # A hard crash skips LeaveGroup; restarting the classic group may wait out the session timeout.
            require(process.wait(timeout=75) == code, "Unexpected worker subprocess exit code")
        marker = self.folder / "result.json"
        return json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else None

    def seed(self, *partitions):
        fixtures = [(f"seed-{part}", part, b"initial fixture", False) for part in partitions]
        self.produce_many(fixtures)
        self.run(dict.fromkeys(partitions, 1), bootstrap=True)
        require(all(self.offsets()[part] == 1 and self.receipt(part, 0) is not None for part in partitions),
                "Initial seed commit or receipt missing")

    def check_database(self):
        with self.database.read_only() as db:
            require(db.execute("PRAGMA foreign_key_check").fetchall() == []
                    and db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite integrity check failed")


def _read_when_ready(read):
    try:
        return read()
    except (KafkaException, KafkaAdapterError, TimeoutError):
        return None


def evidence_summary(trial, partition, offset, raw=b"synthetic recovery fixture"):
    receipt = trial.receipt(partition, offset)
    require(receipt is not None and receipt.raw_record_id is not None, "Archive receipt is missing")
    with trial.repository.read() as reader:
        record = reader.get_raw_record(receipt.raw_record_id)
        require(record is not None and record.raw_payload == raw and record.payload_sha256 == hashlib.sha256(raw).hexdigest()
                and reader.get_processing_state(record.raw_record_id).status == "PENDING", "Archive evidence differs")
    return receipt


def transition(trial, before, mid, after):
    return f"offsets before={before} fault={mid} recovered={after} counts={trial.counts()}"


def crash(trial, *, before_commit):
    trial.seed(*PARTITIONS)
    offset = trial.produce("crash")
    before = trial.offsets()
    mode = "before-sqlite-commit" if before_commit else "after-sqlite-commit"
    trial.run({0: offset + 1}, mode, code=71 if before_commit else 72)
    marker = json.loads((trial.folder / "boundary.json").read_text(encoding="utf-8"))
    require(marker["phase"] == mode.replace("-", "_"), "Crash boundary was not reached")
    mid = trial.offsets()
    require(mid == before, "Kafka advanced across crash boundary")
    receipt = trial.receipt(0, offset)
    if before_commit:
        require(receipt is None and trial.counts() == (3, 3, 0, 3), "Crash left partial SQLite rows")
    else:
        require(receipt == evidence_summary(trial, 0, offset) and trial.counts() == (4, 4, 0, 4),
                "SQLite did not durably commit before crash")
    result = trial.run({0: offset + 1})
    require(result["stats"] == ({"ARCHIVED": 1} if before_commit else {"ALREADY_PERSISTED": 1}),
            "Restart did not observe the correct recovery outcome")
    durable = evidence_summary(trial, 0, offset)
    require((receipt is None or receipt == durable) and trial.counts() == (4, 4, 0, 4), "Restart duplicated evidence")
    after = trial.offsets()
    require(after == {**before, 0: offset + 1}, "Restart committed unexpected offsets")
    return transition(trial, before, mid, after)


def first_commit(trial):
    offset = trial.produce("first")
    before = trial.offsets()
    trial.run({0: offset + 1}, "after-sqlite-commit", bootstrap=True, code=72)
    durable = evidence_summary(trial, 0, offset)
    denied = trial.run({0: offset + 1}, bootstrap=True, code=1)
    require("Missing Kafka offset" in denied["error"] and not denied["stats"], "Existing receipt bypassed bootstrap guard")
    low, high = trial.watermarks()
    mid = trial.offsets()
    identity = trial.identity()
    require(identity.cluster_id == trial.stream.cluster_id and identity.topic_id == trial.stream.topic_incarnation
            and before == mid == dict.fromkeys(PARTITIONS)
            and low == dict.fromkeys(PARTITIONS, 0) and high == {0: 1, 1: 0, 2: 0}
            and offset == 0 and trial.counts() == (1, 1, 0, 1)
            and re.fullmatch(r"soc-int04c-[0-9a-f]+-fr-03", trial.group),
            "First-run interruption criteria for manual zero seed not met")
    # Explicit operator-equivalent action for this child-free, verified test group only.
    change = ConsumerGroupTopicPartitions(trial.group, [TopicPartition(trial.topic, p, 0) for p in PARTITIONS])
    result = trial.admin.alter_consumer_group_offsets([change], request_timeout=5)[trial.group].result(6)
    require(len(result.topic_partitions) == 3 and not any(p.error for p in result.topic_partitions)
            and trial.offsets() == dict.fromkeys(PARTITIONS, 0), "Explicit zero seed was not verified on broker")
    replay = trial.run({0: 1})
    require(replay["stats"] == {"ALREADY_PERSISTED": 1} and trial.receipt(0, 0) == durable
            and trial.counts() == (1, 1, 0, 1), "First-commit replay duplicated evidence")
    after = trial.offsets()
    require(after == {0: 1, 1: 0, 2: 0}, "First-commit replay offset mismatch")
    return transition(trial, before, mid, after) + " explicit operator-equivalent zero seed"


def sqlite_failure(trial, *, quarantine):
    trial.seed(*PARTITIONS)
    offset = trial.produce("persistence", malformed=quarantine)
    before = trial.offsets()
    if quarantine:
        with trial.database.connect(immediate=True) as db:
            db.execute("""CREATE TRIGGER fail_quarantine BEFORE INSERT ON raw_quarantine
                          BEGIN SELECT RAISE(ABORT, 'controlled quarantine insert failure'); END""")
        result = trial.run({0: offset + 1}, code=1)
        require(result["error"] == "raw_storage_constraint_violation", "Quarantine failure did not reach SQLite")
        with trial.database.connect(immediate=True) as db:
            db.execute("DROP TRIGGER fail_quarantine")
    else:
        with trial.database.connect(immediate=True):
            result = trial.run({0: offset + 1}, code=1)
        require(result["error"] == "raw_storage_unavailable", "SQLite contention was not observed")
    mid = trial.offsets()
    require(mid == before and trial.receipt(0, offset) is None and trial.counts() == (3, 3, 0, 3),
            "Failed SQLite write left partial evidence or advanced offset")
    recovered = trial.run({0: offset + 1})
    if quarantine:
        receipt = trial.receipt(0, offset)
        with trial.repository.read() as reader:
            evidence = reader.get_quarantine(receipt.receipt_id)
            require(recovered["stats"] == {"QUARANTINED": 1} and evidence.value_bytes == b"\x00\xff"
                    and trial.counts() == (3, 4, 1, 3), "Malformed fixture did not survive the failed write")
    else:
        evidence_summary(trial, 0, offset)
        require(recovered["stats"] == {"ARCHIVED": 1} and trial.counts() == (4, 4, 0, 4),
                "Recovered archive count differs")
    after = trial.offsets()
    require(after == {**before, 0: offset + 1}, "Recovery committed unexpected offsets")
    return transition(trial, before, mid, after)


def partial_commit(trial):
    trial.seed(*PARTITIONS)
    offsets = trial.produce_many([("left", 0, b"synthetic recovery fixture", False),
                                  ("right", 1, b"synthetic recovery fixture", False)])
    before = trial.offsets()
    result = trial.run({0: offsets[0] + 1, 1: offsets[1] + 1}, "second-unconfirmed", code=1)
    mid = trial.offsets()
    require(result["stats"] == {"ARCHIVED": 2, "offset_commit_failure": 1} and mid == {**before, 0: 2}
            and trial.counts() == (5, 5, 0, 5), "Expected one confirmed partition and two durable receipts")
    left, right = [evidence_summary(trial, p, offset) for p, offset in enumerate(offsets)]
    replay = trial.run({1: offsets[1] + 1})
    after = trial.offsets()
    require(after == {0: 2, 1: 2, 2: 1} and replay["stats"] == {"ALREADY_PERSISTED": 1}
            and (left, right) == tuple(trial.receipt(p, offset) for p, offset in enumerate(offsets))
            and trial.counts() == (5, 5, 0, 5), "Partial-commit recovery diverged")
    return transition(trial, before, mid, after) + " controlled failure before second native commit"


def app_ack_loss(trial):
    trial.seed(*PARTITIONS)
    offset = trial.produce("lost-ack")
    before = trial.offsets()
    failed = trial.run({0: offset + 1}, "lost-app-ack", code=1)
    boundary = json.loads((trial.folder / "boundary.json").read_text(encoding="utf-8"))
    mid = trial.offsets()
    require(boundary["phase"] == "broker_ack_withheld_from_worker" and mid == {**before, 0: offset + 1}
            and failed["stats"] == {"ARCHIVED": 1, "offset_commit_failure": 1},
            "Controlled acknowledgement loss did not leave the broker commit")
    durable = evidence_summary(trial, 0, offset)
    next_offset = trial.produce("after-lost-ack")
    resumed = trial.run({0: next_offset + 1})
    after = trial.offsets()
    require(resumed["stats"] == {"ARCHIVED": 1} and trial.receipt(0, offset) == durable
            and trial.counts() == (5, 5, 0, 5) and after == {**before, 0: next_offset + 1},
            "Restart did not resume using actual broker committed offset")
    return transition(trial, before, mid, after) + " controlled app-level acknowledgement loss"


def recreated(trial):
    before = trial.offsets()
    trial.admin.delete_topics([trial.topic], request_timeout=5)[trial.topic].result(6)

    def absent():
        return trial.topic not in trial.admin.list_topics(timeout=3).topics

    wait_for(absent, 10, "Deleted test topic is still visible")
    trial.make_topic()
    actual = trial.identity()
    require(actual.cluster_id == trial.stream.cluster_id and actual.topic_id != trial.stream.topic_incarnation,
            "Test topic ID did not change")
    rejected = trial.run({0: 1}, bootstrap=True, code=1)
    require("identity changed" in rejected["error"] and trial.counts() == (0, 0, 0, 0)
            and trial.offsets() == before, "Worker accepted a recreated topic with its previous pin")
    return f"old ID={trial.stream.topic_incarnation} new ID={actual.topic_id}; no receipts or offsets"


def retention(trial):
    trial.seed(*PARTITIONS)
    trial.produce("expired")
    trial.produce("retained")
    before = trial.offsets()
    target = TopicPartition(trial.topic, 0, 2)
    trial.admin.delete_records([target], request_timeout=5)[target].result(6)
    low = wait_for(lambda: (low if (low := trial.watermarks()[0][0]) >= 2 else None), 10,
                   "Test partition low watermark did not advance")
    result = trial.run({0: 3}, code=1)
    require("retention gap" in result["error"] and trial.offsets() == before and trial.counts() == (3, 3, 0, 3),
            "Worker skipped past the retention gap")
    return f"committed={before}; low watermark={low}; offsets and SQLite unchanged"


def app_ack_absent(trial):
    trial.seed(*PARTITIONS)
    offset = trial.produce("ack-absent")
    before = trial.offsets()
    result = trial.run({0: offset + 1}, "lost-before-native", code=1)
    mid = trial.offsets()
    durable = evidence_summary(trial, 0, offset)
    require(result["stats"] == {"ARCHIVED": 1, "offset_commit_failure": 1} and mid == before,
            "Broker absence branch did not retain the original offset")
    replay = trial.run({0: offset + 1})
    after = trial.offsets()
    require(replay["stats"] == {"ALREADY_PERSISTED": 1} and trial.receipt(0, offset) == durable
            and trial.counts() == (4, 4, 0, 4) and after == {**before, 0: offset + 1}, "Redelivery did not reconcile")
    return transition(trial, before, mid, after) + " controlled application outcome unknown; broker commit absent"


def expect_only_fault_group(outage, identity, trial, child_pid):
    docker = outage["docker"]
    broker, cluster, volume, neo4j, neo4j_state = identity
    require(os.name == "nt" and not os.environ.get("DOCKER_HOST"), "Outage requires the local Windows Docker endpoint")
    endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    require(endpoint.startswith("npipe:////./pipe/") and docker("port", broker, "9092/tcp") == BROKER,
            "Broker is not on the expected loopback Docker endpoint")
    networks = json.loads(docker("inspect", "--format", "{{json .NetworkSettings.Networks}}", broker))
    require(bool(networks), "Could not verify the Kafka network")
    for name in networks:
        peers = json.loads(docker("network", "inspect", "--format", "{{json .Containers}}", name))
        require(set(peers) <= {broker, neo4j}, "Another container is attached to the Kafka network")
    admin = AdminClient({"bootstrap.servers": BROKER})
    admin.list_topics(timeout=5)
    listings = admin.list_consumer_groups(request_timeout=8).result(10)
    active = {group.group_id for group in listings.valid if getattr(group.state, "name", "") not in ("EMPTY", "DEAD")}
    require(not listings.errors and active == {trial.group}, "An unrelated or unverified consumer group is active")
    detail = admin.describe_consumer_groups([trial.group], request_timeout=5)[trial.group].result(6)
    require(len(detail.members) == 1 and {
        (item.topic, item.partition) for item in detail.members[0].assignment.topic_partitions
    } == {(trial.topic, part) for part in PARTITIONS}, "Expected one member assigned only to the fixture topic")
    connections = subprocess.run(("netstat.exe", "-ano", "-p", "TCP"), capture_output=True, text=True,
                                 timeout=8, check=True).stdout
    clients = set()
    for line in connections.splitlines():
        columns = line.split()
        if len(columns) == 5 and columns[2] == BROKER and columns[3].upper() == "ESTABLISHED":
            clients.add(int(columns[4]))
    require(child_pid in clients and clients <= {os.getpid(), child_pid}, "Unrelated Kafka TCP client or owner not verified")
    print(f"outage preflight broker={broker[:12]} cluster={cluster} {volume} neo4j={neo4j[:12]} "
          f"state={neo4j_state} active_test_members=1 external_clients=0", flush=True)


def native_outage(trial):
    outage = runpy.run_path(str(SCRIPTS / "verify-http-acquisition.py"))
    trial.seed(*PARTITIONS)
    offset = trial.produce("during-outage")
    before = trial.offsets()
    with trial.launch({0: offset + 1}, "native-outage") as process:
        def boundary_ready():
            require(process.poll() is None, "Worker exited before the native commit gate")
            path = trial.folder / "boundary.json"
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

        boundary = wait_for(boundary_ready, 20, "No native commit gate reached")
        require(boundary["phase"] == "ready_for_native_commit" and boundary["partition"] == 0
                and boundary["next"] == offset + 1 and process.pid in (boundary["pid"], boundary["parent_pid"]),
                "Unexpected owner process or native commit boundary")
        durable = evidence_summary(trial, 0, offset)
        require(trial.counts() == (4, 4, 0, 4) and trial.offsets() == before,
                "SQLite was not durable before the native commit gate")
        try:
            identity = outage["broker_identity"]()
            expect_only_fault_group(outage, identity, trial, boundary["pid"])
        except Exception as exc:  # noqa: BLE001 - Use the same fail-closed preflight as INT.03D.
            detail = str(exc) if isinstance(exc, (VerificationError, outage["VerificationError"])) else type(exc).__name__
            raise Blocked("Kafka outage preflight: " + detail) from None

        try:
            outage["docker"](*COMPOSE, "stop", "-t", "10", "kafka", timeout=25)
            (trial.folder / "go").touch()
            wait_for(lambda: (trial.folder / "entered.json").exists(), 8, "Native commit did not enter after outage")
            begin = monotonic()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                observed = f"native commit still pending at parent deadline {monotonic() - begin:.2f}s"
                stop_tree(process)
                check_child_exited(boundary["pid"])
            else:
                observed = f"native commit returned within {monotonic() - begin:.2f}s"
                path = trial.folder / "result.json"
                require(path.exists() and json.loads(path.read_text(encoding="utf-8"))["stats"].get(
                    "offset_commit_failure",
                ) == 1, "Native probe did not report unconfirmed commit")
        finally:
            outage["docker"](*COMPOSE, "up", "-d", "--no-deps", "--no-recreate", "--wait", "--wait-timeout", "55",
                             "kafka", timeout=65)
            require(outage["broker_identity"]() == identity, "Kafka or Neo4j recovery identity differs")
        require(process.poll() is not None, "Fault worker did not exit")
        check_child_exited(boundary["pid"])
    current = trial.identity()
    require(current.cluster_id == trial.stream.cluster_id and current.topic_id == trial.stream.topic_incarnation,
            "Test cluster/topic incarnation changed across broker restart")
    trial.admin = AdminClient({"bootstrap.servers": BROKER})
    recovered = trial.offsets()
    require(recovered in (before, {**before, 0: offset + 1}), "Unexpected post-recovery broker offsets")
    require(trial.receipt(0, offset) == durable, "Durable receipt changed during native fault")
    following = trial.produce("post-broker-restart")
    result = trial.run({0: following + 1})
    expected = {"ARCHIVED": 1, "ALREADY_PERSISTED": 1} if recovered == before else {"ARCHIVED": 1}
    after = trial.offsets()
    require(result["stats"] == expected and after == {**before, 0: following + 1}
            and trial.counts() == (5, 5, 0, 5), "Worker restart did not reconcile the native commit outcome")
    evidence_summary(trial, 0, following)
    trial.check_database()
    return f"{observed}; {transition(trial, before, recovered, after)}; cluster={current.cluster_id} topic_id={current.topic_id}"


def protected_hashes():
    paths = [
        Settings().sqlite_database,
        PROJECT_ROOT / "backend/src/soc_graphrag/infrastructure/migrations/0001_source_registry.sql",
        PROJECT_ROOT / "backend/src/soc_graphrag/infrastructure/migrations/0002_raw_persistence.sql",
    ]
    require(paths[0] == (PROJECT_ROOT / "data/metadata/soc-graphrag.sqlite3").resolve(), "Unexpected SOC SQLite path")
    paths += [paths[0].with_name(paths[0].name + suffix) for suffix in ("-wal", "-shm")]
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None for p in paths}


def production_state():
    admin = AdminClient({"bootstrap.servers": BROKER})
    return (INT04B["ends"](admin, PRODUCTION, OffsetSpec.latest()),
            INT04B["committed"](admin, PRODUCTION_GROUP, PRODUCTION))


def main(args):
    require(Settings().kafka_bootstrap_servers == BROKER, "Expected the workspace loopback broker")
    run_id = uuid4().hex[:16]
    print(f"run={run_id}", flush=True)
    CACHE.mkdir(exist_ok=True)
    before = production_state()
    hashes = protected_hashes()
    print(f"production before latest={before[0]} group={before[1]}", flush=True)
    selected = set(args.case or CASES)
    handlers = {
        "FR-01": lambda trial: crash(trial, before_commit=True),
        "FR-02": lambda trial: crash(trial, before_commit=False),
        "FR-03": first_commit,
        "FR-04": lambda trial: sqlite_failure(trial, quarantine=False),
        "FR-05": lambda trial: sqlite_failure(trial, quarantine=True),
        "FR-06": partial_commit,
        "C-E4-A": app_ack_absent,
        "C-E4-B": app_ack_loss,
        "STREAM-RECREATED": recreated,
        "RETENTION": retention,
    }
    results = {}

    def report(case, status, message):
        results[case] = status
        print(f"{case} {status} {message}", flush=True)

    try:
        with TemporaryDirectory(prefix=f"int04c-{run_id}-", dir=CACHE) as root:
            folder = Path(root).resolve()
            for case, handle in handlers.items():
                if case not in selected:
                    continue
                try:
                    trial = Trial(folder, run_id, case.lower())
                    detail = handle(trial)
                    trial.check_database()
                except VerificationError as exc:
                    report(case, "FAIL", str(exc))
                except Exception as exc:  # noqa: BLE001 - Preserve independent results; avoid native details.
                    report(case, "FAIL", type(exc).__name__)
                else:
                    report(case, "PASS", detail)
            if selected & {"C-E3", "STREAM-RESTART"}:
                if args.interrupt:
                    try:
                        detail = native_outage(Trial(folder, run_id, "native"))
                    except Blocked as exc:
                        for case in selected & {"C-E3", "STREAM-RESTART"}:
                            report(case, "BLOCKED", str(exc))
                    except Exception as exc:  # noqa: BLE001 - Do not print native or broker details.
                        for case in selected & {"C-E3", "STREAM-RESTART"}:
                            report(case, "FAIL", str(exc) if isinstance(exc, VerificationError) else type(exc).__name__)
                    else:
                        for case in selected & {"C-E3", "STREAM-RESTART"}:
                            report(case, "PASS", detail)
                else:
                    for case in selected & {"C-E3", "STREAM-RESTART"}:
                        report(case, "NOT TESTED", "Requires authorized --interrupt and idle broker")
            if "C-E4-NATIVE" in selected:
                report("C-E4-NATIVE", "NOT TESTED", "Controlled C-E4-B does not intercept native acknowledgements")
    finally:
        after = production_state()
        print(f"production after latest={after[0]} group={after[1]}", flush=True)
        require(after == before and protected_hashes() == hashes, "Production offsets or protected SQLite files changed")
    for case in CASES:
        if case not in results:
            report(case, "NOT TESTED", "Not selected")
    return 1 if "FAIL" in results.values() else 2 if any(results[case] != "PASS" for case in selected) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", choices=CASES)
    parser.add_argument("--interrupt", action="store_true")
    parser.add_argument("--child", nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        folder, mode = args.child
        raise SystemExit(child(Path(folder).resolve(), mode))
    try:
        raise SystemExit(main(args))
    except VerificationError as exc:
        raise SystemExit(f"HARNESS FAIL: {exc}") from None
    except Exception as exc:  # noqa: BLE001 - Report safe operational information only.
        raise SystemExit(f"HARNESS FAIL: {type(exc).__name__}") from None
