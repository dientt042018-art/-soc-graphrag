import base64
import hashlib
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka.coordinator import (
    ProducerCoordinator,
    Submission,
)
from soc_graphrag.infrastructure.kafka.producer import DeliveryMetadata
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import (
    IngestionError,
    deserialize_envelope,
    validate_external_message,
)
from soc_graphrag.modules.acquisition.service import AcquisitionService
from soc_graphrag.modules.source_registry.credentials import parse_api_key
from soc_graphrag.modules.source_registry.errors import (
    AuthenticationRejected,
    AuthorizationRejected,
)
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService

TOPIC = "configured.synthetic"
RAW = b"synthetic bytes\x00\xff\r\n"
RECEIVED_AT = datetime(2026, 12, 5, 2, 3, 4, 567890, UTC)


class TrackedDatabase(SQLiteDatabase):
    connections = 0

    @contextmanager
    def connect(self, *, immediate=False):
        self.connections += 1
        try:
            with super().connect(immediate=immediate) as connection:
                yield connection
        finally:
            self.connections -= 1


@pytest.fixture
def service(tmp_path):
    database = TrackedDatabase(tmp_path / "registry.sqlite3")
    with database.connect(immediate=True) as connection:
        apply_migrations(connection)
    with SourceRepository.transaction(database, write=True) as repo:
        environment = repo.create_environment(name="Test environment")
        client = repo.create_client(environment_id=environment.environment_id, name="Test client", client_type="relay")
        source = repo.create_source(
            environment_id=environment.environment_id,
            metadata=SourceMetadata(name="Test source", producer_hint="relay", source_type_hint="logs",
                                    source_config={"nested": ["synthetic"]}),
        )
        binding = repo.create_binding(environment_id=environment.environment_id, client_id=client.client_id,
                                      source_id=source.source_id, external_source_id="source-one")
    registry = SourceRegistryService(database)
    issued = registry.issue_credential(client.client_id)
    transport = Mock(spec=ProducerCoordinator)
    application = AcquisitionService(Settings(_env_file=None, kafka_raw_topic=TOPIC), registry, transport)
    return application, issued, transport, binding, database


def _message(external_source_id="source-one"):
    return validate_external_message({
        "contract_version": "1.0", "message_id": "synthetic-message", "external_source_id": external_source_id,
        "content_type": "application/octet-stream", "payload_encoding": "base64",
        "payload": base64.b64encode(RAW).decode("ascii"),
    })


@pytest.mark.parametrize(("credential_valid", "external_id", "error"), [
    (False, "source-one", AuthenticationRejected),
    (True, "unbound", AuthorizationRejected),
])
def test_pc18_auth_rejections_never_submit(service, credential_valid, external_id, error):
    application, issued, transport, _, database = service
    credential = issued.api_key if credential_valid else "synthetic-invalid-credential"
    with pytest.raises(error) as caught:
        application.ingest(_message(external_id), credential, received_at=RECEIVED_AT)
    assert "synthetic-invalid-credential" not in str(caught.value)
    assert issued.api_key.get_secret_value() not in str(caught.value)
    assert database.connections == 0
    transport.submit.assert_not_called()


def test_pc19_pc21_sends_only_validated_envelope_after_transaction(service, caplog):
    application, issued, transport, binding, database = service
    expected = DeliveryMetadata(TOPIC, 1, 9)
    submission = Mock(spec=Submission)

    def wait():
        assert database.connections == 0
        return expected

    def submit(topic, key, value):
        assert database.connections == 0
        assert topic == TOPIC
        assert key == f"{binding.environment_id}:{binding.source_id}".encode()
        envelope = deserialize_envelope(value)
        assert envelope.validated_payload.raw == RAW
        assert envelope.payload_sha256 == hashlib.sha256(RAW).hexdigest()
        assert (envelope.environment_id, envelope.client_id, envelope.source_id, envelope.binding_id) == (
            binding.environment_id, binding.client_id, binding.source_id, binding.binding_id,
        )
        assert envelope.source_config == {"nested": ["synthetic"]}
        assert envelope.producer_hint == "relay"
        assert envelope.source_type_hint == "logs"
        assert envelope.credential_id == issued.credential.credential_id
        assert envelope.received_at == RECEIVED_AT
        return submission

    submission.wait.side_effect = wait
    transport.submit.side_effect = submit
    assert application.ingest(_message(), issued.api_key, received_at=RECEIVED_AT) == expected
    submission.wait.assert_called_once_with()
    transport.submit.assert_called_once()
    key = issued.api_key.get_secret_value()
    secret = parse_api_key(key).secret.get_secret_value()
    digest = hashlib.sha256(secret.encode()).hexdigest()
    for value in (key, secret, digest, "authentication_proof", "secret_digest"):
        assert value not in repr(transport.submit.call_args)
        assert value not in caplog.text


def test_pc20_registry_trim_does_not_bypass_exact_context_match(service):
    application, issued, transport, _, database = service
    with pytest.raises(IngestionError, match="^source_context_mismatch$"):
        application.ingest(_message(" source-one "), issued.api_key, received_at=RECEIVED_AT)
    assert database.connections == 0
    transport.submit.assert_not_called()


def test_invalid_receipt_timestamp_never_submits(service):
    application, issued, transport, _, _ = service
    with pytest.raises(IngestionError, match="^invalid_contract$"):
        application.ingest(_message(), issued.api_key, received_at=RECEIVED_AT.replace(tzinfo=None))
    transport.submit.assert_not_called()


def test_serialization_failure_never_submits(service, monkeypatch):
    application, issued, transport, _, _ = service
    monkeypatch.setattr("soc_graphrag.modules.acquisition.limits.MAX_ENVELOPE_BYTES", 20)
    with pytest.raises(IngestionError, match="^envelope_too_large$"):
        application.ingest(_message(), issued.api_key, received_at=RECEIVED_AT)
    transport.submit.assert_not_called()
