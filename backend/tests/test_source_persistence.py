import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from time import monotonic
from uuid import uuid4

import pytest
from pydantic import ValidationError

from soc_graphrag.infrastructure.migrations import (
    MIGRATIONS_DIR,
    MigrationError,
    apply_migrations,
)
from soc_graphrag.infrastructure.sqlite import BUSY_TIMEOUT_MS, SQLiteDatabase
from soc_graphrag.modules.source_registry.errors import (
    Conflict,
    IntegrityViolation,
    NotFound,
    StorageError,
)
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.repository import SourceRepository

TABLES = {"schema_migrations", "environments", "ingestion_clients", "data_sources", "source_bindings",
          "client_credentials"}
RAW_TABLES = {"raw_records", "raw_delivery_receipts", "raw_quarantine", "raw_processing_state"}
SYNC_TABLES = {"graph_sync_jobs", "graph_sync_job_items", "graph_projection_state"}
INVESTIGATION_TABLES = {"investigation_graph", "investigation_mutation", "workspace_evidence_manifest", "investigation_import"}
STAMP = "2026-01-01T00:00:00.000Z"


def migrate(db, directory=MIGRATIONS_DIR):
    with db.connect(immediate=True) as connection:
        return apply_migrations(connection, directory)


def tables(db):
    with db.connect() as connection:
        return {row[0] for row in connection.execute("SELECT name FROM sqlite_schema WHERE type='table'")}


@pytest.fixture
def database(tmp_path):
    db = SQLiteDatabase(tmp_path / "soc.sqlite3")
    migrate(db)
    yield db
    with db.connect() as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def registry(repo):
    env = repo.create_environment(name="Environment")
    client = repo.create_client(environment_id=env.environment_id, name="Client", client_type="relay")
    source = repo.create_source(environment_id=env.environment_id, metadata=SourceMetadata(name="Source"))
    binding = repo.create_binding(environment_id=env.environment_id, client_id=client.client_id,
                                  source_id=source.source_id, external_source_id="external")
    return env, client, source, binding


def test_sp01_migration_new_database(tmp_path):
    db = SQLiteDatabase(tmp_path / "new.sqlite3")
    assert migrate(db) == tuple(range(1, 14))
    assert tables(db) == TABLES | RAW_TABLES | SYNC_TABLES | INVESTIGATION_TABLES | {"auth_user", "auth_session", "normalized_events", "normalized_event_raw_refs"}
    with db.connect() as connection:
        version, name, checksum, applied_at = connection.execute(
            "SELECT * FROM schema_migrations WHERE version = 1"
        ).fetchone()
        assert (version, name, checksum) == (
            1, "source_registry", hashlib.sha256((MIGRATIONS_DIR / "0001_source_registry.sql").read_bytes()).hexdigest()
        )
        assert datetime.fromisoformat(applied_at).tzinfo == UTC


def test_sp02_migration_preserves_existing_tables_and_rows(tmp_path):
    db = SQLiteDatabase(tmp_path / "foundation.sqlite3")
    with db.connect() as connection:
        connection.execute("CREATE TABLE foundation_marker (value TEXT)")
        connection.execute("INSERT INTO foundation_marker VALUES (?)", ("preserved",))
    migrate(db)
    with db.connect() as connection:
        assert connection.execute("SELECT value FROM foundation_marker").fetchall() == [("preserved",)]


def test_sp03_migration_rerun_preserves_data_and_history(database):
    with SourceRepository.transaction(database, write=True) as repo:
        env, _, _, _ = registry(repo)
    with database.connect() as connection:
        previous = connection.execute("SELECT * FROM schema_migrations").fetchall()
    assert migrate(database) == ()
    assert tables(database) == TABLES | RAW_TABLES | SYNC_TABLES | INVESTIGATION_TABLES | {"auth_user", "auth_session", "normalized_events", "normalized_event_raw_refs"}
    with database.connect() as connection:
        assert connection.execute("SELECT * FROM schema_migrations").fetchall() == previous
        assert connection.execute("SELECT environment_id FROM environments").fetchall() == [(str(env.environment_id),)]


def test_sp04_changed_migration_checksum_detected(database, tmp_path):
    directory = tmp_path / "catalog"
    directory.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        suffix = b"\n-- changed\n" if path.name == "0001_source_registry.sql" else b""
        (directory / path.name).write_bytes(path.read_bytes() + suffix)
    with pytest.raises(MigrationError, match="checksum"):
        migrate(database, directory)


@pytest.mark.parametrize("invalid", ["NOT SQL;", "COMMIT;"])
def test_sp05_failed_migration_rolls_back_schema_and_history(tmp_path, invalid):
    db = SQLiteDatabase(tmp_path / "broken.sqlite3")
    (tmp_path / "0001_first.sql").write_text("CREATE TABLE scratch (a TEXT);", encoding="utf-8")
    (tmp_path / "0002_invalid.sql").write_text(f"INSERT INTO scratch VALUES ('x'); {invalid}", encoding="utf-8")
    # Even a catch inside the outer transaction cannot leave partially applied migrations.
    with db.connect(immediate=True) as connection, pytest.raises(MigrationError, match="Migration 2"):
        apply_migrations(connection, tmp_path)
    assert tables(db) == set()


def test_sp06_connection_pragmas(database):
    for immediate in (True, False):
        with database.connect(immediate=immediate) as connection:
            for name, value in {"foreign_keys": 1, "journal_mode": "wal",
                                "synchronous": 2, "busy_timeout": BUSY_TIMEOUT_MS}.items():
                assert connection.execute(f"PRAGMA {name}").fetchone() == (value,)


def test_sp07_create_and_get_registry_identity(database):
    with SourceRepository.transaction(database, write=True) as repo:
        env, client, source, binding = registry(repo)
        fixed = uuid4()
        assert repo.create_environment(name="Provisioned", environment_id=str(fixed)).environment_id == fixed
    with SourceRepository.transaction(database) as repo:
        assert repo.get_environment(env.environment_id) == env
        assert repo.get_client(client.client_id) == client
        assert repo.get_source(source.source_id) == source
        assert repo.get_binding(binding.binding_id) == binding
        for record in (env, client, source, binding):
            assert record.created_at.tzinfo == UTC and record.status == "ACTIVE"


def test_sp08_duplicate_binding_is_conflict(database):
    with SourceRepository.transaction(database, write=True) as repo:
        env, client, source, _ = registry(repo)
        with pytest.raises(Conflict):
            repo.create_binding(environment_id=env.environment_id, client_id=client.client_id,
                                source_id=source.source_id, external_source_id="external")


def test_sp09_external_id_is_scoped_to_client(database):
    with SourceRepository.transaction(database, write=True) as repo:
        env, _, source, first = registry(repo)
        second = repo.create_client(environment_id=env.environment_id, name="Second", client_type="relay")
        bound = repo.create_binding(environment_id=env.environment_id, client_id=second.client_id,
                                    source_id=source.source_id, external_source_id=first.external_source_id)
        assert bound.binding_id != first.binding_id


def test_sp10_binding_rejects_missing_reference(database):
    with SourceRepository.transaction(database, write=True) as repo:
        env, client, _, _ = registry(repo)
        with pytest.raises(IntegrityViolation):
            repo.create_binding(environment_id=env.environment_id, client_id=client.client_id,
                                source_id=uuid4(), external_source_id="missing")


@pytest.mark.parametrize("mismatch", ["client", "source"])
def test_sp11_cross_environment_rejected_in_repository_and_sql(database, mismatch):
    with SourceRepository.transaction(database, write=True) as repo:
        env, client, source, _ = registry(repo)
        _, other_client, other_source, _ = registry(repo)
        client_id = other_client.client_id if mismatch == "client" else client.client_id
        source_id = other_source.source_id if mismatch == "source" else source.source_id
        with pytest.raises(IntegrityViolation):
            repo.create_binding(environment_id=env.environment_id, client_id=client_id,
                                source_id=source_id, external_source_id="cross")
    with database.connect() as connection, pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        connection.execute("INSERT INTO source_bindings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           (str(uuid4()), str(env.environment_id), str(client_id),
                            str(source_id), "sql-cross", "ACTIVE", STAMP, STAMP))


@pytest.mark.parametrize("value", ["broken{", "[]", "null", '"text"'])
def test_sp12_json_sql_requires_valid_object(database, value):
    with SourceRepository.transaction(database, write=True) as repo:
        _, _, source, _ = registry(repo)
    with database.connect() as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE data_sources SET source_config_json=? WHERE source_id=?",
                           (value, str(source.source_id)))


def test_sp13_invalid_status_and_non_utc_timestamp_are_rejected(database):
    with SourceRepository.transaction(database, write=True) as repo:
        env, _, _, _ = registry(repo)
    with database.connect() as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE environments SET status='UNKNOWN' WHERE environment_id=?",
                               (str(env.environment_id),))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE environments SET updated_at='2026-01-01T01:00:00+01:00'")
    with pytest.raises(ValidationError):
        type(env).model_validate({**env.model_dump(), "status": "UNKNOWN"})


def test_sp14_resolve_binding_returns_scope_metadata_and_four_statuses(database):
    with SourceRepository.transaction(database, write=True) as repo:
        env, client, source, binding = registry(repo)
        result = repo.resolve_binding(client.client_id, "external")
        assert (result.environment_id, result.client_id, result.source_id, result.binding_id) == (
            env.environment_id, client.client_id, source.source_id, binding.binding_id
        )
        assert result.source_metadata.name == "Source" and result.external_source_id == "external"
        assert {result.environment_status, result.client_status, result.source_status, result.binding_status} == {"ACTIVE"}


def test_sp15_unknown_binding_does_not_create_data(database):
    with SourceRepository.transaction(database, write=True) as repo:
        with pytest.raises(NotFound):
            repo.resolve_binding(uuid4(), "not-provisioned")
    with database.connect() as connection:
        for table in TABLES - {"schema_migrations"}:
            assert connection.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


def test_sp16_source_metadata_round_trip_and_environment_listing(database):
    metadata = SourceMetadata(name="Updated", producer_hint="arbitrary-producer", source_type_hint="custom-source",
                              source_config={"nested": [1, {"label": "Tiếng Việt"}], "enabled": True})
    with SourceRepository.transaction(database, write=True) as repo:
        env, client, source, _ = registry(repo)
        other, _, _, _ = registry(repo)
        updated = repo.update_source_metadata(source.source_id, metadata)
        assert updated.source_config == metadata.source_config
    with SourceRepository.transaction(database) as repo:
        assert repo.list_sources(env.environment_id) == [updated]
        assert repo.list_sources(other.environment_id)[0].source_id != source.source_id
        assert repo.resolve_binding(client.client_id, "external").source_metadata == metadata


def test_sp17_disable_preserves_identity_binding_and_statuses(database):
    with SourceRepository.transaction(database, write=True) as repo:
        env, client, source, binding = registry(repo)
        disabled = repo.disable_source(source.source_id)
        assert disabled.source_id == source.source_id and disabled.environment_id == env.environment_id
        assert repo.disable_source(source.source_id) == disabled
        assert repo.get_binding(binding.binding_id) == binding
        assert repo.resolve_binding(client.client_id, "external").source_status == "DISABLED"
        repo.disable_environment(env.environment_id)
        repo.disable_client(client.client_id)
        repo.disable_binding(binding.binding_id)
        result = repo.resolve_binding(client.client_id, "external")
        assert {result.environment_status, result.client_status, result.source_status, result.binding_status} == {"DISABLED"}


def test_sp18_public_credential_metadata_excludes_digest(database):
    raw = "synthetic-test-input"
    digest = hashlib.sha256(raw.encode()).hexdigest()
    with SourceRepository.transaction(database, write=True) as repo:
        _, client, _, _ = registry(repo)
        credential = repo.store_credential_digest(client_id=client.client_id, secret_digest=digest,
                                                  expires_at=datetime.now(UTC) + timedelta(days=1))
        protected = repo.get_credential_digest(credential.credential_id)
        assert protected.get_secret_value() == digest and digest not in repr(protected)
        assert repo.get_credential(credential.credential_id) == credential
        assert "secret_digest" not in credential.model_dump() and digest not in repr(credential)
        assert digest not in repr(repo.list_sources(client.environment_id))
        assert digest not in repr(repo.resolve_binding(client.client_id, "external"))
        revoked = repo.revoke_credential(credential.credential_id)
        assert revoked.status == "REVOKED" and revoked.revoked_at.tzinfo == UTC
        assert repo.revoke_credential(credential.credential_id) == revoked
    with database.connect() as connection:
        assert connection.execute("SELECT secret_digest FROM client_credentials").fetchall() == [(digest,)]
        assert raw not in "\n".join(connection.iterdump())


def test_sp19_caller_rollback_reverts_multiple_repository_operations(database):
    with pytest.raises(IntegrityViolation), SourceRepository.transaction(database, write=True) as repo:
        env = repo.create_environment(name="rollback")
        repo.create_binding(environment_id=env.environment_id, client_id=uuid4(),
                            source_id=uuid4(), external_source_id="missing")
    with SourceRepository.transaction(database) as repo, pytest.raises(NotFound):
        repo.get_environment(env.environment_id)


def test_sp20_reopen_file(database):
    with SourceRepository.transaction(database, write=True) as repo:
        _, client, _, binding = registry(repo)
    reopened = SQLiteDatabase(database.path)
    with SourceRepository.transaction(reopened) as repo:
        assert repo.resolve_binding(client.client_id, "external").binding_id == binding.binding_id


def test_sp21_identity_scope_and_binding_destination_cannot_be_overwritten(database):
    with SourceRepository.transaction(database, write=True) as repo:
        env, client, source, binding = registry(repo)
        other, _, other_source, _ = registry(repo)
        with pytest.raises(Conflict):
            repo.create_client(client_id=client.client_id, environment_id=other.environment_id, name="overwrite",
                               client_type="relay")
        with pytest.raises(Conflict):
            repo.create_source(source_id=source.source_id, environment_id=other.environment_id,
                               metadata=SourceMetadata(name="overwrite"))
        alternative = repo.create_source(environment_id=env.environment_id, metadata=SourceMetadata(name="alternative"))
        with pytest.raises(Conflict):
            repo.create_binding(environment_id=env.environment_id, client_id=client.client_id,
                                source_id=alternative.source_id, external_source_id="external")
        assert repo.get_binding(binding.binding_id).source_id == source.source_id != other_source.source_id
        assert repo.get_client(client.client_id) == client and repo.get_source(source.source_id) == source


def test_sp22_competing_writer_expires_at_busy_timeout(database):
    def attempt_write():
        start = monotonic()
        with pytest.raises(StorageError, match="SQLITE_BUSY"), SourceRepository.transaction(database, write=True):
            pytest.fail("Second writer acquired the lock while the first held it")
        return monotonic() - start

    with ThreadPoolExecutor(max_workers=1) as executor, SourceRepository.transaction(database, write=True) as repo:
        first = repo.create_environment(name="first")
        elapsed = executor.submit(attempt_write).result(timeout=8)
        assert BUSY_TIMEOUT_MS / 1000 - 0.1 <= elapsed < 8
    with SourceRepository.transaction(database, write=True) as repo:
        second = repo.create_environment(name="second")
        assert repo.get_environment(first.environment_id) == first
        assert repo.get_environment(second.environment_id) == second


def test_source_metadata_model_rejects_blank_name_and_invalid_json():
    with pytest.raises(ValidationError):
        SourceMetadata(name=" ")
    with pytest.raises(ValidationError):
        SourceMetadata(name="array", source_config=[])
    with pytest.raises(ValidationError):
        SourceMetadata(name="NaN", source_config={"n": float("nan")})


def test_repository_rejects_invalid_uuid_and_non_utc_expiry(database):
    with SourceRepository.transaction(database, write=True) as repo:
        _, client, _, _ = registry(repo)
        with pytest.raises(ValidationError):
            repo.create_environment(name="bad ID", environment_id="not a UUID")
        with pytest.raises(ValidationError):
            repo.store_credential_digest(client_id=client.client_id, secret_digest="fixture",
                                         expires_at=datetime.now(timezone(timedelta(hours=1))))
