import hashlib
import json
import sqlite3
import subprocess
import sys
from uuid import uuid4

import pytest
from auth_test_support import prepare, with_session
from fastapi.testclient import TestClient
from pydantic import ValidationError

from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.migrations import MIGRATIONS_DIR, apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.main import create_app
from soc_graphrag.modules.source_registry.errors import (
    AuthorizationRejected,
    Conflict,
    IntegrityViolation,
)
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.provisioning import (
    ProvisioningConfig,
    load_config,
    provision_sources,
)
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService

CONFIG = PROJECT_ROOT / "resources/source_registry/development.json"
TABLES = ("environments", "ingestion_clients", "data_sources", "source_bindings", "client_credentials")


@pytest.fixture
def config():
    return load_config(CONFIG)


@pytest.fixture
def database(tmp_path):
    db = SQLiteDatabase(tmp_path / "registry.sqlite3")
    with db.connect(immediate=True) as connection:
        apply_migrations(connection)
    return db


def run_provision(db, config, *, dry_run=False):
    manager = db.read_only() if dry_run else db.connect(immediate=True)
    with manager as connection:
        return provision_sources(SourceRepository(connection), config, dry_run=dry_run)


def counts(db):
    with db.read_only() as connection:
        return tuple(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in TABLES)


def snapshot(db):
    with db.read_only() as connection:
        return tuple(connection.iterdump())


def app_for(db):
    return create_app(Settings(_env_file=None, sqlite_path=db.path, neo4j_password=""))


@pytest.fixture
def api(database, config):
    run_provision(database, config)
    auth = prepare(database)
    with TestClient(app_for(database), base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
        yield with_session(client, auth)


def test_prv01_configuration_loads(config):
    assert config.schema_version == 1
    assert len(config.sources) == len(config.bindings) == 3
    assert {b.external_source_id for b in config.bindings} == {"suricata-01", "linux-auth-01", "ansible-01"}
    assert all(source.source_id.version == 4 for source in config.sources)


@pytest.mark.parametrize(("field", "value"), [("schema_version", 2), ("schema_version", True), ("dataset_id", "extra")])
def test_prv02_invalid_schema_is_rejected(config, field, value):
    with pytest.raises(ValidationError):
        ProvisioningConfig.model_validate({**config.model_dump(), field: value})


def test_prv03_dry_run_is_read_only(database, config):
    before = snapshot(database)
    plan = run_provision(database, config, dry_run=True)
    assert (plan.created, plan.unchanged) == (8, 0)
    assert snapshot(database) == before


def test_prv04_first_run_creates_expected_objects(database, config):
    result = run_provision(database, config)
    assert (result.created, result.unchanged) == (8, 0)
    assert counts(database) == (1, 1, 3, 3, 0)


def test_prv05_rerun_preserves_ids_and_timestamps(database, config):
    run_provision(database, config)
    before = snapshot(database)
    result = run_provision(database, config)
    assert (result.created, result.unchanged) == (0, 8)
    assert snapshot(database) == before


def test_prv06_conflicts_do_not_overwrite_metadata_or_rebind(database, config):
    run_provision(database, config)
    before = snapshot(database)
    for section, field, value in (("sources", "name", "New name"),
                                  ("bindings", "binding_id", uuid4()),
                                  ("bindings", "source_id", config.sources[1].source_id)):
        payload = config.model_dump()
        payload[section][0][field] = value
        with pytest.raises(Conflict):
            run_provision(database, ProvisioningConfig.model_validate(payload))
        assert snapshot(database) == before


def test_prv07_configuration_rejects_cross_environment_binding(config):
    payload = config.model_dump()
    payload["bindings"][0]["environment_id"] = uuid4()
    with pytest.raises(ValidationError, match="declared environment"):
        ProvisioningConfig.model_validate(payload)


def test_prv08_late_database_error_rolls_back_every_insert(database, config):
    with database.connect(immediate=True) as connection:
        connection.execute("""CREATE TRIGGER test_block_last_binding BEFORE INSERT ON source_bindings
            WHEN NEW.external_source_id = 'ansible-01' BEGIN SELECT RAISE(ABORT, 'test'); END""")
    with pytest.raises(IntegrityViolation):
        run_provision(database, config)
    assert counts(database) == (0, 0, 0, 0, 0)


def test_prv09_rerun_preserves_disabled_entities(database, config):
    run_provision(database, config)
    with SourceRepository.transaction(database, write=True) as repo:
        repo.disable_environment(config.environment.environment_id)
        repo.disable_client(config.client.client_id)
        repo.disable_source(config.sources[0].source_id)
        repo.disable_binding(config.bindings[0].binding_id)
    before = snapshot(database)
    assert run_provision(database, config).unchanged == 8
    assert snapshot(database) == before


def test_prv10_rerun_does_not_issue_credentials(database, config):
    run_provision(database, config)
    assert counts(database)[-1] == 0
    issued = SourceRegistryService(database).issue_credential(config.client.client_id)
    run_provision(database, config)
    with SourceRepository.transaction(database) as repo:
        assert repo.get_credential(issued.credential.credential_id) == issued.credential
    assert counts(database)[-1] == 1


def test_prv11_explicit_issuance_from_existing_service(database, config):
    run_provision(database, config)
    service = SourceRegistryService(database)
    key = service.issue_credential(config.client.client_id).api_key
    assert service.authenticate_client(key).client_id == config.client.client_id


def test_prv12_three_sources_authorize_with_one_explicit_credential(database, config):
    run_provision(database, config)
    service = SourceRegistryService(database)
    key = service.issue_credential(config.client.client_id).api_key
    for binding in config.bindings:
        result = service.authorize_ingestion(key, binding.external_source_id)
        assert (result.binding_id, result.source_id) == (binding.binding_id, binding.source_id)


def test_prv13_unknown_external_id_never_creates_objects(database, config):
    run_provision(database, config)
    service = SourceRegistryService(database)
    key = service.issue_credential(config.client.client_id).api_key
    before = snapshot(database)
    with pytest.raises(AuthorizationRejected):
        service.authorize_ingestion(key, "unregistered")
    assert snapshot(database) == before


def test_prv14_environment_listing(api, config):
    response = api.get("/api/v1/environments")
    assert response.status_code == 200
    assert [row["environment_id"] for row in response.json()] == [str(config.environment.environment_id)]


def test_prv15_source_listing_is_scoped(api, database, config):
    with SourceRepository.transaction(database, write=True) as repo:
        other = repo.create_environment(name="other environment")
        separate = repo.create_source(environment_id=other.environment_id, metadata=SourceMetadata(name="other source"))
    result = api.get(f"/api/v1/environments/{config.environment.environment_id}/sources")
    assert result.status_code == 200
    assert {row["source_id"] for row in result.json()} == {str(s.source_id) for s in config.sources}
    assert api.get(f"/api/v1/environments/{other.environment_id}/sources").json()[0]["source_id"] == str(separate.source_id)


def test_prv16_source_details(api, config):
    source = config.sources[0]
    response = api.get(f"/api/v1/sources/{source.source_id}")
    assert response.status_code == 200
    assert response.json()["producer_hint"] == source.producer_hint
    assert response.json()["status"] == "ACTIVE"
    assert "source_config" not in response.json()


def test_prv17_clients_listing_is_scoped(api, database, config):
    with SourceRepository.transaction(database, write=True) as repo:
        other = repo.create_environment(name="other environment")
        repo.create_client(environment_id=other.environment_id, name="other", client_type="relay")
    result = api.get(f"/api/v1/environments/{config.environment.environment_id}/clients")
    assert result.status_code == 200
    assert [row["client_id"] for row in result.json()] == [str(config.client.client_id)]


@pytest.mark.parametrize("route", ["environments/{}/sources", "environments/{}/clients", "sources/{}"])
def test_prv18_unknown_id_returns_404(api, route):
    response = api.get("/api/v1/" + route.format(uuid4()))
    assert response.status_code == 404
    assert response.json() == {"detail": "Source Registry record not found"}


@pytest.mark.parametrize("corrupt", [False, True])
def test_prv19_storage_error_is_sanitized_and_never_creates_database(tmp_path, corrupt):
    db = SQLiteDatabase(tmp_path / "missing-or-corrupt.sqlite3")
    if corrupt:
        db.path.write_bytes(b"not sqlite" * 100)
    with TestClient(app_for(db), base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
        client.app.state.auth_service = prepare(SQLiteDatabase(tmp_path / "auth.db"))
        with_session(client, client.app.state.auth_service)
        response = client.get("/api/v1/environments")
    assert response.status_code == 503
    assert response.json() == {"detail": "Source Registry storage unavailable"}
    assert db.path.exists() == corrupt


def test_prv20_public_outputs_and_config_exclude_credentials(api, database, config, caplog, capsys):
    issued = SourceRegistryService(database).issue_credential(config.client.client_id)
    with SourceRepository.transaction(database, write=True) as repo:
        digest = repo.get_credential_digest(issued.credential.credential_id).get_secret_value()
        # The read contract omits opaque source config even if a caller put sensitive data there.
        repo.update_source_metadata(config.sources[0].source_id, SourceMetadata(
            name="Source", source_config={"private": issued.api_key.get_secret_value()}
        ))
    outputs = [api.get(path).text for path in (
        "/api/v1/environments", f"/api/v1/environments/{config.environment.environment_id}/clients",
        f"/api/v1/environments/{config.environment.environment_id}/sources",
        f"/api/v1/sources/{config.sources[0].source_id}",
    )]
    capture = capsys.readouterr()
    outputs.extend([CONFIG.read_text(encoding="utf-8"), caplog.text, capture.out, capture.err])
    assert all(digest not in text and issued.api_key.get_secret_value() not in text for text in outputs)
    assert all("secret_digest" not in text and "api_key" not in text for text in outputs)


def test_prv21_registry_gets_and_unauthenticated_gateway_do_not_modify_database(api, database, config):
    before = snapshot(database)
    for url in ("/api/v1/environments", f"/api/v1/environments/{config.environment.environment_id}/sources",
                f"/api/v1/sources/{config.sources[0].source_id}",
                f"/api/v1/environments/{config.environment.environment_id}/clients"):
        assert api.get(url).status_code == 200
        assert api.post(url, json={}).status_code in {405, 422}
    rejected = TestClient(api.app, client=("127.0.0.1", 50000)).post("/api/v1/logs")
    assert rejected.status_code == 401
    assert rejected.json()["error"]["delivery_outcome"] == "not_enqueued"
    assert snapshot(database) == before


def test_prv22_migration_history_and_schema_are_preserved(database, config):
    sql = MIGRATIONS_DIR / "0001_source_registry.sql"
    expected = "d5be1fd0af7562f794b14c338725670edc0796e196c1cfe9a8c9ddcc45a764d9"
    with database.read_only() as connection:
        initial = connection.execute("SELECT * FROM sqlite_schema ORDER BY name").fetchall()
        migration = connection.execute("SELECT * FROM schema_migrations").fetchall()
    run_provision(database, config)
    auth = prepare(database)
    with TestClient(app_for(database), base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
        assert with_session(client, auth).get("/api/v1/environments").status_code == 200
    with database.read_only() as connection:
        assert connection.execute("SELECT * FROM sqlite_schema ORDER BY name").fetchall() == initial
        assert connection.execute("SELECT * FROM schema_migrations").fetchall() == migration
        assert migration[0][:3] == (1, "source_registry", expected)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert hashlib.sha256(sql.read_bytes()).hexdigest() == expected


def test_external_peer_cannot_use_development_read_api(database):
    with TestClient(app_for(database), client=("192.0.2.1", 50000)) as client:
        assert client.get("/api/v1/environments").status_code == 403
        assert client.get("/api/v1/health/live").status_code == 200


def test_provisioning_cli_backup_dry_run_and_repeat(database, tmp_path, monkeypatch):
    monkeypatch.setenv("SOC_SQLITE_PATH", str(database.path))
    command = [sys.executable, str(PROJECT_ROOT / "scripts/provision-sources.py"),
               "--expect-database", str(database.path)]
    backup = tmp_path / "backup.sqlite3"
    dry = subprocess.run([*command, "--dry-run"], capture_output=True, text=True, check=True, timeout=15)
    assert "would_create=8" in dry.stdout and counts(database) == (0, 0, 0, 0, 0)
    applied = subprocess.run([*command, "--backup", str(backup)], capture_output=True, text=True,
                             check=True, timeout=15)
    assert "created=8" in applied.stdout and counts(SQLiteDatabase(backup)) == (0, 0, 0, 0, 0)
    before = snapshot(database)
    repeat = subprocess.run([*command, "--backup", str(tmp_path / "unused.sqlite3")],
                            capture_output=True, text=True, check=True, timeout=15)
    assert "created=0 unchanged=8" in repeat.stdout and snapshot(database) == before
    assert not (tmp_path / "unused.sqlite3").exists()


def test_config_rejects_duplicate_keys_and_opaque_config(tmp_path, config):
    invalid = tmp_path / "invalid.json"
    invalid.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        load_config(invalid)
    data = config.model_dump(mode="json")
    data["sources"][0]["source_config"] = {"private": "untrusted"}
    invalid.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_config(invalid)


def test_read_only_connection_rejects_writes(database):
    with database.read_only() as connection, pytest.raises(sqlite3.OperationalError, match="readonly"):
        connection.execute("DELETE FROM environments")
