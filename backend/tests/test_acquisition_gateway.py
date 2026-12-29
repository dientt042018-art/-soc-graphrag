import asyncio
import base64
import hashlib
import json
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import soc_graphrag.main as main
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka.coordinator import (
    CoordinatorHealth,
    CoordinatorState,
    ProducerError,
    ProducerErrorCode,
    ShutdownIncomplete,
)
from soc_graphrag.infrastructure.kafka.errors import BrokerUnavailable, TopicUnavailable
from soc_graphrag.infrastructure.kafka.producer import DeliveryMetadata
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import deserialize_envelope
from soc_graphrag.modules.acquisition.limits import (
    MAX_HTTP_BODY_BYTES,
    MAX_RAW_PAYLOAD_BYTES,
)
from soc_graphrag.modules.source_registry.credentials import parse_api_key
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService

PATH = "/api/v1/logs"
HEALTH = "/health/acquisition"
TOPIC = "soc.test.gateway.fake"
RAW = b"{opaque log contents\r\n\xff\x00"


class ControlledCoordinator:
    def __init__(self):
        self.state = CoordinatorState.NEW
        self.submissions = []
        self.operations = []
        self.error = None
        self.wait_error = None
        self.start_error = None
        self.incomplete = False
        self.lock = threading.Lock()
        self.confirm = threading.Event()
        self.confirm.set()

    def start(self):
        self.operations.append(("start", threading.get_ident()))
        if self.start_error is not None:
            raise self.start_error
        self.state = CoordinatorState.RUNNING

    def close(self):
        self.operations.append(("close", threading.get_ident()))
        if self.incomplete:
            raise ShutdownIncomplete(CoordinatorHealth(CoordinatorState.DRAINING, 1, 2, True))
        self.state = CoordinatorState.STOPPED

    def health(self):
        return CoordinatorHealth(self.state, 0, 0, self.state is CoordinatorState.RUNNING)

    def submit(self, topic, key, value):
        if self.error is not None:
            raise self.error
        with self.lock:
            offset = len(self.submissions)
            self.submissions.append((topic, key, value))
        submission = Mock()

        def confirm():
            if not self.confirm.wait(5):
                raise AssertionError("Fixture never released its confirmation gate")
            if self.wait_error is not None:
                raise self.wait_error
            return DeliveryMetadata(topic, offset % 3, offset)

        submission.wait.side_effect = confirm
        return submission


@dataclass
class Gateway:
    settings: Settings
    registry: SourceRegistryService
    database: SQLiteDatabase
    client_id: object
    key: str = field(repr=False)
    coordinator: ControlledCoordinator
    admin: Mock

    def create_app(self, **overrides):
        return main.create_app(
            self.settings.model_copy(update=overrides), coordinator_factory=lambda _: self.coordinator,
            kafka_admin_factory=lambda _: self.admin,
        )

    @asynccontextmanager
    async def async_client(self, *, peer="127.0.0.1", **overrides):
        app = self.create_app(**overrides)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app, client=(peer, 50000))
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                yield app, client


@pytest.fixture
def gateway(tmp_path):
    settings = Settings(_env_file=None, sqlite_path=tmp_path / "registry.sqlite3", kafka_raw_topic=TOPIC)
    database = SQLiteDatabase(settings.sqlite_database)
    with database.connect(immediate=True) as connection:
        apply_migrations(connection)
    with SourceRepository.transaction(database, write=True) as repo:
        environment = repo.create_environment(name="Fixture environment")
        client = repo.create_client(environment_id=environment.environment_id, name="Fixture client", client_type="relay")
        source = repo.create_source(environment_id=environment.environment_id, metadata=SourceMetadata(
            name="Fixture source", producer_hint="synthetic", source_type_hint="fixture", source_config={"fixture": True},
        ))
        repo.create_binding(environment_id=environment.environment_id, client_id=client.client_id,
                            source_id=source.source_id, external_source_id="Source-1")
    registry = SourceRegistryService(database)
    key = registry.issue_credential(client.client_id).api_key.get_secret_value()
    admin = Mock()
    admin.topic_partition_count.return_value = 3
    return Gateway(settings, registry, database, client.client_id, key, ControlledCoordinator(), admin)


@pytest.fixture
def client(gateway):
    with TestClient(gateway.create_app(), client=("127.0.0.1", 50000)) as http:
        yield http


def _message(raw=RAW, **overrides):
    return {"contract_version": "1.0", "message_id": "fixture-1", "external_source_id": "Source-1",
            "content_type": "application/json", "payload_encoding": "base64",
            "payload": base64.b64encode(raw).decode("ascii"), **overrides}


def _auth(gateway):
    return {"Authorization": f"Bearer {gateway.key}"}


def _assert_error(response, status, code, outcome="not_enqueued"):
    assert response.status_code == status
    body = response.json()
    assert body["status"] == ("unconfirmed" if outcome == "unknown" else "rejected")
    assert body["error"]["code"] == code
    assert body["error"]["delivery_outcome"] == outcome
    assert body["error"]["message"]


async def _wait_for_submissions(gateway, count):
    async with asyncio.timeout(2):
        while len(gateway.coordinator.submissions) < count:
            await asyncio.sleep(0.001)


def test_gw01_gw02_posts_valid_request_and_returns_confirmed_receipt(gateway, client):
    assert client.get(PATH).status_code == 403  # Browser data boundary guards the unsupported GET
    first = datetime.now(UTC)
    response = client.post(PATH, json=_message(), headers=_auth(gateway))
    assert response.status_code == 202
    assert response.json() == {"status": "accepted", "message_id": "fixture-1",
                               "delivery": {"topic": TOPIC, "partition": 0, "offset": 0}}
    topic, key, value = gateway.coordinator.submissions[0]
    envelope = deserialize_envelope(value)
    assert topic == TOPIC
    assert key == f"{envelope.environment_id}:{envelope.source_id}".encode()
    assert envelope.validated_payload.raw == RAW
    assert first <= envelope.received_at <= envelope.authorized_at <= datetime.now(UTC)


def test_gw03_gw22_waits_for_confirmation_without_blocking_foundation(gateway):
    async def scenario():
        async with gateway.async_client() as (_, http):
            gateway.coordinator.confirm.clear()
            pending = asyncio.create_task(http.post(PATH, json=_message(), headers=_auth(gateway)))
            try:
                await _wait_for_submissions(gateway, 1)
                assert not pending.done()
                live = await asyncio.wait_for(http.get("/api/v1/health/live"), 2)
                assert live.json() == {"status": "alive"}
                assert not pending.done()
            finally:
                gateway.coordinator.confirm.set()
                response = await pending
            assert response.status_code == 202
    asyncio.run(scenario())


@pytest.mark.parametrize("headers", [
    [], [("Authorization", "Basic synthetic")], [("Authorization", "Bearer synthetic-invalid")],
    [("Authorization", "Bearer one, Bearer two")],
    [("Authorization", "Bearer one"), ("Authorization", "Bearer two")],
])
def test_gw04_missing_invalid_or_ambiguous_bearer(gateway, client, headers):
    response = client.post(PATH, json=_message(), headers=headers)
    _assert_error(response, 401, "authentication_rejected")
    assert response.headers["WWW-Authenticate"] == 'Bearer realm="soc-graphrag"'
    assert gateway.coordinator.submissions == []


@pytest.mark.parametrize(("source", "code"), [
    ("Unbound", "authorization_rejected"), (" Source-1 ", "source_context_mismatch"),
])
def test_gw05_unbound_or_mismatched_source(gateway, client, source, code):
    _assert_error(client.post(PATH, json=_message(external_source_id=source), headers=_auth(gateway)), 403, code)
    assert gateway.coordinator.submissions == []


@pytest.mark.parametrize("reason", ["revoked", "expired"])
def test_gw06_revoked_and_expired_credentials(gateway, monkeypatch, reason):
    expiry = datetime.now(UTC) + timedelta(days=1)
    issued = gateway.registry.issue_credential(gateway.client_id, expires_at=expiry)
    if reason == "revoked":
        gateway.registry.revoke_credential(issued.credential.credential_id)
    else:
        monkeypatch.setattr(main, "SourceRegistryService", lambda db: SourceRegistryService(
            db, clock=lambda: expiry + timedelta(seconds=1),
        ))
    with TestClient(gateway.create_app(), client=("127.0.0.1", 50000)) as http:
        response = http.post(PATH, json=_message(), headers={"Authorization": f"Bearer {issued.api_key.get_secret_value()}"})
    _assert_error(response, 401, "authentication_rejected")
    assert gateway.coordinator.submissions == []


@pytest.mark.parametrize("body", [b"{", b"\xff", b'{"message_id":"one","message_id":"two"}', b'{"number":NaN}'])
def test_gw07_gw09_invalid_json_and_duplicate_keys(gateway, client, body):
    response = client.post(PATH, content=body, headers={**_auth(gateway), "Content-Type": "application/json"})
    _assert_error(response, 400, "invalid_json")
    assert gateway.coordinator.submissions == []


@pytest.mark.parametrize(("message", "code"), [
    ({"contract_version": "2.0"}, "unsupported_version"), ({"payload": "Zh=="}, "invalid_base64"),
    ({"payload": ""}, "empty_payload"), ({"message_id": 123}, "invalid_contract"),
    ({"client_id": "user-supplied"}, "invalid_contract"), ({"topic": "user-topic"}, "invalid_contract"),
])
def test_gw08_invalid_schema_version_or_payload(gateway, client, message, code):
    _assert_error(client.post(PATH, json=_message(**message), headers=_auth(gateway)), 422, code)
    assert gateway.coordinator.submissions == []


def test_batch_is_rejected(gateway, client):
    _assert_error(client.post(PATH, json=[_message()], headers=_auth(gateway)), 422, "invalid_contract")
    assert gateway.coordinator.submissions == []


@pytest.mark.parametrize(("media_type", "encoding", "code"), [
    ("text/plain", "identity", "unsupported_content_type"),
    ("multipart/form-data; boundary=fixture", "identity", "unsupported_content_type"),
    ("application/json; charset=latin-1", "identity", "unsupported_content_type"),
    ("application/json", "gzip", "unsupported_content_encoding"),
    ("application/json", "identity, gzip", "unsupported_content_encoding"),
])
def test_gw10_media_type_and_encoding_are_checked(gateway, client, media_type, encoding, code):
    response = client.post(PATH, content=b"{}", headers={
        **_auth(gateway), "Content-Type": media_type, "Content-Encoding": encoding,
    })
    _assert_error(response, 415, code)
    assert gateway.coordinator.submissions == []


async def _asgi_post(app, gateway, receive, **headers):
    sent = []

    async def send(message):
        sent.append(message)

    wire_headers = {"authorization": f"Bearer {gateway.key}", "content-type": "application/json", **headers}
    scope = {"type": "http", "http_version": "1.1", "asgi": {"version": "3.0"}, "method": "POST",
             "root_path": "", "path": PATH, "raw_path": PATH.encode(), "scheme": "http", "query_string": b"",
             "headers": [(name.encode(), value.encode()) for name, value in wire_headers.items()],
             "client": ("127.0.0.1", 50000), "server": ("testserver", 80)}
    await app(scope, receive, send)
    start, *parts = sent
    return httpx.Response(start["status"], content=b"".join(part["body"] for part in parts), headers=start["headers"])


async def _unexpected_read():
    pytest.fail("ASGI body was read after early rejection")


def test_gw11_declared_oversized_body_is_rejected_before_read(gateway):
    async def scenario():
        async with gateway.async_client() as (app, _):
            response = await _asgi_post(app, gateway, _unexpected_read, **{"content-length": "9" * 5000})
            _assert_error(response, 413, "body_too_large")
    asyncio.run(scenario())
    assert gateway.coordinator.submissions == []


@pytest.mark.parametrize("declared", [None, "10"], ids=["GW-12-no-content-length", "GW-13-underreported-length"])
def test_stream_cap_applies_at_asgi_boundary(gateway, declared):
    async def scenario():
        frames = iter([b" " * MAX_HTTP_BODY_BYTES, b"x"])

        async def receive():
            return {"type": "http.request", "body": next(frames), "more_body": True}

        headers = {} if declared is None else {"content-length": declared}
        async with gateway.async_client() as (app, _):
            response = await _asgi_post(app, gateway, receive, **headers)
            _assert_error(response, 413, "body_too_large")
    asyncio.run(scenario())
    assert gateway.coordinator.submissions == []


def test_mismatched_length_under_cap_does_not_submit(gateway):
    async def scenario():
        async def receive():
            return {"type": "http.request", "body": json.dumps(_message()).encode(), "more_body": False}

        async with gateway.async_client() as (app, _):
            response = await _asgi_post(app, gateway, receive, **{"content-length": "1"})
            _assert_error(response, 400, "invalid_content_length")
    asyncio.run(scenario())
    assert gateway.coordinator.submissions == []


def test_gw14_raw_payload_cap_and_received_at_before_body(gateway):
    async def scenario():
        read_at = None

        async def receive():
            nonlocal read_at
            read_at = datetime.now(UTC)
            return {"type": "http.request", "body": json.dumps(_message(b"x" * MAX_RAW_PAYLOAD_BYTES)).encode()}

        async with gateway.async_client() as (app, http):
            accepted = await _asgi_post(app, gateway, receive, **{
                "content-type": 'application/json; charset="UTF-8"', "content-encoding": "identity",
            })
            assert accepted.status_code == 202
            envelope = deserialize_envelope(gateway.coordinator.submissions[0][2])
            assert envelope.payload_size_bytes == MAX_RAW_PAYLOAD_BYTES
            assert envelope.received_at <= read_at
            too_large = await http.post(PATH, json=_message(b"x" * (MAX_RAW_PAYLOAD_BYTES + 1)), headers=_auth(gateway))
            _assert_error(too_large, 413, "payload_too_large")
    asyncio.run(scenario())
    assert len(gateway.coordinator.submissions) == 1


@pytest.mark.parametrize("disconnect", [False, True])
def test_gw15_body_deadline_and_disconnect_do_not_submit(gateway, disconnect):
    async def scenario():
        calls = 0

        async def receive():
            nonlocal calls
            calls += 1
            if calls == 1:
                return {"type": "http.request", "body": b"{", "more_body": True}
            if disconnect:
                return {"type": "http.disconnect"}
            await asyncio.Future()

        async with gateway.async_client(acquisition_body_timeout_s=0.02, acquisition_request_capacity=1) as (app, http):
            response = await _asgi_post(app, gateway, receive)
            _assert_error(response, 400 if disconnect else 408, "incomplete_body" if disconnect else "body_timeout")
            assert gateway.coordinator.submissions == []
            assert (await http.post(PATH, json=_message(), headers=_auth(gateway))).status_code == 202
    asyncio.run(scenario())


@pytest.mark.parametrize(("error", "on_submit", "status", "outcome"), [
    (ProducerErrorCode.CAPACITY, True, 503, "not_enqueued"),
    (ProducerErrorCode.UNAVAILABLE, True, 503, "not_enqueued"),
    (ProducerErrorCode.NATIVE_BUFFER_FULL, False, 503, "not_enqueued"),
    (ProducerErrorCode.NOT_ENQUEUED, False, 503, "not_enqueued"),
    (ProducerErrorCode.CALLER_TIMEOUT, False, 504, "unknown"),
    (ProducerErrorCode.DELIVERY_ERROR, False, 503, "unknown"),
    (ProducerErrorCode.ENQUEUE_UNKNOWN, False, 503, "unknown"),
    (ProducerErrorCode.WORKER_OUTCOME_UNKNOWN, False, 503, "unknown"),
    (ProducerErrorCode.SHUTDOWN_OUTCOME_UNKNOWN, False, 503, "unknown"),
])
def test_gw16_to_gw19_coordinator_errors(gateway, client, error, on_submit, status, outcome):
    if on_submit:
        gateway.coordinator.error = ProducerError(error)
    else:
        gateway.coordinator.wait_error = ProducerError(error)
    response = client.post(PATH, json=_message(), headers=_auth(gateway))
    _assert_error(response, status, error.value, outcome)
    assert len(gateway.coordinator.submissions) == (0 if on_submit else 1)
    assert "delivery" not in response.json()


def test_gw16_http_capacity_is_checked_before_reading_next_body(gateway):
    async def scenario():
        reading = asyncio.Event()
        release_body = asyncio.Event()

        async def receive():
            reading.set()
            await release_body.wait()
            return {"type": "http.request", "body": json.dumps(_message()).encode()}

        async with gateway.async_client(acquisition_request_capacity=1) as (app, _):
            admitted = asyncio.create_task(_asgi_post(app, gateway, receive))
            try:
                await asyncio.wait_for(reading.wait(), 2)
                response = await _asgi_post(app, gateway, _unexpected_read)
                _assert_error(response, 503, "admission_unavailable")
                assert gateway.coordinator.submissions == []
            finally:
                release_body.set()
                assert (await admitted).status_code == 202
    asyncio.run(scenario())


def test_gw20_real_sqlite_failure_maps_to_storage_unavailable(gateway, client):
    with gateway.database.connect(immediate=True) as connection:
        connection.execute("DROP TABLE client_credentials")
    _assert_error(client.post(PATH, json=_message(), headers=_auth(gateway)), 503, "storage_unavailable")
    assert gateway.coordinator.submissions == []


def test_internal_envelope_failure_does_not_blame_client(gateway, client, monkeypatch):
    monkeypatch.setattr("soc_graphrag.modules.acquisition.limits.MAX_ENVELOPE_BYTES", 10)
    _assert_error(client.post(PATH, json=_message(), headers=_auth(gateway)), 500, "envelope_preparation_failed")
    assert gateway.coordinator.submissions == []


def test_gw21_concurrent_requests_receive_their_own_receipts(gateway):
    async def scenario():
        async with gateway.async_client(acquisition_request_capacity=4) as (_, http):
            gateway.coordinator.confirm.clear()
            ids = [f"concurrent-{index}" for index in range(4)]
            pending = [asyncio.create_task(http.post(PATH, json=_message(message_id=mid), headers=_auth(gateway)))
                       for mid in ids]
            try:
                await _wait_for_submissions(gateway, len(pending))
                assert all(not task.done() for task in pending)
            finally:
                gateway.coordinator.confirm.set()
                responses = await asyncio.gather(*pending)
            receipts = set()
            for mid, response in zip(ids, responses, strict=True):
                assert response.status_code == 202
                body = response.json()
                assert body["message_id"] == mid
                receipt = body["delivery"]
                assert receipt["topic"] == TOPIC
                assert receipt["partition"] == receipt["offset"] % 3
                receipts.add(receipt["offset"])
                envelope = deserialize_envelope(gateway.coordinator.submissions[receipt["offset"]][2])
                assert envelope.message_id == mid
            assert len(receipts) == len(pending)
    asyncio.run(scenario())


def test_gw23_cancellation_keeps_slot_until_the_sync_call_finishes(gateway):
    async def scenario():
        async with gateway.async_client(acquisition_request_capacity=1) as (app, http):
            gateway.coordinator.confirm.clear()
            first = asyncio.create_task(http.post(PATH, json=_message(), headers=_auth(gateway)))
            try:
                await _wait_for_submissions(gateway, 1)
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
                response = await _asgi_post(app, gateway, _unexpected_read)
                _assert_error(response, 503, "admission_unavailable")
                assert len(gateway.coordinator.submissions) == 1
            finally:
                gateway.coordinator.confirm.set()
            async with asyncio.timeout(2):
                while True:
                    response = await http.post(PATH, json=_message(message_id="after-cancellation"), headers=_auth(gateway))
                    if response.status_code != 503:
                        break
                    await asyncio.sleep(0.001)
            assert response.status_code == 202
            assert len(gateway.coordinator.submissions) == 2
    asyncio.run(scenario())


def test_gw24_lifespan_owns_single_coordinator_and_closes_admission(gateway):
    async def scenario():
        loop_thread = threading.get_ident()
        app = gateway.create_app()
        assert gateway.coordinator.operations == []
        async with app.router.lifespan_context(app):
            assert gateway.coordinator.state == CoordinatorState.RUNNING
        response = await _asgi_post(app, gateway, _unexpected_read)
        _assert_error(response, 503, "admission_unavailable")
        assert [name for name, _ in gateway.coordinator.operations] == ["start", "close"]
        assert all(thread_id != loop_thread for _, thread_id in gateway.coordinator.operations)
    asyncio.run(scenario())


def test_gw25_incomplete_shutdown_has_safe_counts_and_is_not_success(gateway):
    gateway.coordinator.incomplete = True

    async def scenario():
        app = gateway.create_app()
        with pytest.raises(RuntimeError, match=r"Acquisition shutdown incomplete \(queued=1, pending=2, owner_alive=True\)"):
            async with app.router.lifespan_context(app):
                pass
        response = await _asgi_post(app, gateway, _unexpected_read)
        _assert_error(response, 503, "admission_unavailable")
    asyncio.run(scenario())


def test_startup_failure_is_sanitized_and_attempts_close(gateway):
    gateway.coordinator.start_error = RuntimeError(gateway.key)

    async def scenario():
        app = gateway.create_app()
        with pytest.raises(RuntimeError, match="^Acquisition startup failed$") as raised:
            async with app.router.lifespan_context(app):
                pytest.fail("Lifespan reported startup success")
        assert gateway.key not in str(raised.value)
        assert raised.value.__suppress_context__
        assert [name for name, _ in gateway.coordinator.operations] == ["start", "close"]
    asyncio.run(scenario())


def test_gw26_acquisition_health_checks_local_coordinator_and_topic(gateway, client):
    response = client.get(HEALTH)
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    gateway.admin.topic_partition_count.assert_called_once_with(TOPIC)
    for error in (BrokerUnavailable("native details"), TopicUnavailable("native details")):
        gateway.admin.topic_partition_count.side_effect = error
        response = client.get(HEALTH)
        assert response.status_code == 503
        assert response.json() == {"status": "not_ready"}
        assert "native details" not in response.text
    gateway.coordinator.state = CoordinatorState.FAILED
    gateway.admin.topic_partition_count.reset_mock()
    assert client.get(HEALTH).status_code == 503
    gateway.admin.topic_partition_count.assert_not_called()


def test_acquisition_health_probe_runs_off_loop_and_coalesces(gateway):
    async def scenario():
        loop_thread = threading.get_ident()
        started = asyncio.Event()
        loop = asyncio.get_running_loop()
        release = threading.Event()

        def probe(topic):
            assert threading.get_ident() != loop_thread
            assert topic == TOPIC
            loop.call_soon_threadsafe(started.set)
            assert release.wait(3)
            return 3

        gateway.admin.topic_partition_count.side_effect = probe
        async with gateway.async_client() as (_, http):
            requests = [asyncio.create_task(http.get(HEALTH)) for _ in range(3)]
            try:
                await asyncio.wait_for(started.wait(), 2)
                assert (await asyncio.wait_for(http.get("/api/v1/health/live"), 2)).status_code == 200
            finally:
                release.set()
                results = await asyncio.gather(*requests)
            assert all(response.status_code == 200 for response in results)
            gateway.admin.topic_partition_count.assert_called_once_with(TOPIC)
    asyncio.run(scenario())


def test_non_loopback_cannot_use_acquisition_or_its_health(gateway):
    async def scenario():
        async with gateway.async_client(peer="192.0.2.1") as (_, http):
            _assert_error(await http.get(HEALTH), 403, "local_access_required")
            rejected = await http.post(PATH, json=_message(), headers={**_auth(gateway), "X-Forwarded-For": "127.0.0.1"})
            _assert_error(rejected, 403, "local_access_required")
    asyncio.run(scenario())
    assert gateway.coordinator.submissions == []
    gateway.admin.topic_partition_count.assert_not_called()


def test_gw27_response_and_logs_hide_credential_and_payload(gateway, client, caplog):
    secret = parse_api_key(gateway.key).secret.get_secret_value()
    digest = hashlib.sha256(secret.encode()).hexdigest()
    raw = b"sensitive synthetic payload marker"
    body = _message(raw=raw)
    sensitive = (gateway.key, secret, digest, raw.decode(), body["payload"])
    accepted = client.post(PATH, json=body, headers=_auth(gateway))
    gateway.coordinator.wait_error = RuntimeError(" ".join(sensitive))
    unknown = client.post(PATH, json=body, headers=_auth(gateway))
    _assert_error(unknown, 500, "internal_error", "unknown")
    invalid = client.post(PATH, json={**body, gateway.key: digest}, headers=_auth(gateway))
    _assert_error(invalid, 422, "invalid_contract")
    assert all(value not in caplog.text for value in sensitive)
    assert all(value not in response.text for response in (accepted, unknown, invalid) for value in sensitive)


def test_gw28_swagger_documents_bearer_body_and_responses(client):
    assert client.get("/docs").status_code == 200
    schema = client.get("/openapi.json").json()
    operation = schema["paths"][PATH]["post"]
    request = operation["requestBody"]
    assert request["required"] is True
    body = request["content"]["application/json"]["schema"]
    assert body["additionalProperties"] is False
    assert body["properties"]["contract_version"]["const"] == "1.0"
    assert body["properties"]["payload_encoding"]["const"] == "base64"
    assert operation["security"] == [{"IngestionBearer": []}]
    assert schema["components"]["securitySchemes"]["IngestionBearer"] == {"type": "http", "scheme": "bearer"}
    responses = operation["responses"]
    assert set(responses) == {"202", "400", "401", "403", "408", "413", "415", "422", "500", "503", "504"}
    assert "WWW-Authenticate" in responses["401"]["headers"]
    definitions = schema["components"]["schemas"]
    assert set(definitions["Accepted"]["properties"]) == {"status", "message_id", "delivery"}
    assert set(definitions["ErrorDetail"]["properties"]) == {"code", "message", "delivery_outcome"}


def test_gw29_gw30_no_persistence_and_foundation_regression(gateway, client):
    def dump():
        with gateway.database.read_only() as connection:
            return tuple(connection.iterdump())

    before = dump()
    assert client.post(PATH, json=_message(), headers=_auth(gateway)).status_code == 202
    assert dump() == before
    assert client.get("/api/v1/health/live").json() == {"status": "alive"}
    readiness = client.get("/api/v1/health/ready")
    assert readiness.status_code == 503
    assert readiness.json() == {"status": "not_ready", "dependencies": {"sqlite": "available", "neo4j": "unavailable"}}
    from auth_test_support import prepare, with_session
    signed = TestClient(client.app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    with_session(signed, prepare(gateway.database))
    environments = signed.get("/api/v1/environments")
    assert environments.status_code == 200
    assert len(environments.json()) == 1
    environment_id = environments.json()[0]["environment_id"]
    assert len(signed.get(f"/api/v1/environments/{environment_id}/sources").json()) == 1
    assert len(signed.get(f"/api/v1/environments/{environment_id}/clients").json()) == 1


@pytest.mark.parametrize("overrides", [{"acquisition_request_capacity": 0}, {"acquisition_body_timeout_s": float("inf")}])
def test_invalid_gateway_settings_rejected(overrides):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **overrides)
