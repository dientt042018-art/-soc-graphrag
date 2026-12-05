"""Run isolated INT.03D HTTP-to-Kafka checks. --interrupt stops only the local Compose broker."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from time import monotonic, sleep
from uuid import uuid4

import httpx
import uvicorn
from confluent_kafka import KafkaError, KafkaException, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic, OffsetSpec
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.kafka import KafkaAdmin, KafkaConsumer
from soc_graphrag.infrastructure.kafka.coordinator import CoordinatorState
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.main import create_app
from soc_graphrag.modules.acquisition.contracts import deserialize_envelope
from soc_graphrag.modules.acquisition.limits import (
    MAX_HTTP_BODY_BYTES,
    MAX_RAW_PAYLOAD_BYTES,
)
from soc_graphrag.modules.source_registry.credentials import parse_api_key
from soc_graphrag.modules.source_registry.provisioning import (
    load_config,
    provision_sources,
)
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService

TOPIC = "soc.test.int03d.v1"
RAW_TOPIC = "soc.raw.logs.v1"
BROKER = "127.0.0.1:9092"
LOGS = "/api/v1/logs"
HEALTH = "/health/acquisition"
LIVE = "/api/v1/health/live"
SOURCES = ("suricata-01", "linux-auth-01", "ansible-01")
PARTITIONS = range(3)
COMPOSE = ("docker", "compose", "-p", "soc-graphrag-dev")
FAULT_CASES = range(20, 25)
RECEIVE_TIMEOUT = 8


class VerificationError(RuntimeError):
    """Only fixed messages or safe operational details are included."""


def require(condition, message):
    if not condition:
        raise VerificationError(message)


def emit(message):
    print(message, flush=True)


def wait_until(check, timeout, message):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if result := check():
            return result
        sleep(0.05)
    raise VerificationError(message)


def server_settings(workspace, capacity, caller_timeout):
    return Settings(
        _env_file=None, api_host="127.0.0.1", neo4j_password="", sqlite_path=workspace / "test.sqlite3",
        kafka_bootstrap_servers=BROKER, kafka_raw_topic=TOPIC, kafka_metadata_timeout_s=0.75,
        acquisition_request_capacity=capacity, kafka_producer_caller_wait_timeout_s=caller_timeout,
    )


def isolated_database(settings, workspace):
    require(settings.sqlite_database == workspace / "test.sqlite3", "Unexpected effective SQLite path")
    require(settings.sqlite_database.is_file(), "The provisioned temporary SQLite file is missing")
    require(settings.sqlite_database != Settings().sqlite_database, "The test database matches the SOC database")
    require(settings.kafka_raw_topic == TOPIC and settings.kafka_bootstrap_servers == BROKER,
            "Effective Kafka settings do not match the isolated fixture")


async def serve(workspace, capacity, caller_timeout):
    settings = server_settings(workspace, capacity, caller_timeout)
    isolated_database(settings, workspace)
    app = create_app(settings)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.setblocking(False)
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=port, lifespan="on", access_log=False, proxy_headers=False,
            log_level="critical", timeout_graceful_shutdown=5,
        ))

        async def monitor():
            while not server.should_exit:
                if server.started and not (workspace / "ready.json").exists():
                    runtime = app.state.acquisition
                    evidence = {
                        "pid": os.getpid(), "parent_pid": os.getppid(), "port": port,
                        "database": str(app.state.infrastructure.sqlite.path),
                        "topic": runtime._topic, "capacity": capacity, "caller_timeout": caller_timeout,
                        "native_timeout_ms": settings.kafka_delivery_timeout_ms,
                    }
                    handoff = workspace / "ready.tmp"
                    handoff.write_text(json.dumps(evidence), encoding="utf-8")
                    handoff.replace(workspace / "ready.json")
                if (workspace / "stop").exists():
                    server.should_exit = True
                    break
                await asyncio.sleep(0.05)

        watcher = asyncio.create_task(monitor())
        try:
            await server.serve(sockets=[listener])
            require(server.started, "Uvicorn startup did not complete")
            runtime = app.state.acquisition
            health = runtime._coordinator.health()
            require(not runtime.admit(), "Acquisition admission remained open after lifespan shutdown")
            require(health.state is CoordinatorState.STOPPED and not health.thread_alive
                    and not (health.queued or health.pending), "Coordinator owner did not stop cleanly")
            (workspace / "closed").touch()
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)


def read_handoff(workspace, process, capacity, caller_timeout):
    path = workspace / "ready.json"

    def ready():
        require(process.poll() is None, "Test Uvicorn process exited during startup")
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    info = wait_until(ready, 15, "Test Uvicorn startup deadline elapsed")
    # The Windows venv executable can launch the interpreter as its own child.
    require(process.pid in (info["pid"], info["parent_pid"]) and 0 < info["port"] <= 65535,
            "Unexpected test listener")
    require(Path(info["database"]) == workspace / "test.sqlite3" and info["topic"] == TOPIC,
            "Running API did not report the isolated SQLite file and Kafka topic")
    require(info["capacity"] == capacity and info["caller_timeout"] == caller_timeout
            and info["native_timeout_ms"] == 10_000, "Unexpected effective test limits")
    emit(f"ISOLATION pid={info['pid']} launcher={process.pid} port={info['port']} "
         f"database={info['database']} topic={TOPIC} capacity={capacity}")
    return info["port"], info["pid"]


@contextmanager
def test_server(workspace, label, *, capacity=32, caller_timeout=12.0):
    for filename in ("ready.json", "closed", "stop"):
        (workspace / filename).unlink(missing_ok=True)
    process = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--serve", str(workspace), str(capacity), str(caller_timeout)],
        cwd=PROJECT_ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    port = None
    try:
        port, server_pid = read_handoff(workspace, process, capacity, caller_timeout)
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=18, trust_env=False) as http:
            yield http, server_pid, port
    finally:
        (workspace / "stop").touch()
        try:
            process.wait(timeout=24)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=5)
            raise VerificationError("Only the test Uvicorn process was terminated after its shutdown deadline") from None
        require(process.returncode == 0 and (workspace / "closed").is_file(),
                "Uvicorn did not confirm closed admission and a stopped coordinator owner")
        emit(f"LIFECYCLE {label} admission=closed owner=stopped queued=0 pending=0")
        if port is not None:
            with socket.socket() as probe:
                probe.settimeout(1)
                result = probe.connect_ex(("127.0.0.1", port))
            require(result != 0, "Test localhost listener remains reachable after its process exited")
        emit(f"CLEANUP {label} pid={process.pid} exited listener=closed")


def native_admin():
    return AdminClient({"bootstrap.servers": BROKER})


def offsets(topic, admin=None):
    admin = native_admin() if admin is None else admin
    metadata = admin.list_topics(timeout=5).topics.get(topic)
    require(metadata is not None and metadata.error is None and set(metadata.partitions) == set(PARTITIONS),
            "Expected metadata for all three topic partitions")
    requests = {TopicPartition(topic, partition): OffsetSpec.latest() for partition in PARTITIONS}
    futures = admin.list_offsets(requests, request_timeout=5)
    return {partition.partition: future.result(6).offset for partition, future in futures.items()}


def ensure_topic(admin):
    topic = admin.list_topics(timeout=5).topics.get(TOPIC)
    created = topic is None
    if created:
        result = admin.create_topics([NewTopic(TOPIC, 3, 1)], operation_timeout=5, request_timeout=7)
        try:
            result[TOPIC].result(8)
        except KafkaException as exc:
            if not exc.args or exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise
            created = False

    def ready():
        metadata = admin.list_topics(timeout=3).topics.get(TOPIC)
        if metadata is None or metadata.error is not None:
            return False
        require(set(metadata.partitions) == set(PARTITIONS) and
                all(len(p.replicas) == 1 for p in metadata.partitions.values()), "Unexpected isolated topic topology")
        return all(p.leader >= 0 for p in metadata.partitions.values())

    wait_until(ready, 10, "Isolated topic leaders did not become ready")
    emit(f"TOPIC {TOPIC} created={created} partitions=3 rf=1")


@contextmanager
def test_consumer(settings, group):
    # Verification reads use a longer Kafka socket timeout than the outage health probe.
    consumer = KafkaConsumer(settings.model_copy(update={"kafka_metadata_timeout_s": 3.0}), group_id=group)
    try:
        yield consumer
    finally:
        consumer.close()


class Verification:
    def __init__(self, workspace, run_id):
        self.workspace = workspace
        self.run_id = run_id
        self.results = {}
        self.receipts = set()
        self.settings = server_settings(workspace, 32, 12.0)
        self.database = SQLiteDatabase(self.settings.sqlite_database)
        require(self.database.path == workspace / "test.sqlite3"
                and self.database.path != Settings().sqlite_database and not self.database.path.exists(),
                "Temporary SQLite path does not match the isolated workspace")
        config = load_config(PROJECT_ROOT / "resources/source_registry/development.json")
        with self.database.connect(immediate=True) as connection:
            apply_migrations(connection)
            result = provision_sources(SourceRepository(connection), config)
            require(result.created == 8 and result.unchanged == 0, "Development registry provisioning did not create 8 rows")
        registry = SourceRegistryService(self.database)
        issued = registry.issue_credential(config.client.client_id)
        self._key = issued.api_key.get_secret_value()
        secret = parse_api_key(issued.api_key).secret.get_secret_value()
        self._sensitive = (self._key.encode(), secret.encode(), hashlib.sha256(secret.encode()).hexdigest().encode())
        self.contexts = {source: registry.authorize_ingestion(issued.api_key, source) for source in SOURCES}
        self.dump = self.snapshot()

    def snapshot(self):
        with self.database.read_only() as connection:
            return tuple(connection.iterdump())

    def record(self, number, state, details):
        self.results[number] = state
        emit(f"AV-{number:02} {state} {details}")

    def check(self, number, action):
        try:
            result = action()
        except VerificationError as exc:
            self.record(number, "FAIL", str(exc))
        except Exception as exc:  # noqa: BLE001 - Report a safe case result for any unexpected error.
            self.record(number, "FAIL", type(exc).__name__)
        else:
            self.record(number, "PASS", result)

    def fixture(self, suffix, raw, *, source=SOURCES[0], content_type="application/json"):
        return {
            "contract_version": "1.0", "message_id": f"{self.run_id}-{suffix}", "external_source_id": source,
            "log_type_hint": "synthetic", "content_type": content_type, "payload_encoding": "base64",
            "payload": base64.b64encode(raw).decode("ascii"),
        }

    def headers(self, **overrides):
        return {"Authorization": f"Bearer {self._key}", **overrides}

    def safe_response(self, response, payload=None):
        markers = self._sensitive + ((payload.encode(), base64.b64decode(payload)) if payload else ())
        require(not any(marker and marker in response.content for marker in markers),
                "HTTP response exposed a secret or fixture payload")
        require(b"Traceback" not in response.content and b"KafkaException" not in response.content,
                "HTTP response exposed internal exception details")

    def send(self, http, fixture):
        beginning = datetime.now(UTC)
        response = http.post(LOGS, json=fixture, headers=self.headers())
        return response, beginning, datetime.now(UTC)

    def rejected(self, response, status, code, outcome="not_enqueued", payload=None):
        self.safe_response(response, payload)
        require(response.status_code == status, f"Expected HTTP {status}; observed {response.status_code}")
        data = response.json()
        require(set(data) == {"status", "error"} and data["status"] == (
            "rejected" if outcome == "not_enqueued" else "unconfirmed"), "Unexpected HTTP error status")
        error = data["error"]
        require(set(error) == {"code", "message", "delivery_outcome"} and error["code"] == code
                and error["delivery_outcome"] == outcome and bool(error["message"]), "Unexpected HTTP error body")
        return status

    def confirmed(self, consumer, fixture, received):
        response, before, after = received
        self.safe_response(response, fixture["payload"])
        require(response.status_code == 202, f"Expected HTTP 202; observed {response.status_code}")
        result = response.json()
        require(set(result) == {"status", "message_id", "delivery"} and result["status"] == "accepted"
                and result["message_id"] == fixture["message_id"], "Receipt did not match the HTTP submission")
        delivery = result["delivery"]
        require(set(delivery) == {"topic", "partition", "offset"} and delivery["topic"] == TOPIC
                and delivery["partition"] in PARTITIONS and delivery["offset"] >= 0, "Invalid Kafka receipt")
        location = (delivery["partition"], delivery["offset"])
        require(location not in self.receipts, "Receipt coordinates were reused across accepted submissions")
        self.receipts.add(location)
        consumer.assign(TOPIC, *location)
        record = wait_until(lambda: consumer.poll(0.2), RECEIVE_TIMEOUT, "Kafka receipt could not be read")
        require((record.topic, record.partition, record.offset) == (TOPIC, *location) and record.value is not None,
                "Kafka readback did not match receipt coordinates")
        context = self.contexts[fixture["external_source_id"]]
        require(record.key == f"{context.environment_id}:{context.source_id}".encode(), "Unexpected Kafka key")
        envelope = deserialize_envelope(record.value)
        for field in ("environment_id", "client_id", "source_id", "binding_id", "credential_id",
                      "external_source_id", "source_type_hint", "producer_hint", "source_config"):
            require(getattr(envelope, field) == getattr(context, field), f"Envelope field mismatch: {field}")
        for field in ("message_id", "contract_version", "log_type_hint", "payload_encoding", "content_type", "payload"):
            require(getattr(envelope, field) == fixture[field], f"Envelope field mismatch: {field}")
        require(before <= envelope.received_at <= envelope.authorized_at <= after
                and envelope.received_at.tzinfo == envelope.authorized_at.tzinfo == UTC, "Unexpected UTC timestamps")
        raw = base64.b64decode(fixture["payload"], validate=True)
        require(envelope.validated_payload.raw == raw and envelope.payload_size_bytes == len(raw)
                and envelope.payload_sha256 == hashlib.sha256(raw).hexdigest(), "Raw bytes, size or hash mismatch")
        require(not any(key in envelope.model_dump() for key in ("event_time", "raw_record_id", "normalized_event_id")),
                "Envelope contains a downstream field")
        require(not any(marker in record.value for marker in self._sensitive), "Envelope exposed credential material")
        return f"{location[0]}:{location[1]} bytes={len(raw)}"

    @staticmethod
    def readiness(http):
        response = http.get(HEALTH)
        require(response.status_code == 200 and response.json() == {"status": "ready"}, "Acquisition is not ready")
        return "HTTP 200 ready"

    def normal(self):
        with test_server(self.workspace, "normal") as (http, _, _):
            self.check(1, lambda: self.readiness(http))
            fixtures = (
                self.fixture("suricata", b'{"event_type":"flow","src_ip":"192.0.2.10"}'),
                self.fixture("openssh", b"synthetic sshd: session opened for fixture\n",
                             source=SOURCES[1], content_type="text/plain"),
                self.fixture("ansible", b'{"hosts":["fixture.example"],"inventory":true}', source=SOURCES[2]),
                self.fixture("binary", b"\xff\xfe\x00\r\n\x80", content_type="application/octet-stream"),
                self.fixture("opaque-json", b"{invalid JSON fixture"),
                self.fixture("cap", bytes(range(256)) * (MAX_RAW_PAYLOAD_BYTES // 256)),
            )
            with test_consumer(self.settings, f"soc-int03d-{self.run_id}-normal") as consumer:
                for number, fixture in enumerate(fixtures, 2):
                    self.check(number, lambda fixture=fixture: "HTTP 202 receipt=" + self.confirmed(
                        consumer, fixture, self.send(http, fixture),
                    ))
                self.check(8, lambda: self.confirmed_normal_group(len(fixtures)))
                self.invalid_group(http)
                self.check(16, lambda: self.concurrent_group(http, consumer))
                self.check(18, lambda: self.repeat(http, consumer, same_id=True))
                self.check(19, lambda: self.repeat(http, consumer, same_id=False))
        self.record(25, "PASS", "Lifespan closed admission; owner stopped with zero queued and pending")
        self.record(26, "PASS", "Uvicorn subprocess exited and loopback listener refused connections")
        self.check(17, self.backpressure)

    def confirmed_normal_group(self, expected):
        require(all(self.results.get(n) == "PASS" for n in range(2, 8)) and len(self.receipts) == expected,
                "At least one normal receipt did not pass readback")
        return f"{expected} receipts read; IDs, source snapshot, UTC, partition key, raw bytes and SHA-256 matched"

    def invalid_group(self, http):
        before = offsets(TOPIC)
        fixture = self.fixture("rejected", b"isolated rejected fixture")
        payload = fixture["payload"]

        def run_tests(cases):
            statuses = [self.rejected(response, status, code, payload=payload) for response, status, code in cases]
            return f"HTTP {','.join(map(str, statuses))}"

        def json_error(data, status, code, headers=None):
            return http.post(LOGS, json=data, headers=self.headers() if headers is None else headers), status, code

        def body_error(data, status, code, **headers):
            request_headers = self.headers(**{"Content-Type": "application/json", **headers})
            return http.post(LOGS, content=data, headers=request_headers), status, code

        self.check(9, lambda: run_tests([
            json_error(fixture, 401, "authentication_rejected", {}),
            json_error(fixture, 401, "authentication_rejected", {"Authorization": "Bearer fixture-invalid"}),
        ]))
        self.check(10, lambda: run_tests([
            json_error({**fixture, "external_source_id": "unbound-int03d"}, 403, "authorization_rejected"),
        ]))
        self.check(11, lambda: run_tests([
            body_error(b'{"open":', 400, "invalid_json"),
            body_error(b'{"message_id":"first","message_id":"second"}', 400, "invalid_json"),
        ]))
        self.check(12, lambda: run_tests([
            json_error({**fixture, field: value}, 422, code) for field, value, code in (
                ("source_id", "untrusted", "invalid_contract"), ("contract_version", "2.0", "unsupported_version"),
                ("payload", "Zh==", "invalid_base64"),
            )
        ]))
        self.check(13, lambda: run_tests([
            body_error(b" " * (MAX_HTTP_BODY_BYTES + 1), 413, "body_too_large"),
            json_error(self.fixture("over-raw", b"x" * (MAX_RAW_PAYLOAD_BYTES + 1)), 413, "payload_too_large"),
        ]))
        self.check(14, lambda: run_tests([
            body_error(b"{}", 415, "unsupported_content_type", **{"Content-Type": "text/plain"}),
            body_error(b"{}", 415, "unsupported_content_encoding", **{"Content-Encoding": "gzip"}),
        ]))
        after = offsets(TOPIC)
        self.check(15, lambda: self.equal_offsets(before, after))

    @staticmethod
    def equal_offsets(before, after):
        require(before == after, "Rejected group changed test topic offsets")
        return f"test topic latest offsets before={before} after={after}"

    def concurrent_group(self, http, consumer):
        size = 16
        fixtures = [self.fixture(f"concurrent-{i}", f"synthetic concurrent record {i}".encode(),
                                 source=SOURCES[i % len(SOURCES)], content_type="text/plain") for i in range(size)]
        barrier = Barrier(size, timeout=5)

        def send_together(fixture):
            barrier.wait()
            return self.send(http, fixture)

        with ThreadPoolExecutor(max_workers=size) as pool:
            results = list(pool.map(send_together, fixtures))
        locations = [self.confirmed(consumer, fixture, result).split()[0]
                     for fixture, result in zip(fixtures, results, strict=True)]
        return f"HTTP 202 x{size}; distinct readback coordinates={','.join(locations)}"

    def repeat(self, http, consumer, *, same_id):
        suffix = "retry" if same_id else "same-raw"
        a = self.fixture(f"{suffix}-a", b"same synthetic bytes for both requests")
        b = a if same_id else {**a, "message_id": f"{self.run_id}-{suffix}-b"}
        first = self.confirmed(consumer, a, self.send(http, a))
        second = self.confirmed(consumer, b, self.send(http, b))
        return f"HTTP 202 twice receipt={first}; receipt={second}"

    def backpressure(self):
        before = offsets(TOPIC)
        with test_server(self.workspace, "admission", capacity=1) as (http, _, port):
            with socket.create_connection(("127.0.0.1", port), timeout=2) as slow:
                headers = (
                    f"POST {LOGS} HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {self._key}\r\n"
                    "Content-Type: application/json\r\nContent-Length: 256\r\nConnection: close\r\n\r\n{"
                )
                slow.sendall(headers.encode())

                def full():
                    response = http.post(LOGS)
                    require(response.status_code in (401, 503), "Unexpected HTTP status while waiting for admission")
                    return response if response.status_code == 503 else None

                wait_until(full, 4, "Partial HTTP request did not occupy the admission slot")
                other = self.fixture("capacity", b"must not be sent while admission is full")
                response, _, _ = self.send(http, other)
                self.rejected(response, 503, "admission_unavailable", payload=other["payload"])
            wait_until(lambda: http.post(LOGS).status_code == 401, 4, "Admission slot not released on disconnect")
        self.equal_offsets(before, offsets(TOPIC))
        return "real HTTP, capacity override=1, slow body held slot; second request HTTP 503 not_enqueued; offsets unchanged"

    def scan_timeout(self, before, after, fixture):
        matched = []
        scanned = 0
        with test_consumer(self.settings, f"soc-int03d-{self.run_id}-fault") as consumer:
            for partition in PARTITIONS:
                require(before[partition] <= after[partition], "Topic offsets went backwards during recovery")
                if before[partition] == after[partition]:
                    continue
                consumer.assign(TOPIC, partition, before[partition])
                deadline = monotonic() + RECEIVE_TIMEOUT
                for expected in range(before[partition], after[partition]):
                    remaining = deadline - monotonic()
                    require(remaining > 0, "Timeout observation scan exceeded deadline")
                    record = wait_until(lambda: consumer.poll(0.2), remaining, "Timed-out record scan incomplete")
                    require((record.partition, record.offset) == (partition, expected) and record.value is not None,
                            "Unexpected offset in post-recovery scan")
                    envelope = deserialize_envelope(record.value)
                    scanned += 1
                    if envelope.message_id == fixture["message_id"]:
                        raw = base64.b64decode(fixture["payload"])
                        require(envelope.validated_payload.raw == raw
                                and envelope.payload_sha256 == hashlib.sha256(raw).hexdigest(),
                                "Timed-out request was observed with different raw bytes")
                        matched.append(f"{partition}:{expected}")
        return (f"message_id={fixture['message_id']} matched={matched} scanned={scanned} "
                f"before={before} after={after}")

    def fault(self, raw_before):
        with test_server(self.workspace, "fault", caller_timeout=2.5) as (http, pid, _):
            try:
                self.readiness(http)
                identity = broker_identity()
                before = offsets(TOPIC)
                expect_idle_broker(identity, pid)
            except (OSError, subprocess.SubprocessError, VerificationError, KafkaException, httpx.HTTPError) as exc:
                detail = str(exc) if isinstance(exc, VerificationError) else type(exc).__name__
                for case in FAULT_CASES:
                    self.record(case, "BLOCKED", f"Outage preflight: {detail}")
                return
            fixture = self.fixture("outage", b"synthetic timed out request")
            started = None
            try:
                docker(*COMPOSE[1:], "stop", "-t", "10", "kafka", timeout=25)
                unavailable = http.get(HEALTH)
                require(unavailable.status_code == 503 and unavailable.json() == {"status": "not_ready"},
                        "Acquisition readiness did not observe the stopped broker")
                started = monotonic()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pending = pool.submit(self.send, http, fixture)

                    def live_during_wait():
                        # A separate loopback client also keeps its observation independent of connection reuse.
                        with httpx.Client(base_url=str(http.base_url), timeout=1, trust_env=False) as probe:
                            sleep(0.25)
                            t0 = monotonic()
                            live = probe.get(LIVE)
                            elapsed = monotonic() - t0
                        require(live.status_code == 200 and live.json() == {"status": "alive"} and not pending.done(),
                                "Foundation liveness did not complete while ingestion was pending")
                        return f"Foundation live HTTP 200 in {elapsed:.3f}s while POST pending"

                    self.check(24, live_during_wait)
                    response, _, _ = pending.result(timeout=18)
                elapsed = monotonic() - started
                self.check(20, lambda: self.outage_rejection(response, fixture, elapsed))
                self.check(21, lambda: self.unknown_timeout(response, fixture, elapsed))
            finally:
                docker(*COMPOSE[1:], "up", "-d", "--no-deps", "--no-recreate", "--wait", "--wait-timeout",
                       "55", "kafka", timeout=65)
                require(broker_identity() == identity, "Kafka or Neo4j identity did not match the pre-outage state")
                require(offsets(RAW_TOPIC) == raw_before, "Raw topic changed across the outage")
                emit("RECOVERY Kafka container, Cluster ID, volume and Neo4j state verified")

            if started is not None:
                sleep(max(0, started + 12 - monotonic()))
                after = offsets(TOPIC)
                self.check(22, lambda: self.scan_timeout(before, after, fixture))

            def recovered():
                require(wait_until(lambda: http.get(HEALTH).status_code == 200, 15, "Acquisition did not recover"),
                        "Acquisition did not recover")
                fresh = self.fixture("recovered", b"synthetic request after recovery")
                with test_consumer(self.settings, f"soc-int03d-{self.run_id}-recovered") as consumer:
                    return "readiness HTTP 200; POST HTTP 202 receipt=" + self.confirmed(
                        consumer, fresh, self.send(http, fresh),
                    )

            self.check(23, recovered)

    def outage_rejection(self, response, fixture, elapsed):
        self.safe_response(response, fixture["payload"])
        require(response.status_code in (503, 504), f"Expected unavailable response; observed {response.status_code}")
        outcome = response.json()["error"]["delivery_outcome"]
        require(outcome in ("unknown", "not_enqueued"), "Outage did not report a valid delivery outcome")
        return f"readiness=503 POST={response.status_code} elapsed={elapsed:.3f}s delivery_outcome={outcome}"

    def unknown_timeout(self, response, fixture, elapsed):
        self.rejected(response, 504, "caller_timeout_outcome_unknown", "unknown", fixture["payload"])
        require(2 <= elapsed < 8, "Caller timeout did not occur near the short test deadline")
        return f"HTTP 504 unknown elapsed={elapsed:.3f}s with 2.5s caller and 10s native timeout"


def docker(*args, timeout=12):
    return subprocess.run(("docker", *args), cwd=PROJECT_ROOT, capture_output=True, text=True, check=True,
                          timeout=timeout).stdout.strip()


def compose_id(service):
    ids = docker(*COMPOSE[1:], "ps", "-q", service).splitlines()
    require(len(ids) == 1, "Expected one running container for each Compose service")
    return ids[0]


def broker_identity():
    broker = compose_id("kafka")
    neo4j = compose_id("neo4j")
    format_state = "{{.State.Status}}|{{.State.Health.Status}}|{{.State.StartedAt}}"
    neo4j_state = docker("inspect", "--format", format_state, neo4j)
    broker_state = docker("inspect", "--format", "{{.State.Status}}|{{.State.Health.Status}}", broker)
    mount_format = '{{range .Mounts}}{{if eq .Destination "/var/lib/kafka/data"}}{{.Type}}:{{.Name}}{{end}}{{end}}'
    volume = docker("inspect", "--format", mount_format, broker)
    cluster = KafkaAdmin(Settings(_env_file=None, kafka_bootstrap_servers=BROKER,
                                  kafka_metadata_timeout_s=3)).broker_metadata().cluster_id
    require(broker_state == "running|healthy" and neo4j_state.startswith("running|healthy|")
            and volume == "volume:soc-graphrag-dev_kafka-data" and bool(cluster), "Unexpected broker/Neo4j identity")
    return broker, cluster, volume, neo4j, neo4j_state


def expect_idle_broker(identity, server_pid):
    broker, cluster, volume, neo4j, neo4j_state = identity
    require(sys.platform == "win32", "Outage workload inspection is implemented for the Windows workspace")
    require(not os.environ.get("DOCKER_HOST"), "Docker endpoint override present")
    endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    require(endpoint.startswith("npipe:////./pipe/"), "Active Docker context is not local")
    published = docker("port", broker, "9092/tcp")
    require(published == BROKER, "Kafka is not published only at the expected loopback endpoint")
    networks = json.loads(docker("inspect", "--format", "{{json .NetworkSettings.Networks}}", broker))
    require(bool(networks), "No Kafka Compose network could be inspected")
    for name in networks:
        peers = json.loads(docker("network", "inspect", "--format", "{{json .Containers}}", name))
        require(set(peers) <= {broker, neo4j}, "Another container is attached to the Kafka network")
    admin = native_admin()
    admin.list_topics(timeout=5)
    listings = admin.list_consumer_groups(request_timeout=8).result(10)
    states = [getattr(group.state, "name", "UNVERIFIED") for group in listings.valid]
    errors = [error.name() for error in listings.errors]
    require(not errors, f"Kafka consumer group lookup errors: {errors}")
    require(all(state in ("EMPTY", "DEAD") for state in states),
            f"Kafka consumer group states are active or unverified: {sorted(set(states))}")
    del admin
    connections = subprocess.run(("netstat.exe", "-ano", "-p", "TCP"), capture_output=True, text=True,
                                 timeout=8, check=True).stdout
    broker_clients = []
    for line in connections.splitlines():
        columns = line.split()
        if len(columns) == 5 and columns[2] == BROKER and columns[3].upper() == "ESTABLISHED":
            broker_clients.append(int(columns[4]))
    require(set(broker_clients) <= {os.getpid(), server_pid}, "Another Windows process has a Kafka connection")
    emit(f"OUTAGE PREFLIGHT broker={broker[:12]} cluster={cluster} {volume} "
         f"neo4j={neo4j[:12]} neo4j_state={neo4j_state} "
         f"groups_checked={len(states)} active_groups=0 other_kafka_connections=0 "
         f"harness_connections={len(broker_clients)}")


def main(interrupt):
    run_id = uuid4().hex
    emit(f"run={run_id} broker={BROKER} interrupt={interrupt}")
    verification = None
    failed = False
    raw_before = None
    try:
        require(Settings().kafka_bootstrap_servers == BROKER and Settings().kafka_raw_topic == RAW_TOPIC,
                "Configured SOC broker/raw topic differs from verification target")
        raw_before = offsets(RAW_TOPIC)
        emit(f"RAW before={raw_before}")
        cache = PROJECT_ROOT / "backend/.pytest_cache"
        cache.mkdir(exist_ok=True)
        with TemporaryDirectory(prefix=f"int03d-{run_id}-", dir=cache) as workspace:
            verification = Verification(Path(workspace).resolve(), run_id)
            ensure_topic(native_admin())
            verification.normal()
            if interrupt:
                verification.fault(raw_before)
            require(verification.snapshot() == verification.dump, "Temporary registry data changed during acquisition")
            emit("SQLITE temporary registry snapshot unchanged after provisioning and credential issuance")
        emit("CLEANUP temporary database and run directory removed")
    except (KeyboardInterrupt, Exception) as exc:  # noqa: BLE001 - Emit only a safe error before the final audit.
        detail = str(exc) if isinstance(exc, VerificationError) else type(exc).__name__
        emit(f"HARNESS {'BLOCKED' if verification is None else 'FAIL'} {detail}")
        failed = verification is not None
    finally:
        if raw_before is not None:
            try:
                raw_after = offsets(RAW_TOPIC)
                emit(f"RAW after={raw_after}")
                require(raw_before == raw_after, "Raw topic offsets changed during verification")
            except Exception as exc:  # noqa: BLE001 - Preserve the final per-case summary on audit failure.
                emit(f"RAW FAIL {type(exc).__name__}")
                failed = True

    results = verification.results if verification is not None else {}
    for case in range(1, 27):
        if case not in results:
            omitted = case in FAULT_CASES and not interrupt
            results[case] = "NOT TESTED" if omitted else "BLOCKED"
            emit(f"AV-{case:02} {results[case]} {'run with --interrupt when authorized' if omitted else 'prerequisite failed'}")

    totals = {state: list(results.values()).count(state) for state in ("PASS", "FAIL", "BLOCKED", "NOT TESTED")}
    emit(f"SUMMARY {totals}")
    if failed or totals["FAIL"]:
        return 1
    return 0 if totals["PASS"] == 26 else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interrupt", action="store_true", help="Run the authorized local broker interruption cases")
    parser.add_argument("--serve", nargs=3, metavar=("WORKSPACE", "CAPACITY", "CALLER_TIMEOUT"), help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    if arguments.serve:
        directory, limit, wait = arguments.serve
        path = Path(directory).resolve()
        if not path.is_relative_to((PROJECT_ROOT / "backend/.pytest_cache").resolve()) or not path.name.startswith("int03d-"):
            raise SystemExit("Test server requires a dedicated verification directory")
        asyncio.run(serve(path, int(limit), float(wait)))
    else:
        raise SystemExit(main(arguments.interrupt))
