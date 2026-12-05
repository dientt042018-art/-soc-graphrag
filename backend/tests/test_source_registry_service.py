import hashlib
from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import SecretStr

from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.source_registry.credentials import (
    generate_credential,
    parse_api_key,
    verify_digest,
)
from soc_graphrag.modules.source_registry.errors import (
    AuthenticationRejected,
    AuthorizationRejected,
    InvalidServiceInput,
    StorageUnavailable,
)
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService
from soc_graphrag.modules.source_registry.service_models import AuthenticatedClient


@pytest.fixture
def database(tmp_path):
    database = SQLiteDatabase(tmp_path / "registry.sqlite3")
    with database.connect(immediate=True) as connection:
        apply_migrations(connection)
    return database


@pytest.fixture
def registry(database):
    with SourceRepository.transaction(database, write=True) as repo:
        env = repo.create_environment(name="Environment")
        client = repo.create_client(environment_id=env.environment_id, name="Client", client_type="relay")
        source = repo.create_source(
            environment_id=env.environment_id,
            metadata=SourceMetadata(name="Source", producer_hint="hint", source_type_hint="input",
                                    source_config={"nested": [{"value": "initial"}]}),
        )
        binding = repo.create_binding(environment_id=env.environment_id, client_id=client.client_id,
                                      source_id=source.source_id, external_source_id="source-one")
    return env, client, source, binding


@pytest.fixture
def service(database):
    return SourceRegistryService(database)


def _credential_count(database):
    with database.connect() as connection:
        return connection.execute("SELECT count(*) FROM client_credentials").fetchone()[0]


def test_srv01_issued_key_and_sqlite_digest(service, database, registry):
    _, client, _, _ = registry
    issued = service.issue_credential(client.client_id)
    rendered = issued.api_key.get_secret_value()
    prefix, key_id, secret = rendered.split(".")
    assert prefix == "soc_v1" and len(secret) == 43 and len(rendered) == 87
    assert key_id == str(issued.credential.credential_id) and issued.credential.credential_id.version == 4
    assert issued.credential.status == "ACTIVE"
    assert issued.credential.expires_at is None
    assert issued.credential.created_at.tzinfo == UTC
    with database.connect() as connection:
        row = connection.execute("SELECT credential_id, secret_digest FROM client_credentials").fetchone()
        dump = "\n".join(connection.iterdump())
    assert row == (key_id, hashlib.sha256(secret.encode("ascii")).hexdigest())
    assert rendered not in dump and secret not in dump


def test_srv02_issued_credentials_are_independent(service, registry):
    _, client, _, _ = registry
    one = service.issue_credential(client.client_id)
    two = service.issue_credential(client.client_id)
    assert one.credential.credential_id != two.credential.credential_id
    one_secret = parse_api_key(one.api_key).secret.get_secret_value()
    two_secret = parse_api_key(two.api_key).secret.get_secret_value()
    assert one_secret != two_secret


def test_srv03_authenticate_returns_correct_identity(service, registry):
    env, client, _, _ = registry
    issued = service.issue_credential(str(client.client_id))
    result = service.authenticate_client(issued.api_key.get_secret_value())
    assert (result.environment_id, result.client_id, result.credential_id) == (
        env.environment_id, client.client_id, issued.credential.credential_id
    )


@pytest.mark.parametrize("invalid", [
    lambda key: key.replace("soc_v1.", "soc_v2.", 1),
    lambda key: key.replace(key[7:43], "00000000-0000-1000-8000-000000000000"),
    lambda key: key.replace(key[7:43], "00000000-0000-4000-0000-000000000000"),
    lambda key: key.replace(key[7:43], "x" * 36),
    lambda key: key[:-1],
    lambda key: key[:-1] + "+",
    lambda key: key + "\n",
    lambda key: key * 100,
    lambda _: b"not a string",
])
def test_srv04_rejects_malformed_key(service, registry, invalid):
    _, client, _, _ = registry
    issued = service.issue_credential(client.client_id)
    with pytest.raises(AuthenticationRejected, match="^Ingestion client authentication rejected$"):
        service.authenticate_client(invalid(issued.api_key.get_secret_value()))


def test_srv05_rejects_wrong_secret(service, registry):
    _, client, _, _ = registry
    issued = service.issue_credential(client.client_id)
    raw = issued.api_key.get_secret_value()
    with pytest.raises(AuthenticationRejected):
        service.authenticate_client(raw[:44] + ("A" if raw[44] != "A" else "B") + raw[45:])


def test_srv06_rejects_unknown_credential_id(service):
    with pytest.raises(AuthenticationRejected):
        service.authenticate_client(generate_credential().api_key)


def test_srv07_rejects_revoked_credential(service, registry):
    _, client, _, _ = registry
    issued = service.issue_credential(client.client_id)
    revoked = service.revoke_credential(str(issued.credential.credential_id))
    assert revoked.status == "REVOKED" and revoked.revoked_at is not None
    with pytest.raises(AuthenticationRejected):
        service.authenticate_client(issued.api_key)


def test_srv08_exact_expiration_boundary(database, registry):
    _, client, _, _ = registry
    now = datetime.now(UTC)
    expiry = (now + timedelta(hours=1)).replace(microsecond=0)
    service = SourceRegistryService(database, clock=lambda: now)
    issued = service.issue_credential(client.client_id, expiry)
    assert issued.credential.expires_at == expiry
    now = expiry - timedelta(microseconds=1)
    authenticated = service.authenticate_client(issued.api_key)
    now = expiry
    with pytest.raises(AuthenticationRejected):
        service.authenticate_client(issued.api_key)
    with pytest.raises(AuthenticationRejected):
        service.authorize_source(authenticated, "source-one")
    now += timedelta(seconds=1)
    with pytest.raises(AuthenticationRejected):
        service.authorize_ingestion(issued.api_key, "source-one")


def test_srv09_disabled_client_cannot_authenticate_or_receive_credentials(database, service, registry):
    _, client, _, _ = registry
    issued = service.issue_credential(client.client_id)
    previous = service.authenticate_client(issued.api_key)
    with SourceRepository.transaction(database, write=True) as repo:
        repo.disable_client(client.client_id)
    with pytest.raises(AuthenticationRejected):
        service.authenticate_client(issued.api_key)
    with pytest.raises(AuthenticationRejected):
        service.authorize_source(previous, "source-one")
    with pytest.raises(AuthorizationRejected):
        service.issue_credential(client.client_id)
    assert _credential_count(database) == 1


def test_srv10_disabled_environment_cannot_authenticate_or_receive_credentials(database, service, registry):
    env, client, _, _ = registry
    issued = service.issue_credential(client.client_id)
    with SourceRepository.transaction(database, write=True) as repo:
        repo.disable_environment(env.environment_id)
    with pytest.raises(AuthenticationRejected):
        service.authorize_ingestion(issued.api_key, "source-one")
    with pytest.raises(AuthorizationRejected):
        service.issue_credential(client.client_id)
    assert _credential_count(database) == 1


def test_srv11_context_includes_scope_hints_and_config(service, registry):
    env, client, source, binding = registry
    issued = service.issue_credential(client.client_id)
    context = service.authorize_ingestion(issued.api_key, "source-one")
    assert (context.environment_id, context.client_id, context.source_id, context.binding_id, context.credential_id) == (
        env.environment_id, client.client_id, source.source_id, binding.binding_id, issued.credential.credential_id
    )
    assert context.external_source_id == "source-one"
    assert context.producer_hint == "hint" and context.source_type_hint == "input"
    assert context.source_config == source.source_config
    assert context.authorized_at.tzinfo == UTC
    assert service.authorize_source(service.authenticate_client(issued.api_key), "source-one").source_id == source.source_id


def test_srv12_same_client_can_authorize_multiple_sources(database, service, registry):
    env, client, source, _ = registry
    with SourceRepository.transaction(database, write=True) as repo:
        second = repo.create_source(environment_id=env.environment_id, metadata=SourceMetadata(name="Second"))
        repo.create_binding(environment_id=env.environment_id, client_id=client.client_id,
                            source_id=second.source_id, external_source_id="source-two")
    key = service.issue_credential(client.client_id).api_key
    assert service.authorize_ingestion(key, "source-one").source_id == source.source_id
    assert service.authorize_ingestion(key, "source-two").source_id == second.source_id


def test_srv13_unbound_source_is_rejected(database, service, registry):
    env, client, _, _ = registry
    with SourceRepository.transaction(database, write=True) as repo:
        source = repo.create_source(environment_id=env.environment_id, metadata=SourceMetadata(name="Unbound"))
    with pytest.raises(AuthorizationRejected):
        service.authorize_ingestion(service.issue_credential(client.client_id).api_key, str(source.source_id))


def test_srv14_client_cannot_access_another_clients_binding(database, service, registry):
    env, _, _, _ = registry
    with SourceRepository.transaction(database, write=True) as repo:
        other = repo.create_client(environment_id=env.environment_id, name="Other", client_type="relay")
    with pytest.raises(AuthorizationRejected):
        service.authorize_ingestion(service.issue_credential(other.client_id).api_key, "source-one")


def test_srv15_disabled_source_is_rejected(database, service, registry):
    _, client, source, _ = registry
    issued = service.issue_credential(client.client_id)
    with SourceRepository.transaction(database, write=True) as repo:
        repo.disable_source(source.source_id)
    with pytest.raises(AuthorizationRejected):
        service.authorize_ingestion(issued.api_key, "source-one")


def test_srv16_disabled_binding_is_rejected(database, service, registry):
    _, client, _, binding = registry
    issued = service.issue_credential(client.client_id)
    authenticated = service.authenticate_client(issued.api_key)
    with SourceRepository.transaction(database, write=True) as repo:
        repo.disable_binding(binding.binding_id)
    with pytest.raises(AuthorizationRejected):
        service.authorize_source(authenticated, "source-one")


def test_srv17_rejection_does_not_provision_source_or_binding(database, service, registry):
    _, client, _, _ = registry
    key = service.issue_credential(client.client_id).api_key
    with pytest.raises(AuthorizationRejected):
        service.authorize_ingestion(key, "unknown")
    with database.connect() as connection:
        assert connection.execute("SELECT count(*) FROM data_sources").fetchone() == (1,)
        assert connection.execute("SELECT count(*) FROM source_bindings").fetchone() == (1,)


def test_srv18_outputs_and_exceptions_hide_credentials(database, service, registry, capsys, caplog):
    _, client, _, _ = registry
    issued = service.issue_credential(client.client_id)
    api_key = issued.api_key.get_secret_value()
    parsed = parse_api_key(issued.api_key)
    secret = parsed.secret.get_secret_value()
    with SourceRepository.transaction(database) as repo:
        digest = repo.get_credential_digest(issued.credential.credential_id).get_secret_value()
    auth = service.authenticate_client(issued.api_key)
    context = service.authorize_ingestion(issued.api_key, "source-one")
    with pytest.raises(AuthenticationRejected) as caught:
        service.authenticate_client(api_key + "\n")
    captured = capsys.readouterr()
    output = (repr(issued), issued.model_dump_json(), repr(auth), auth.model_dump_json(), repr(parsed),
              repr(context), context.model_dump_json(), str(caught.value), repr(caught.value),
              captured.out, captured.err, caplog.text)
    assert all(value not in item for value in (api_key, secret, digest) for item in output)
    assert {"api_key", "secret", "secret_digest", "_proof"}.isdisjoint(context.model_dump())
    assert "_proof" not in auth.model_dump()


def test_srv19_issuance_commit_failure_rolls_back_without_return(database, registry, service):
    _, client, _, _ = registry
    # A real deferred FK violation is raised at COMMIT after repository insert has succeeded.
    with database.connect(immediate=True) as connection:
        connection.execute("CREATE TABLE test_guard (id INTEGER PRIMARY KEY)")
        connection.execute("""CREATE TABLE test_deferred (
            id INTEGER REFERENCES test_guard(id) DEFERRABLE INITIALLY DEFERRED
        )""")
        connection.execute("""CREATE TRIGGER test_credential_commit_failure AFTER INSERT ON client_credentials
            BEGIN INSERT INTO test_deferred VALUES (1); END
        """)
    with pytest.raises(StorageUnavailable, match="^Source Registry persistence is unavailable$"):
        service.issue_credential(client.client_id)
    assert _credential_count(database) == 0
    with database.connect() as connection:
        assert connection.execute("SELECT count(*) FROM test_deferred").fetchone() == (0,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_srv20_snapshot_survives_source_update_and_caller_mutation(database, service, registry):
    _, client, source, _ = registry
    issued = service.issue_credential(client.client_id)
    old = service.authorize_ingestion(issued.api_key, "source-one")
    copied = old.source_config
    copied["nested"][0]["value"] = "local mutation"
    with SourceRepository.transaction(database, write=True) as repo:
        repo.update_source_metadata(
            source.source_id, SourceMetadata(name="Updated", producer_hint="new", source_config={"nested": []})
        )
    new = service.authorize_ingestion(issued.api_key, "source-one")
    assert old.source_config == {"nested": [{"value": "initial"}]} and old.producer_hint == "hint"
    assert new.source_config == {"nested": []} and new.producer_hint == "new"
    assert old.model_dump()["source_config"] == old.source_config


def test_srv21_revocation_invalidates_split_and_direct_authorization(service, registry):
    _, client, _, _ = registry
    issued = service.issue_credential(client.client_id)
    authenticated = service.authenticate_client(issued.api_key)
    assert service.authorize_source(authenticated, "source-one").external_source_id == "source-one"
    service.revoke_credential(issued.credential.credential_id)
    with pytest.raises(AuthenticationRejected):
        service.authorize_ingestion(issued.api_key, "source-one")
    with pytest.raises(AuthenticationRejected):
        service.authorize_source(authenticated, "source-one")


def test_srv22_real_sqlite_error_is_not_a_credential_rejection(tmp_path):
    path = tmp_path / "invalid.sqlite3"
    path.write_bytes(b"not a SQLite database\0" * 100)
    service = SourceRegistryService(SQLiteDatabase(path))
    with pytest.raises(StorageUnavailable, match="^Source Registry persistence is unavailable$"):
        service.authenticate_client(generate_credential().api_key)


def test_authenticated_handle_rejects_forgery_mutation_and_another_service(database, service, registry):
    _, client, _, _ = registry
    auth = service.authenticate_client(service.issue_credential(client.client_id).api_key)
    forged = AuthenticatedClient(**auth.model_dump())
    mutated = auth.model_copy(update={"client_id": uuid4()})
    for supplied in (forged, mutated):
        with pytest.raises(AuthenticationRejected):
            service.authorize_source(supplied, "source-one")
    with pytest.raises(AuthenticationRejected):
        SourceRegistryService(database).authorize_source(auth, "source-one")


def test_authorize_ingestion_uses_one_snapshot_while_another_connection_revokes(database, registry, monkeypatch):
    _, client, _, _ = registry
    service = SourceRegistryService(database)
    issued = service.issue_credential(client.client_id)
    original = SourceRepository.resolve_binding

    def revoke_then_resolve(repo, *args):
        service.revoke_credential(issued.credential.credential_id)
        return original(repo, *args)

    monkeypatch.setattr(SourceRepository, "resolve_binding", revoke_then_resolve)
    assert service.authorize_ingestion(issued.api_key, "source-one").client_id == client.client_id
    with pytest.raises(AuthenticationRejected):
        service.authorize_ingestion(issued.api_key, "source-one")


def test_issue_validates_client_identity_and_expiry_before_persistence(database, service, registry):
    _, client, _, _ = registry
    for invalid in ("not-uuid", uuid4()):
        with pytest.raises(InvalidServiceInput):
            service.issue_credential(invalid)
    for invalid_expiry in (datetime.now(UTC), datetime(2030, 1, 1),
                           datetime(2030, 1, 1, tzinfo=timezone(timedelta(hours=1)))):
        with pytest.raises(InvalidServiceInput):
            service.issue_credential(client.client_id, invalid_expiry)
    assert _credential_count(database) == 0


def test_credential_utilities_use_random_32_bytes_and_constant_time_comparison(monkeypatch):
    calls = []
    comparisons = []

    def compare_digests(left, right):
        comparisons.append((len(left), len(right)))
        return left == right

    monkeypatch.setattr("secrets.token_urlsafe", lambda size: calls.append(size) or "A" * 43)
    monkeypatch.setattr("soc_graphrag.modules.source_registry.credentials.hmac.compare_digest", compare_digests)
    generated = generate_credential()
    parsed = parse_api_key(generated.api_key)
    assert calls == [32] and verify_digest(parsed, generated.digest)
    assert not verify_digest(parsed, SecretStr("a" * 64))
    assert not verify_digest(parsed, SecretStr("not a digest"))
    assert comparisons == [(64, 64), (64, 64)]
    assert generated.digest.get_secret_value() not in repr(generated)


def test_does_not_reuse_credential_id(database, service, registry, monkeypatch):
    _, client, _, _ = registry
    generated = generate_credential()
    monkeypatch.setattr("soc_graphrag.modules.source_registry.service.generate_credential", lambda: generated)
    original = service.issue_credential(client.client_id)
    service.revoke_credential(original.credential.credential_id)
    with pytest.raises(StorageUnavailable):
        service.issue_credential(client.client_id)
    assert _credential_count(database) == 1
    with pytest.raises(AuthenticationRejected):
        service.authenticate_client(original.api_key)
