"""INT.07I acceptance through the real Simulator, Gateway, Kafka and workers."""

import argparse
import asyncio
import base64
import json
import os
import re
import runpy
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from uuid import UUID, uuid4

import httpx
from confluent_kafka import (
    OFFSET_INVALID,
    Consumer,
    KafkaError,
    KafkaException,
    TopicPartition,
)
from confluent_kafka.admin import OffsetSpec
from soc_graphrag.cdm_core.resources import (
    SCHEMA_COMPILE_VERSION,
    SCHEMA_PATH,
    SCHEMA_SHA256,
    SCHEMA_VERSION,
    TOOLKIT_EXECUTABLE,
    TOOLKIT_SHA256,
    TOOLKIT_VERSION,
    WORKSPACE_ROOT,
)
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka.admin import KafkaAdmin
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import deserialize_envelope
from soc_graphrag.modules.normalization.mapping import MappingRegistry
from soc_graphrag.modules.normalization.mapping_input.attribution import APPROVAL_KEY
from soc_graphrag.modules.normalization.pipeline import NormalizationPipeline
from soc_graphrag.modules.normalized_storage import (
    NormalizedEventRepository,
    NormalizedStorageService,
)
from soc_graphrag.modules.raw_ingestion.models import (
    KafkaCoordinates,
    KafkaStreamIdentity,
    QuarantineReason,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.raw_ingestion.transport import record_fingerprint
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.provisioning import (
    load_config,
    provision_sources,
)
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService
from soc_graphrag.worker.normalization_worker import NormalizationWorker

SCRIPT = Path(__file__).resolve()
ACQUISITION = runpy.run_path(str(SCRIPT.with_name("verify-acquisition-to-archive.py")))
RAW = ACQUISITION["RAW"]
NORMALIZATION = runpy.run_path(str(SCRIPT.with_name("verify-normalization-worker.py")))
DATASET = "russellmitchell-sample"
SCENARIO = "multisource-sample"
UNAPPROVED = "suricata-no-approval"
BASELINE = {"suricata-01": 100, "linux-auth-01": 29, "ansible-01": 6}
TERMINAL = {"COMPLETED", "FAILED"}

# This code runs exclusively under the Simulator's own Python environment.
SIMULATOR_SERVER = """
import asyncio
import socket
import sys
from pathlib import Path
import uvicorn

async def main():
    root = Path(sys.argv[1])
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.setblocking(False)
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(
            "log_replay_simulator.main:create_app", factory=True, host="127.0.0.1",
            port=port, log_level="critical", access_log=False, proxy_headers=False,
            timeout_graceful_shutdown=8,
        ))
        async def watch():
            while not (root / "simulator-stop").exists():
                if server.started and not (root / "simulator-port").exists():
                    pending = root / "simulator-port.tmp"
                    pending.write_text(str(port), encoding="ascii")
                    pending.replace(root / "simulator-port")
                await asyncio.sleep(0.05)
            server.should_exit = True

        monitor = asyncio.create_task(watch())
        try:
            await server.serve(sockets=[listener])
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        if not server.started:
            raise SystemExit(1)
        (root / "simulator-closed").touch()

asyncio.run(main())
"""


class Blocked(RuntimeError):
    pass


def require(condition, message):
    ACQUISITION["require"](condition, message)


def emit(stage, detail):
    print(json.dumps({"stage": stage, **detail}, ensure_ascii=True), flush=True)


def http_tools(workspace, broker):
    match = re.fullmatch(r"int07i-([0-9a-f]{16})-[a-z0-9_]+", workspace.name)
    require(match is not None, "Expected an owned INT.07I temporary directory")
    topic = f"soc.test.int07i.{match[1]}"
    require(valid_broker(broker), "Broker must use an explicit loopback port")
    tools = runpy.run_path(str(SCRIPT.with_name("verify-http-acquisition.py")))
    # Reuse the socket-bound Gateway subprocess and graceful shutdown from INT.04D.
    tools["serve"].__globals__.update(TOPIC=topic, BROKER=broker, __file__=str(SCRIPT))
    return tools, topic, f"soc-int07i-{match[1]}"


def valid_broker(broker):
    match = re.fullmatch(r"127\.0\.0\.1:([0-9]{1,5})", broker)
    return match is not None and 1 <= int(match[1]) <= 65535


def preflight(args, http, topic):
    for path, digest in (
        (TOOLKIT_EXECUTABLE, TOOLKIT_SHA256),
        (SCHEMA_PATH, SCHEMA_SHA256),
    ):
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
            raise Blocked(
                "Pinned Toolkit executable or OCSF schema is missing or has a different digest"
            )
    executable = args.simulator / "backend/.venv/Scripts/python.exe"
    if (
        not executable.is_file()
        or not args.sample.is_file()
        or not args.archive.is_file()
    ):
        raise Blocked("Simulator Python, record pack, or archive is missing")
    admin = http["native_admin"]()
    try:
        metadata = admin.list_topics(timeout=4)
    except KafkaException:
        raise Blocked(f"Kafka metadata unavailable at {args.broker}") from None
    if not metadata.brokers:
        raise Blocked(f"Kafka reported no broker at {args.broker}")
    require(topic not in metadata.topics, "Generated test topic already exists")
    emit(
        "preflight",
        {
            "status": "PASS",
            "broker": args.broker,
            "toolkit": TOOLKIT_VERSION,
            "schema": SCHEMA_VERSION,
            "topic": topic,
        },
    )
    return executable, admin


@contextmanager
def simulator_server(executable, root, workspace, wait):
    process = subprocess.Popen(
        [str(executable), "-B", "-c", SIMULATOR_SERVER, str(workspace)],
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    port_file = workspace / "simulator-port"

    def ready():
        require(process.poll() is None, "Simulator process exited during startup")
        return (
            int(port_file.read_text(encoding="ascii")) if port_file.is_file() else None
        )

    try:
        port = wait(ready, 15, "Simulator loopback startup timed out")
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}", timeout=20, trust_env=False
        ) as client:
            require(client.get("/health").status_code == 200, "Simulator health failed")
            yield client, port
    finally:
        (workspace / "simulator-stop").touch()
        try:
            process.wait(timeout=25)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    check=False,
                    timeout=8,
                )
            else:
                process.kill()
            process.wait(timeout=8)
            raise ACQUISITION["VerificationError"](
                "Owned Simulator exceeded its shutdown deadline"
            ) from None
        require(
            process.returncode == 0 and (workspace / "simulator-closed").is_file(),
            "Simulator did not confirm graceful shutdown",
        )


@contextmanager
def normalizing(settings, database, pipeline):
    stop = Event()
    worker = NormalizationWorker(settings, database, pipeline)
    with ThreadPoolExecutor(max_workers=1) as executor:
        owner = executor.submit(worker.run, stop)
        try:
            yield owner
        finally:
            stop.set()
            owner.result(timeout=25)


class ObservedStorage(NormalizedStorageService):
    """Capture the real READY handoff beside the committed SQLite result."""

    def __init__(self, repository):
        super().__init__(repository)
        self.ready = {}

    def persist(self, validated):
        result = super().persist(validated)
        if result.event is not None:
            self.ready[result.event.event_id] = validated
        return result


def provision(database):
    config = load_config(WORKSPACE_ROOT / "resources/source_registry/development.json")
    with database.connect(immediate=True) as connection:
        require(
            apply_migrations(connection) == (1, 2, 3, 4, 5, 6, 7, 8),
            "Expected migrations 0001–0008",
        )
        registry = SourceRepository(connection)
        require(
            provision_sources(registry, config).created == 8,
            "Source Registry provisioning failed",
        )
        extra = registry.create_source(
            environment_id=config.environment.environment_id,
            metadata=SourceMetadata(
                name="Unapproved flow fixture",
                producer_hint="suricata",
                source_type_hint="network-flow",
            ),
        )
        registry.create_binding(
            environment_id=config.environment.environment_id,
            client_id=config.client.client_id,
            source_id=extra.source_id,
            external_source_id=UNAPPROVED,
        )
    registry_service = SourceRegistryService(database)
    issued = registry_service.issue_credential(config.client.client_id)
    contexts = {
        external_id: registry_service.authorize_ingestion(issued.api_key, external_id)
        for external_id in (*BASELINE, UNAPPROVED)
    }
    return issued.api_key.get_secret_value(), contexts


def sql_counts(database):
    with database.read_only() as connection:
        raw, receipts, quarantine, terminal, committed = connection.execute("""
            SELECT (SELECT count(*) FROM raw_records),
                   (SELECT count(*) FROM raw_delivery_receipts),
                   (SELECT count(*) FROM raw_quarantine),
                   (SELECT count(*) FROM raw_processing_state WHERE status IN ('COMPLETED','FAILED')),
                   (SELECT count(*) FROM normalized_events)
        """).fetchone()
    return raw, receipts, quarantine, terminal, committed


def catalog(simulator, pack, sample):
    datasets = simulator.get("/api/v1/datasets")
    scenario = simulator.get(f"/api/v1/scenarios/{SCENARIO}")
    require(
        datasets.status_code == scenario.status_code == 200,
        "Simulator catalog endpoints failed",
    )
    item = next(
        (value for value in datasets.json() if value["dataset_id"] == DATASET), None
    )
    picked = scenario.json()
    require(
        item is not None
        and picked["dataset_id"] == DATASET
        and picked["scenario_id"] == SCENARIO,
        "Expected Simulator dataset and scenario are unavailable",
    )
    record_ids = [
        json.loads(line)["record_id"]
        for line in sample.read_text(encoding="utf-8").splitlines()
    ]
    entries = dict(zip(record_ids, pack, strict=True))
    require(
        len(entries) == len(pack) == item["record_count"]
        and dict(Counter(entry.source for entry in pack)) == item["source_counts"],
        "Simulator catalog and local byte-verification pack differ",
    )
    selected = [entries[record_id] for record_id in picked["record_ids"]]
    actual = dict(Counter(fixture.source for fixture in selected))
    emit(
        "catalog",
        {
            "status": "PASS",
            "source_counts": actual,
            "matches_baseline": actual == BASELINE,
        },
    )
    return selected, actual


class Acceptance:
    def __init__(self, args, workspace, http, topic, group, admin):
        self.args, self.admin, self.http = args, admin, http
        self.database = SQLiteDatabase(workspace / "test.sqlite3")
        self.key, self.contexts = provision(self.database)
        self.raw = RawRepository(self.database)
        self.repository = NormalizedEventRepository(self.database)
        self.storage = ObservedStorage(self.repository)
        self.settings = http["server_settings"](workspace, 32, 12.0)
        identity = KafkaAdmin(self.settings).topic_identity(topic)
        require(
            identity.partitions == frozenset(range(3)),
            "Unexpected test topic partitions",
        )
        self.stream = KafkaStreamIdentity(
            cluster_id=identity.cluster_id, topic_incarnation=identity.topic_id
        )
        self.settings = self.settings.model_copy(
            update={
                "kafka_consumer_group_id": group,
                "kafka_metadata_timeout_s": 3.0,
                "raw_worker_allow_bootstrap": True,
                "raw_worker_cluster_id": self.stream.cluster_id,
                "raw_worker_topic_id": self.stream.topic_incarnation,
            }
        )
        self.registry = MappingRegistry.from_directory(allow_draft=True)
        self.pipeline = NormalizationPipeline(self.registry, self.storage)
        self.topic, self.group = topic, group
        self.expected = {}
        self.direct = {}

    def latest(self):
        return RAW["ends"](self.admin, self.topic, OffsetSpec.latest())

    def committed(self):
        # The group already consumed records when this runs. Use OffsetFetch
        # through the consumer API to avoid querying absent groups via AdminClient.
        consumer = Consumer(
            {
                "bootstrap.servers": self.args.broker,
                "group.id": self.group,
                "enable.auto.commit": False,
            }
        )
        try:
            offsets = consumer.committed(
                [TopicPartition(self.topic, part) for part in sorted(self.latest())],
                timeout=5,
            )
            require(
                all(offset.error is None for offset in offsets),
                "Kafka offset fetch failed",
            )
            return {
                offset.partition: None
                if offset.offset == OFFSET_INVALID
                else offset.offset
                for offset in offsets
            }
        finally:
            consumer.close()

    def wait_offsets(self, owner):
        target = {part: offset or None for part, offset in self.latest().items()}

        def reached():
            self.check_raw(owner)
            return self.committed() == target

        self.http["wait_until"](
            reached, 30, "Raw worker did not commit expected offsets"
        )

    @staticmethod
    def check_raw(owner):
        thread, errors, _ = owner
        require(
            thread.is_alive() and not errors,
            "Raw worker stopped before reaching its checkpoint",
        )

    def wait_counts(self, expected, raw_owner, norm_owner=None):
        def reached():
            self.check_raw(raw_owner)
            if norm_owner is not None:
                require(
                    not norm_owner.done(),
                    "Normalization worker stopped before reaching its checkpoint",
                )
            return sql_counts(self.database) == expected

        self.http["wait_until"](
            reached, 120, "SQLite pipeline did not reach the expected counts"
        )
        self.wait_offsets(raw_owner)

    def message(self, message_id, fixture, *, source=None, payload=None):
        return {
            "contract_version": "1.0",
            "message_id": message_id,
            "external_source_id": fixture.source if source is None else source,
            "log_type_hint": fixture.log_type_hint,
            "content_type": fixture.content_type,
            "payload_encoding": "base64",
            "payload": base64.b64encode(
                fixture.raw if payload is None else payload
            ).decode("ascii"),
            **(
                {"time_context": fixture.time_context}
                if fixture.time_context is not None
                else {}
            ),
        }

    def send(self, gateway, body, outcome="ARCHIVED"):
        result = gateway.post(
            self.http["LOGS"],
            json=body,
            headers={"Authorization": f"Bearer {self.key}"},
        )
        require(result.status_code == 202, "Gateway did not acknowledge test record")
        ack = result.json()
        require(
            ack["status"] == "accepted"
            and ack["message_id"] == body["message_id"]
            and ack["delivery"]["topic"] == self.topic,
            "Gateway returned an unexpected acknowledgement",
        )
        coordinate = (ack["delivery"]["partition"], ack["delivery"]["offset"])
        require(
            coordinate not in self.direct,
            "Gateway acknowledgement repeated a Kafka coordinate",
        )
        self.direct[coordinate] = (body, outcome)
        if outcome == "ARCHIVED":
            self.expected[body["message_id"]] = body

    def replay(self, simulator, gateway, selected, raw_owner, norm_owner):
        started = monotonic()
        response = simulator.post(
            "/api/v1/replays/start",
            json={
                "dataset_id": DATASET,
                "scenario_id": SCENARIO,
                "destination_url": str(gateway.base_url.join(self.http["LOGS"])),
                "api_key": self.key,
                "records_per_second": self.args.rate,
            },
        )
        require(
            response.status_code == 202, "Simulator did not accept the replay request"
        )
        run_id = str(UUID(response.json()["run_id"]))
        for position, fixture in enumerate(selected, start=1):
            message_id = f"{run_id}:{position}"
            self.expected[message_id] = self.message(message_id, fixture)
        total = len(selected)
        ready = sum(
            fixture.source in {"suricata-01", "linux-auth-01"} for fixture in selected
        )
        first_observed = {}
        latencies = {}
        backlog = 0
        concurrent = False
        replay_result = {}

        def settled():
            nonlocal backlog, concurrent, replay_result
            self.check_raw(raw_owner)
            require(not norm_owner.done(), "Normalization worker stopped during replay")
            status = simulator.get(f"/api/v1/replays/{run_id}")
            require(status.status_code == 200, "Simulator replay status unavailable")
            replay_result = status.json()
            raw, receipts, quarantine, terminal, committed = sql_counts(self.database)
            require(
                raw <= total
                and receipts <= total
                and quarantine == 0
                and committed <= ready,
                "Replay created unexpected records",
            )
            observed = monotonic() - started
            backlog = max(backlog, raw - terminal)
            if replay_result["status"] == "RUNNING":
                concurrent |= terminal > 0
            else:
                require(
                    replay_result["status"] == "COMPLETED",
                    "Simulator replay did not complete",
                )
                first_observed.setdefault("acquisition", observed)
            for name, done in (
                ("raw_persistence", raw == total),
                ("normalization", terminal == total),
                ("normalized_commit", committed == ready),
            ):
                if done:
                    first_observed.setdefault(name, observed)
            with self.database.read_only() as connection:
                rows = connection.execute("""
                    SELECT state.normalized_event_id, raw.received_at
                    FROM raw_processing_state AS state JOIN raw_records AS raw USING (raw_record_id)
                    WHERE state.normalized_event_id IS NOT NULL
                """).fetchall()
                now = datetime.now(UTC)
            for event_id, received_at in rows:
                latencies.setdefault(
                    event_id,
                    (now - datetime.fromisoformat(received_at)).total_seconds(),
                )
            return len(first_observed) == 4 and len(latencies) == ready

        self.http["wait_until"](
            settled,
            total / self.args.rate + 150,
            "Replay/normalization deadline elapsed",
        )
        self.wait_offsets(raw_owner)
        counters = replay_result["counters"]
        require(
            all(
                counters[name] == total
                for name in ("total_records", "attempted_records", "accepted")
            )
            and all(
                counters[name] == 0
                for name in ("failed", "unconfirmed", "remaining_records")
            ),
            "Simulator counters differ from the confirmed replay",
        )
        require(
            concurrent,
            "No terminal raw record was observed while Simulator was RUNNING",
        )
        require(
            all(latency >= 0 for latency in latencies.values()),
            "Invalid receipt-to-commit observation time",
        )
        ordered = sorted(latencies.values())
        rates = {
            name: {
                "elapsed_s": round(seconds, 3),
                "records_per_s": round(
                    (ready if name == "normalized_commit" else total) / seconds, 3
                ),
            }
            for name, seconds in first_observed.items()
        }
        emit(
            "simulator_replay",
            {
                "status": "PASS",
                "counters": counters,
                "raw_archived": total,
                "normalized_committed": ready,
                "worker_concurrent": concurrent,
            },
        )
        emit(
            "performance",
            {
                "replay_rate": self.args.rate,
                "records": total,
                "rates": rates,
                "sampled_sqlite_backlog_max": backlog,
                "observed_commit_latency_ms": {
                    label: round(ordered[index] * 1000, 1)
                    for label, index in (
                        ("min", 0),
                        ("p50", (len(ordered) - 1) // 2),
                        ("p95", (len(ordered) * 95 - 1) // 100),
                        ("max", -1),
                    )
                }
                if ordered
                else {},
            },
        )
        return total, ready

    def authorize_rejections(self, gateway, fixture):
        baseline = self.latest(), sql_counts(self.database)
        body = self.message("rejected", fixture)
        for key, message, expected in (
            ("fixture-invalid", body, (401, "authentication_rejected")),
            (
                self.key,
                {**body, "external_source_id": "unbound-fixture"},
                (403, "authorization_rejected"),
            ),
        ):
            reply = gateway.post(
                self.http["LOGS"],
                json=message,
                headers={"Authorization": f"Bearer {key}"},
            )
            require(
                (reply.status_code, reply.json()["error"]["code"]) == expected
                and reply.json()["error"]["delivery_outcome"] == "not_enqueued",
                "Unexpected authorization response",
            )
        require(
            (self.latest(), sql_counts(self.database)) == baseline,
            "Rejected request changed test Kafka or SQLite state",
        )
        emit("authorization", {"status": "PASS", "rejection_http": [401, 403]})

    def stable_snapshot(self):
        with self.database.read_only() as connection:
            ids = [
                UUID(row[0])
                for row in connection.execute("SELECT raw_record_id FROM raw_records")
            ]
        raw = NORMALIZATION["ARCHIVE"]["read_snapshot"](self.raw, ids)
        events = {
            state.normalized_event_id: (
                self.repository.get_event(state.normalized_event_id),
                self.repository.list_raw_references(state.normalized_event_id),
            )
            for _, state, _ in raw
            if state.normalized_event_id is not None
        }
        return dict(zip(ids, raw, strict=True)), events

    def verify_existing(self, previous):
        archived, events = self.stable_snapshot()
        for current, old in ((archived, previous[0]), (events, previous[1])):
            require(
                all(current.get(key) == evidence for key, evidence in old.items()),
                "Restart changed previously committed evidence",
            )

    def verify_trace(self):
        archived, events = self.stable_snapshot()
        ends = self.latest()
        require(
            sum(ends.values()) == len(self.expected) + 2,
            "Unexpected Kafka delivery count",
        )
        require(len(archived) == len(self.expected), "Unexpected raw identity count")
        seen = Counter()
        per_source = defaultdict(Counter)
        observed_ids = set()
        with (
            self.http["test_consumer"](
                self.settings, f"{self.group}-readback"
            ) as kafka,
            self.raw.read() as reader,
        ):
            for partition, end in ends.items():
                if end:
                    kafka.assign(self.topic, partition, 0)
                for offset in range(end):
                    record = self.http["wait_until"](
                        lambda: kafka.poll(0.1), 8, "Kafka readback timed out"
                    )
                    require(
                        (record.partition, record.offset) == (partition, offset),
                        "Unexpected Kafka coordinates",
                    )
                    envelope = deserialize_envelope(record.value)
                    coordinate = KafkaCoordinates(
                        stream=self.stream,
                        topic=self.topic,
                        partition=partition,
                        offset=offset,
                    )
                    receipt = reader.get_receipt(coordinate)
                    body, outcome = self.direct.get(
                        (partition, offset),
                        (self.expected.get(envelope.message_id), "ARCHIVED"),
                    )
                    require(
                        body is not None
                        and receipt is not None
                        and receipt.outcome == outcome,
                        "Kafka delivery lacks the expected SQLite receipt",
                    )
                    seen[outcome] += 1
                    counts = per_source[body["external_source_id"]]
                    counts["http_accepted"] += 1
                    counts["kafka_delivered"] += 1
                    counts["receipts"] += 1
                    require(
                        all(
                            envelope.model_dump(mode="json", exclude_none=True).get(key)
                            == value
                            for key, value in body.items()
                        )
                        and receipt.metadata.model_dump()
                        == envelope.model_dump(exclude={"payload"})
                        and receipt.fingerprint == record_fingerprint(record)
                        and receipt.value_sha256 == sha256(record.value).hexdigest(),
                        "HTTP, Kafka wire and receipt evidence differ",
                    )
                    if outcome == "QUARANTINED":
                        quarantine = reader.get_quarantine(receipt.receipt_id)
                        require(
                            quarantine is not None
                            and quarantine.reason
                            is QuarantineReason.MESSAGE_ID_CONFLICT
                            and (
                                quarantine.value_bytes,
                                quarantine.key_bytes,
                                quarantine.headers,
                            )
                            == (record.value, record.key, record.headers),
                            "Conflict evidence differs",
                        )
                    if outcome != "ARCHIVED":
                        require(
                            receipt.raw_record_id is not None
                            and archived[receipt.raw_record_id][0].message_id
                            == body["message_id"],
                            "Retry/conflict points to another identity",
                        )
                        continue
                    raw, state, _ = archived[receipt.raw_record_id]
                    expected_raw = base64.b64decode(body["payload"], validate=True)
                    context = self.contexts[raw.source.external_source_id]
                    require(
                        raw.raw_payload == expected_raw
                        and (
                            raw.time_context.model_dump(exclude_none=True)
                            if raw.time_context
                            else None
                        )
                        == body.get("time_context")
                        and raw.payload_sha256 == sha256(expected_raw).hexdigest()
                        and raw.payload_size_bytes == len(expected_raw)
                        and raw.source.model_dump()
                        == {
                            field: getattr(envelope, field)
                            for field in type(raw.source).model_fields
                        }
                        and (
                            raw.source.environment_id,
                            raw.source.source_id,
                            raw.source.binding_id,
                            raw.source.client_id,
                            raw.source.source_config,
                        )
                        == (
                            context.environment_id,
                            context.source_id,
                            context.binding_id,
                            context.client_id,
                            context.source_config,
                        ),
                        "Archived payload or trusted source snapshot differs",
                    )
                    require(
                        state.status in TERMINAL
                        and state.attempt_count == 1
                        and state.processing_unit_id == str(raw.raw_record_id)
                        and raw.message_id not in observed_ids,
                        "Unexpected normalization state or duplicated archive",
                    )
                    observed_ids.add(raw.message_id)
                    counts["raw_archived"] += 1
                    counts[state.quality_decision] += 1
                    counts[state.status] += 1
                    self.verify_decision(raw, state, events, counts)
        require(
            observed_ids == self.expected.keys()
            and seen["DUPLICATE"] == seen["QUARANTINED"] == 1
            and set(self.storage.ready) == events.keys(),
            "Receipt outcomes or normalized lineage are incomplete",
        )
        environment = next(iter(self.contexts.values())).environment_id
        require(
            all(event.graph_eligible for event, _ in events.values()),
            "Committed event is ineligible for handoff",
        )
        handoff = NORMALIZATION["verify_graph_handoff"](
            self.storage, environment, events
        )
        with self.database.read_only() as connection:
            require(
                connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                and not connection.execute("PRAGMA foreign_key_check").fetchall(),
                "Temporary SQLite integrity check failed",
            )
        emit(
            "traceability_and_handoff",
            {
                "status": "PASS",
                "sources": dict(per_source),
                "receipt_outcomes": dict(seen),
                "committed_offsets": self.committed(),
                "graph_handoff": handoff,
            },
        )

    def verify_decision(self, raw, state, events, counts):
        external_id = raw.source.external_source_id
        if state.normalized_event_id is None:
            require(
                external_id == "ansible-01"
                and state.status == "FAILED"
                and state.quality_decision == "NOT_EVALUATED"
                and state.stage == "MAP"
                and {"MISSING_DATA", "REQUIRED_TARGET_MISSING"}
                <= set(state.diagnostics),
                "Unexpected normalization failure or Ansible fragment diagnosis",
            )
            counts["rejected_at_mapping"] += 1
            return
        counts["normalized_committed"] += 1
        event, refs = events[state.normalized_event_id]
        ready = self.storage.ready[event.event_id]
        mapping = ready.build.mapping
        counts["known_time"] += 1
        counts[f"toolkit_{event.validation_status}"] += 1
        require(
            state.status == "COMPLETED"
            and state.quality_decision == "READY"
            and (event.processing_run_id, event.processing_unit_id)
            == (state.processing_run_id, state.processing_unit_id)
            and (event.environment_id, event.source_id)
            == (raw.source.environment_id, raw.source.source_id)
            and event.mapping_ref in self.registry.references
            and event.mapping_ref == ready.decision.mapping_ref
            and (
                event.schema_version,
                event.schema_compile_version,
                event.schema_sha256,
            )
            == (SCHEMA_VERSION, SCHEMA_COMPILE_VERSION, SCHEMA_SHA256)
            and event.transform_revisions
            == ready.decision.provenance.transform_revisions
            and event.toolkit_version == TOOLKIT_VERSION
            and event.event_time is not None
            and event.validation_status in {"VALID", "VALID_WITH_WARNINGS"}
            and event.payload_json.encode("utf-8")
            == ready.decision.toolkit_result.final.json_bytes
            and event.payload_sha256
            == sha256(event.payload_json.encode("utf-8")).hexdigest()
            and event.validation_report
            == ready.decision.toolkit_report_reference.report_json
            and event.validation_report_sha256
            == sha256(event.validation_report).hexdigest(),
            "Committed event differs from the READY handoff",
        )
        require(
            mapping.preparation.producer_attestation is None
            and not mapping.source_evidence.attribution_refs
            and APPROVAL_KEY not in raw.source.source_config
            and "PRODUCER_EVIDENCE_MISSING" in state.diagnostics
            and tuple(json.loads(ref.reference_json) for ref in refs)
            == ready.decision.provenance.raw_refs
            and tuple((ref.ordinal, ref.raw_record_id) for ref in refs)
            == ((0, raw.raw_record_id),),
            "Unexpected independent attribution or changed ordered raw references",
        )
        if external_id == "linux-auth-01":
            context = raw.time_context
            time_evidence = mapping.source_evidence.time
            require(
                context is not None
                and context.source_ref is not None
                and time_evidence is not None
                and time_evidence.origin == "ingestion_metadata"
                and time_evidence.references[0] == mapping.preparation.raw_reference
                and time_evidence.references[1]["source_ref"] == context.source_ref
                and event.event_time
                == json.loads(event.payload_json)["time"]
                == NORMALIZATION["RUNTIME"]["expected_syslog_time"](
                    raw.raw_payload, context.year, context.utc_offset
                ),
                "OpenSSH timestamp or its source differs from the archived context",
            )
            counts["time_verified"] += 1

    def run(self, simulator, gateway, selected, snapshots):
        flow = next(fixture for fixture in selected if fixture.source == "suricata-01")
        self.authorize_rejections(gateway, flow)
        with RAW["running"](self.settings, self.raw) as raw_owner:
            with normalizing(self.settings, self.database, self.pipeline) as norm_owner:
                raw, ready = self.replay(
                    simulator, gateway, selected, raw_owner, norm_owner
                )
                for index, fixture in enumerate(snapshots, start=1):
                    self.send(
                        gateway, self.message(f"ansible-snapshot-{index}", fixture)
                    )
                raw += len(snapshots)
                ready += len(snapshots)
                self.wait_counts((raw, raw, 0, raw, ready), raw_owner, norm_owner)
                emit(
                    "ansible_snapshots",
                    {"status": "PASS", "normalized_committed": len(snapshots)},
                )

                if self.args.graph_uri:
                    before = self.stable_snapshot()
                    original = next(
                        body
                        for body in self.expected.values()
                        if body["external_source_id"] == flow.source
                    )
                    self.send(gateway, original, "DUPLICATE")
                    self.send(
                        gateway,
                        {
                            **original,
                            "payload": base64.b64encode(flow.raw + b"\n").decode(
                                "ascii"
                            ),
                        },
                        "QUARANTINED",
                    )
                    self.wait_counts(
                        (raw, raw + 2, 1, raw, ready), raw_owner, norm_owner
                    )
                    after = self.stable_snapshot()
                    require(
                        after[1] == before[1]
                        and all(
                            after[0][key][:2] == row[:2]
                            for key, row in before[0].items()
                        ),
                        "Retry or conflict changed original evidence or normalized events",
                    )
                    self.verify_trace()
                    emit(
                        "idempotency",
                        {
                            "status": "PASS",
                            "new_raw": 0,
                            "new_normalized": 0,
                            "duplicate": 1,
                            "quarantine": 1,
                        },
                    )
                    return

                original = self.message("repeat-flow", flow)
                self.send(gateway, original)
                self.wait_counts(
                    (raw + 1, raw + 1, 0, raw + 1, ready + 1), raw_owner, norm_owner
                )
                before_raw, before_events = self.stable_snapshot()
                self.send(gateway, original, "DUPLICATE")
                self.send(
                    gateway,
                    self.message("repeat-flow", flow, payload=flow.raw + b"\n"),
                    "QUARANTINED",
                )
                self.send(gateway, self.message("same-bytes-new-message", flow))
                raw += 2
                ready += 2
                self.wait_counts((raw, raw + 2, 1, raw, ready), raw_owner, norm_owner)
                after_raw, after_events = self.stable_snapshot()
                require(
                    all(
                        after_raw[key][:2] == evidence[:2]
                        for key, evidence in before_raw.items()
                    )
                    and all(
                        after_events[key] == event
                        for key, event in before_events.items()
                    ),
                    "Retry or conflict changed original raw evidence or normalized event",
                )
                repeated, distinct = (
                    next(
                        (item, state)
                        for item, state, _ in after_raw.values()
                        if item.message_id == name
                    )
                    for name in ("repeat-flow", "same-bytes-new-message")
                )
                require(
                    repeated[0].raw_record_id != distinct[0].raw_record_id
                    and repeated[0].raw_payload == distinct[0].raw_payload
                    and repeated[1].normalized_event_id
                    != distinct[1].normalized_event_id
                    and all(
                        state.normalized_event_id in after_events
                        for _, state in (repeated, distinct)
                    ),
                    "Two message IDs with the same payload did not have separate raw and normalized identities",
                )
                emit(
                    "idempotency",
                    {
                        "status": "PASS",
                        "new_raw": 2,
                        "new_normalized": 2,
                        "duplicate": 1,
                        "quarantine": 1,
                    },
                )

                self.send(
                    gateway, self.message("no-approval-flow", flow, source=UNAPPROVED)
                )
                raw += 1
                ready += 1
                self.wait_counts((raw, raw + 2, 1, raw, ready), raw_owner, norm_owner)
            original = self.stable_snapshot()
            self.send(gateway, self.message("normalization-backlog", flow))
            self.wait_counts((raw + 1, raw + 3, 1, raw, ready), raw_owner)
            with self.raw.read() as reader:
                record = reader.get_by_message(
                    self.contexts[flow.source].client_id, "normalization-backlog"
                )
                require(
                    record is not None
                    and reader.get_processing_state(record.raw_record_id).status
                    == "PENDING",
                    "Expected a genuine PENDING raw backlog while normalization was stopped",
                )
            with normalizing(self.settings, self.database, self.pipeline) as norm_owner:
                raw += 1
                ready += 1
                self.wait_counts((raw, raw + 2, 1, raw, ready), raw_owner, norm_owner)
                self.verify_existing(original)
        emit("normalization_restart", {"status": "PASS", "raw_backlog_drained": 1})

        original = self.stable_snapshot()
        committed = self.committed()
        ends = self.latest()
        with normalizing(self.settings, self.database, self.pipeline) as norm_owner:
            self.send(gateway, self.message("kafka-backlog", flow))
            require(
                sum(self.latest().values()) == sum(ends.values()) + 1
                and self.committed() == committed
                and sql_counts(self.database) == (raw, raw + 2, 1, raw, ready),
                "Expected a genuine Kafka backlog while the raw worker was stopped",
            )
            resumed = self.settings.model_copy(
                update={
                    "raw_worker_allow_bootstrap": any(
                        end == 0 and committed[part] is None
                        for part, end in ends.items()
                    )
                }
            )
            with RAW["running"](resumed, self.raw) as raw_owner:
                self.wait_counts(
                    (raw + 1, raw + 3, 1, raw + 1, ready + 1), raw_owner, norm_owner
                )
                self.verify_existing(original)
        emit("raw_consumer_restart", {"status": "PASS", "kafka_backlog_drained": 1})
        self.verify_trace()


def cleanup(admin, topic, group, wait):
    for name, future in admin.delete_consumer_groups(
        [group, f"{group}-readback"], request_timeout=10
    ).items():
        try:
            future.result(12)
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.GROUP_ID_NOT_FOUND:
                raise ACQUISITION["VerificationError"](
                    f"Could not delete owned test group {name}"
                ) from None
    admin.delete_topics([topic], operation_timeout=10, request_timeout=12)[
        topic
    ].result(13)
    wait(
        lambda: topic not in admin.list_topics(timeout=4).topics,
        16,
        "Test topic deletion was not confirmed",
    )
    emit("broker_cleanup", {"status": "PASS", "topic": topic, "group": group})


def main(args):
    with TemporaryDirectory(prefix=f"int07i-{uuid4().hex[:16]}-") as folder:
        workspace = Path(folder).resolve()
        http, topic, group = http_tools(workspace, args.broker)
        executable, admin = preflight(args, http, topic)
        (workspace / "broker").write_text(args.broker, encoding="ascii")
        fixtures, _ = NORMALIZATION["RUNTIME"]["load_verified_archive"](
            args.sample, args.archive
        )
        pack, snapshots = fixtures[:-2], fixtures[-2:]
        with simulator_server(
            executable, args.simulator, workspace, http["wait_until"]
        ) as (simulator, sim_port):
            selected, _ = catalog(simulator, pack, args.sample)
            try:
                http["ensure_topic"](admin)
                acceptance = Acceptance(args, workspace, http, topic, group, admin)
                with http["test_server"](workspace, "INT.07I gateway") as (
                    gateway,
                    _,
                    gateway_port,
                ):
                    require(
                        gateway.get(http["HEALTH"]).status_code == 200,
                        "Gateway acquisition readiness failed",
                    )
                    emit(
                        "listeners",
                        {
                            "status": "PASS",
                            "gateway_port": gateway_port,
                            "simulator_port": sim_port,
                        },
                    )
                    acceptance.run(simulator, gateway, selected, snapshots)
                if args.graph_uri:
                    projection = runpy.run_path(
                        str(SCRIPT.with_name("verify-graph-projection.py"))
                    )
                    settings = Settings(
                        _env_file=None,
                        neo4j_uri=args.graph_uri,
                        neo4j_password="disposable-test",
                    )
                    with open_driver(settings) as driver:
                        result = projection["verify_sync"](
                            driver, acceptance.database, workspace
                        )
                    emit("graph_sync", result)
            finally:
                if topic in admin.list_topics(timeout=4).topics:
                    cleanup(admin, topic, group, http["wait_until"])
    emit("acceptance", {"status": "PASS", "temporary_database_removed": True})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulator", type=Path)
    parser.add_argument("--sample", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--broker", default="127.0.0.1:9092")
    parser.add_argument(
        "--rate", type=int, default=20, choices=range(1, 101), metavar="1..100"
    )
    parser.add_argument("--allow-draft", action="store_true")
    parser.add_argument(
        "--graph-uri",
        help="Bolt URI of an empty, initialized disposable Neo4j database",
    )
    parser.add_argument("--serve", nargs=3, help=argparse.SUPPRESS)
    options = parser.parse_args()
    try:
        if options.serve:
            folder, capacity, timeout = options.serve
            workspace = Path(folder).resolve()
            http, _, _ = http_tools(
                workspace, (workspace / "broker").read_text(encoding="ascii")
            )
            asyncio.run(http["serve"](workspace, int(capacity), float(timeout)))
        else:
            if not all(
                (
                    options.simulator,
                    options.sample,
                    options.archive,
                    options.allow_draft,
                )
            ):
                parser.error(
                    "Specify --simulator, --sample, --archive and --allow-draft"
                )
            if options.graph_uri and (
                not options.graph_uri.startswith("bolt://")
                or not valid_broker(options.graph_uri.removeprefix("bolt://"))
            ):
                parser.error(
                    "--graph-uri must be a Bolt loopback URI with an explicit port"
                )
            main(options)
    except Blocked as exc:
        emit("acceptance", {"status": "BLOCKED", "reason": str(exc)})
        raise SystemExit(2) from None
    except (ACQUISITION["VerificationError"], RAW["VerificationError"]) as exc:
        emit("acceptance", {"status": "FAIL", "reason": str(exc)})
        raise SystemExit(1) from None
    except Exception as exc:  # noqa: BLE001 - Native errors and request objects may contain evidence.
        emit("acceptance", {"status": "FAIL", "reason": type(exc).__name__})
        raise SystemExit(1) from None
