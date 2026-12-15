import base64
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest

from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord
from soc_graphrag.infrastructure.migrations import MIGRATIONS_DIR, apply_migrations
from soc_graphrag.infrastructure.sqlite import BUSY_TIMEOUT_MS, SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import (
    build_envelope,
    build_partition_key,
    serialize_envelope,
    validate_external_message,
)
from soc_graphrag.modules.acquisition.limits import MAX_RAW_PAYLOAD_BYTES
from soc_graphrag.modules.raw_ingestion.errors import (
    IntegrityCode,
    RawIntegrityError,
    RawStorageUnavailable,
    TransportIntegrityError,
)
from soc_graphrag.modules.raw_ingestion.models import (
    KafkaCoordinates,
    KafkaStreamIdentity,
    PersistenceStatus,
    QuarantineReason,
    ReceiptOutcome,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository, RawTransaction
from soc_graphrag.modules.raw_ingestion.transport import record_fingerprint
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService

STREAM = KafkaStreamIdentity(cluster_id="fixture-cluster", topic_incarnation="fixture-topic-incarnation")
TOPIC = "soc.test.raw-persistence.v1"
NOW = datetime(2026, 12, 6, 3, 4, 5, 678901, tzinfo=UTC)
RAW = b"synthetic-opaque\x00\xff\r\n"
RAW_TABLES = ("raw_records", "raw_delivery_receipts", "raw_quarantine", "raw_processing_state")
REGISTRY_TABLES = ("environments", "ingestion_clients", "data_sources", "source_bindings", "client_credentials")


def migrate(database, directory=MIGRATIONS_DIR):
    with database.connect(immediate=True) as connection:
        return apply_migrations(connection, directory)


def snapshot(database, tables):
    with database.read_only() as connection:
        return {name: connection.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall() for name in tables}


def counts(database):
    return [len(rows) for rows in snapshot(database, RAW_TABLES).values()]


def check_database(database):
    with database.read_only() as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


@pytest.fixture
def database(tmp_path):
    database = SQLiteDatabase(tmp_path / "raw-test.sqlite3")
    migrate(database)
    yield database
    check_database(database)


def provision(database):
    with SourceRepository.transaction(database, write=True) as registry:
        env = registry.create_environment(name="Fixture environment")
        client = registry.create_client(environment_id=env.environment_id, name="Fixture client", client_type="relay")
        source = registry.create_source(environment_id=env.environment_id, metadata=SourceMetadata(
            name="Fixture source", producer_hint="fixture producer", source_type_hint="fixture logs",
            source_config={"nested": {"before": ["fixture"]}},
        ))
        registry.create_binding(environment_id=env.environment_id, client_id=client.client_id,
                                source_id=source.source_id, external_source_id="fixture-source")
    service = SourceRegistryService(database, clock=lambda: NOW)
    issued = service.issue_credential(client.client_id)
    return service, issued, service.authorize_ingestion(issued.api_key, "fixture-source")


@pytest.fixture
def provisioned(database):
    return provision(database)


@pytest.fixture
def repo(database):
    return RawRepository(database, clock=lambda: NOW + timedelta(seconds=3))


def delivery(context, *, raw=RAW, offset=0, message_id="fixture-message", **overrides):
    message = validate_external_message({
        "contract_version": "1.0", "message_id": message_id, "external_source_id": context.external_source_id,
        "content_type": "application/octet-stream", "payload_encoding": "base64",
        "payload": base64.b64encode(raw).decode("ascii"), **overrides,
    })
    envelope = build_envelope(message, context, received_at=context.authorized_at - timedelta(microseconds=17))
    key = build_partition_key(context.environment_id, context.source_id)
    return KafkaRecord(TOPIC, 1, offset, key, serialize_envelope(envelope), None), envelope


def persist(repo, context, *, stream=STREAM, **kwargs):
    record, envelope = delivery(context, **kwargs)
    return repo.persist_validated(stream, record, envelope)


def test_rp01_fresh_catalog(tmp_path):
    database = SQLiteDatabase(tmp_path / "new.sqlite3")
    assert migrate(database) == (1, 2, 3, 4, 5, 6, 7, 8)
    expected = hashlib.sha256((MIGRATIONS_DIR / "0002_raw_persistence.sql").read_bytes()).hexdigest()
    with database.connect(immediate=True) as connection:
        assert connection.execute("SELECT name, checksum FROM schema_migrations WHERE version=2").fetchone() == (
            "raw_persistence", expected,
        )
        for pragma, value in (("journal_mode", "wal"), ("foreign_keys", 1), ("synchronous", 2),
                              ("busy_timeout", BUSY_TIMEOUT_MS)):
            assert connection.execute(f"PRAGMA {pragma}").fetchone() == (value,)
    assert counts(database) == [0, 0, 0, 0]
    check_database(database)


def test_rp02_upgrade_registry_without_changes(tmp_path):
    database = SQLiteDatabase(tmp_path / "existing.sqlite3")
    v1 = tmp_path / "v1"
    v1.mkdir()
    sql = (MIGRATIONS_DIR / "0001_source_registry.sql").read_bytes()
    (v1 / "0001_source_registry.sql").write_bytes(sql)
    assert migrate(database, v1) == (1,)
    provision(database)
    before = snapshot(database, (*REGISTRY_TABLES, "schema_migrations"))
    assert migrate(database) == (2, 3, 4, 5, 6, 7, 8)
    after = snapshot(database, (*REGISTRY_TABLES, "schema_migrations"))
    assert [after["schema_migrations"].pop()[0] for _ in range(7)] == [8, 7, 6, 5, 4, 3, 2]
    assert after == before
    check_database(database)


def test_rp03_migration_rerun_preserves_database(database, repo, provisioned):
    persist(repo, provisioned[2])
    tables = (*REGISTRY_TABLES, *RAW_TABLES, "schema_migrations")
    before = snapshot(database, tables)
    assert migrate(database) == ()
    assert snapshot(database, tables) == before


def test_time_context_round_trip_and_same_message_conflict(repo, provisioned):
    context = provisioned[2]
    time_context = {"year": 2022, "utc_offset": "+00:00", "source_ref": "gather/fixture/facts.json"}
    inserted = persist(repo, context, time_context=time_context)
    repeated = persist(repo, context, offset=1, time_context=time_context)
    changed = persist(repo, context, offset=2, time_context={**time_context, "utc_offset": "+01:00"})
    missing = persist(repo, context, offset=3)
    assert (inserted.status, repeated.status, changed.status, missing.status) == (
        PersistenceStatus.ARCHIVED, PersistenceStatus.DUPLICATE, PersistenceStatus.QUARANTINED,
        PersistenceStatus.QUARANTINED,
    )
    raw_id = inserted.receipt.raw_record_id
    with repo.read() as reader:
        raw = reader.get_raw_record(raw_id)
        assert raw.time_context.model_dump() == time_context
        assert raw.raw_payload == RAW and raw.payload_sha256 == hashlib.sha256(RAW).hexdigest()
        receipts = sorted(reader.list_receipts(raw_id), key=lambda receipt: receipt.coordinates.offset)
        assert [receipt.metadata.time_context.utc_offset if receipt.metadata.time_context else None for receipt in receipts] == ["+00:00", "+00:00", "+01:00", None]


def test_rp04_archive_is_atomic_and_initializes_pending(database, repo, provisioned):
    result = persist(repo, provisioned[2])
    assert result.status is PersistenceStatus.ARCHIVED and result.durable
    assert result.receipt.outcome is ReceiptOutcome.ARCHIVED
    assert result.receipt.raw_record_id.version == result.receipt.receipt_id.version == 4
    with repo.read() as reader:
        state = reader.get_processing_state(result.receipt.raw_record_id)
        assert state.status == "PENDING" and state.created_at == state.updated_at == result.receipt.processed_at
    assert counts(database) == [1, 1, 0, 1]


@pytest.mark.parametrize("raw", [
    pytest.param(b'{"fixture":[1,2]}\n', id="RP-05-json"),
    pytest.param("fixture\r\nTiếng Việt\n".encode(), id="RP-06-text"),
    pytest.param(b"\x00\xff\x80\r\n", id="RP-07-binary"),
    pytest.param(bytes(range(256)) * (MAX_RAW_PAYLOAD_BYTES // 256), id="RP-09-raw-cap"),
])
def test_roundtrip_raw_bytes(database, repo, provisioned, raw):
    result = persist(repo, provisioned[2], raw=raw)
    with repo.read() as reader:
        stored = reader.get_raw_record(result.receipt.raw_record_id)
        assert stored.raw_payload == raw
        assert stored.payload_size_bytes == len(raw)
        assert stored.payload_sha256 == hashlib.sha256(raw).hexdigest()
    with database.read_only() as connection:
        assert connection.execute("SELECT typeof(raw_payload) FROM raw_records").fetchone() == ("blob",)
        assert "payload" not in {row[1] for row in connection.execute("PRAGMA table_info(raw_records)")}


def test_rp08_invalid_payload_size_hash_or_wire_cannot_archive(database, repo, provisioned):
    record, envelope = delivery(provisioned[2])
    cases = [replace(record, value=json.dumps({**json.loads(record.value), **fields}).encode()) for fields in (
        {"payload_size_bytes": 1}, {"payload_sha256": "0" * 64}, {"payload": "Zg=="},
        {"content_type": "text/plain"},
    )]
    for invalid in cases:
        with pytest.raises(RawIntegrityError, match="^invalid_raw_envelope$"):
            repo.persist_validated(STREAM, invalid, envelope)
    with pytest.raises(RawIntegrityError, match="^invalid_raw_envelope$"):
        repo.persist_validated(STREAM, record, envelope.model_copy(update={"payload_size_bytes": 1}))
    with pytest.raises(RawIntegrityError, match="^invalid_partition_key$"):
        repo.persist_validated(STREAM, replace(record, key=None), envelope)
    assert counts(database) == [0, 0, 0, 0]


def test_rp10_rp11_rp12_retry_preserves_first_and_uses_latest_delivery_metadata(database, repo, provisioned):
    service, issued, context = provisioned
    first = persist(repo, context)
    retry = persist(repo, context, offset=1)
    assert retry.status is PersistenceStatus.DUPLICATE and retry.durable
    raw_id = first.receipt.raw_record_id
    with repo.read() as reader:
        before = reader.get_raw_record(raw_id)
        pending = reader.get_processing_state(raw_id)
    updated_at = pending.updated_at + timedelta(seconds=1)
    with database.connect(immediate=True) as connection:
        connection.execute("UPDATE raw_processing_state SET updated_at = ?",
                           (updated_at.isoformat(timespec="microseconds").replace("+00:00", "Z"),))
    with SourceRepository.transaction(database, write=True) as registry:
        registry.update_source_metadata(context.source_id, SourceMetadata(
            name="Fixture source", producer_hint="updated producer", source_type_hint="updated type",
            source_config={"after": ["ü"]},
        ))
    rotated = service.issue_credential(context.client_id)
    service.revoke_credential(issued.credential.credential_id)
    later = SourceRegistryService(database, clock=lambda: NOW + timedelta(seconds=2)).authorize_ingestion(
        rotated.api_key, context.external_source_id,
    )
    updated = persist(repo, later, offset=2)
    assert updated.status is PersistenceStatus.DUPLICATE
    assert first.receipt.raw_record_id == retry.receipt.raw_record_id == updated.receipt.raw_record_id
    assert updated.receipt.metadata.credential_id == rotated.credential.credential_id
    with repo.read() as reader:
        assert reader.get_raw_record(raw_id) == before
        persisted = {receipt.receipt_id: receipt for receipt in reader.list_receipts(raw_id)}
        assert persisted == {result.receipt.receipt_id: result.receipt for result in (first, retry, updated)}
        assert persisted[updated.receipt.receipt_id].metadata.source_config == {"after": ["ü"]}
        assert persisted[updated.receipt.receipt_id].metadata.received_at != before.source.received_at
        assert persisted[updated.receipt.receipt_id].metadata.authorized_at == later.authorized_at
        assert reader.get_processing_state(raw_id).updated_at == updated_at
    assert counts(database) == [1, 3, 0, 1]


@pytest.mark.parametrize("changes", [
    pytest.param({"raw": b"changed opaque fixture"}, id="RP-13-payload"),
    pytest.param({"content_type": "text/plain"}, id="RP-14-content-type"),
    pytest.param({"log_type_hint": ""}, id="RP-14-null-vs-empty-hint"),
])
def test_business_conflict_preserves_both_records(database, repo, provisioned, changes):
    context = provisioned[2]
    first = persist(repo, context)
    record, envelope = delivery(context, offset=1, **changes)
    record = replace(record, headers=(("duplicate", None), ("duplicate", b"\x00\xff")))
    conflict = repo.persist_validated(STREAM, record, envelope)
    assert conflict.status is PersistenceStatus.QUARANTINED and conflict.durable
    assert conflict.receipt.raw_record_id == first.receipt.raw_record_id
    with repo.read() as reader:
        saved = reader.get_by_message(context.client_id, envelope.message_id)
        quarantine = reader.get_quarantine(conflict.receipt.receipt_id)
        assert saved.raw_payload == RAW
        assert quarantine.reason is QuarantineReason.MESSAGE_ID_CONFLICT
        assert quarantine.existing_raw_record_id == saved.raw_record_id
        assert (quarantine.value_bytes, quarantine.key_bytes, quarantine.headers) == (
            record.value, record.key, record.headers,
        )
    assert counts(database) == [1, 2, 1, 1]


def test_rp14_conflict_for_different_resolved_source(database, repo, provisioned):
    service, issued, context = provisioned
    original = persist(repo, context)
    with SourceRepository.transaction(database, write=True) as registry:
        source = registry.create_source(environment_id=context.environment_id, metadata=SourceMetadata(name="Another"))
        registry.create_binding(environment_id=context.environment_id, client_id=context.client_id,
                                source_id=source.source_id, external_source_id="fixture-source-two")
    second_context = service.authorize_ingestion(issued.api_key, "fixture-source-two")
    result = persist(repo, second_context, offset=1)
    assert result.status is PersistenceStatus.QUARANTINED and result.receipt.raw_record_id == original.receipt.raw_record_id
    assert counts(database) == [1, 2, 1, 1]


def test_rp15_distinct_messages_with_equal_bytes(database, repo, provisioned):
    first = persist(repo, provisioned[2], message_id="one")
    second = persist(repo, provisioned[2], message_id="ONE", offset=1)
    assert first.receipt.raw_record_id != second.receipt.raw_record_id
    assert counts(database) == [2, 2, 0, 2]


def test_rp16_same_message_from_different_clients(database, repo, provisioned):
    service, _, context = provisioned
    with SourceRepository.transaction(database, write=True) as registry:
        client = registry.create_client(environment_id=context.environment_id, name="Another", client_type="relay")
        registry.create_binding(environment_id=context.environment_id, client_id=client.client_id,
                                source_id=context.source_id, external_source_id=context.external_source_id)
    issued = service.issue_credential(client.client_id)
    other = service.authorize_ingestion(issued.api_key, context.external_source_id)
    assert persist(repo, context).receipt.raw_record_id != persist(repo, other, offset=1).receipt.raw_record_id
    assert counts(database) == [2, 2, 0, 2]


def test_rp17_transport_redelivery_returns_existing_receipt(database, repo, provisioned):
    record, envelope = delivery(provisioned[2])
    first = repo.persist_validated(STREAM, record, envelope)
    again = repo.persist_validated(STREAM, record, envelope)
    assert again.status is PersistenceStatus.ALREADY_PERSISTED and again.durable
    assert again.receipt == first.receipt
    assert counts(database) == [1, 1, 0, 1]


@pytest.mark.parametrize("changes", [{"raw": b"changed"}, {"headers": (("a", b"\x00"),)}, {"key": b"changed"}])
def test_rp18_same_coordinate_different_evidence_is_integrity_error(database, repo, provisioned, changes):
    context = provisioned[2]
    first = persist(repo, context)
    record, envelope = delivery(context, raw=changes.get("raw", RAW))
    record = replace(record, **{name: value for name, value in changes.items() if name != "raw"})
    with pytest.raises(TransportIntegrityError, match="^kafka_coordinate_fingerprint_mismatch$"):
        repo.persist_validated(STREAM, record, envelope)
    with repo.read() as reader:
        assert reader.get_receipt(first.receipt.coordinates) == first.receipt
    assert counts(database) == [1, 1, 0, 1]


def test_rp19_stream_namespace_includes_broker_and_topic_incarnation(database, repo, provisioned):
    context = provisioned[2]
    first = persist(repo, context)
    for name in ("cluster_id", "topic_incarnation"):
        later = persist(repo, context, stream=STREAM.model_copy(update={name: "different"}))
        assert later.status is PersistenceStatus.DUPLICATE
        assert later.receipt.coordinates.stream != first.receipt.coordinates.stream
    assert counts(database) == [1, 3, 0, 1]


@pytest.mark.parametrize(("value", "key", "headers"), [
    pytest.param(b'{"client_id":"invalid"\xff', b"\x00\xff", (("binary", b"\xff"), ("名", b"\x00")), id="RP-20-malformed"),
    pytest.param(None, None, (("same", None), ("same", b""), ("same", b"\x80")), id="RP-21-tombstone"),
    pytest.param(b"", b"", (), id="empty-values"),
    pytest.param(b"not an envelope", None, None, id="absent-headers"),
])
def test_quarantine_exact_evidence_and_no_work(database, repo, value, key, headers):
    record = KafkaRecord(TOPIC, 0, 0, key, value, headers)
    first = repo.persist_quarantine(STREAM, record, QuarantineReason.MALFORMED_ENVELOPE)
    redelivery = repo.persist_quarantine(STREAM, record, QuarantineReason.MALFORMED_ENVELOPE)
    assert first.durable and first.status is PersistenceStatus.QUARANTINED
    assert first.receipt.value_sha256 == (None if value is None else hashlib.sha256(value).hexdigest())
    assert redelivery.status is PersistenceStatus.ALREADY_PERSISTED
    assert redelivery.receipt == first.receipt and redelivery.quarantine_id == first.quarantine_id
    with repo.read() as reader:
        evidence = reader.get_quarantine(first.receipt.receipt_id)
        assert (evidence.value_bytes, evidence.key_bytes, evidence.headers) == (value, key, headers)
        assert reader.list_pending() == []  # RP-22
    assert counts(database) == [0, 1, 1, 0]


def test_fingerprint_frames_null_empty_binary_and_ordered_headers():
    root = KafkaRecord(TOPIC, 0, 0, None, None, None)
    samples = [
        root, replace(root, value=b""), replace(root, key=b""), replace(root, headers=()),
        replace(root, headers=(("duplicate", None), ("duplicate", b"\x00\xff"))),
        replace(root, headers=(("duplicate", b"\x00\xff"), ("duplicate", None))),
        replace(root, headers=(("duplicate", b""), ("duplicate", b"\x00\xff"))),
        replace(root, key=b"ab", value=b"c"), replace(root, key=b"a", value=b"bc"),
    ]
    assert len({record_fingerprint(sample) for sample in samples}) == len(samples)
    assert record_fingerprint(root) == record_fingerprint(replace(root, topic="other", offset=12))


def _abort_insert(database, table):
    with database.connect(immediate=True) as connection:
        connection.execute(
            f"""CREATE TRIGGER test_reject BEFORE INSERT ON {table}
                BEGIN SELECT RAISE(ABORT, 'synthetic internal diagnostic'); END"""
        )


@pytest.mark.parametrize("table", ["raw_delivery_receipts", "raw_processing_state"])
def test_rp23_write_failure_rolls_back_all_new_raw_rows(database, repo, provisioned, table):
    _abort_insert(database, table)
    record, envelope = delivery(provisioned[2])
    with repo.transaction() as transaction:
        with pytest.raises(RawIntegrityError, match="^raw_storage_constraint_violation$"):
            transaction.persist_validated(STREAM, record, envelope)
        assert transaction.get_by_message(envelope.client_id, envelope.message_id) is None
        assert transaction.get_receipt(KafkaCoordinates(stream=STREAM, topic=TOPIC, partition=1, offset=0)) is None
    assert counts(database) == [0, 0, 0, 0]


def test_rp24_quarantine_failure_rolls_back_receipt(database, repo):
    _abort_insert(database, "raw_quarantine")
    with pytest.raises(RawIntegrityError, match="^raw_storage_constraint_violation$"):
        repo.persist_quarantine(STREAM, KafkaRecord(TOPIC, 1, 0, None, b"bad", None), QuarantineReason.MALFORMED_ENVELOPE)
    assert counts(database) == [0, 0, 0, 0]


def test_rp25_real_commit_failure_never_returns_durable(database, repo, provisioned):
    with database.connect(immediate=True) as connection:
        connection.execute("CREATE TABLE test_parent (id INTEGER PRIMARY KEY)")
        connection.execute("""
            CREATE TABLE test_child (id INTEGER REFERENCES test_parent(id) DEFERRABLE INITIALLY DEFERRED)
        """)
        connection.execute("""
            CREATE TRIGGER test_error_at_commit AFTER INSERT ON raw_processing_state
            BEGIN INSERT INTO test_child VALUES (1); END
        """)
    record, envelope = delivery(provisioned[2])
    with pytest.raises(RawIntegrityError, match="^raw_storage_constraint_violation$"):
        repo.persist_validated(STREAM, record, envelope)
    with pytest.raises(RawIntegrityError, match="^raw_storage_constraint_violation$"), repo.transaction() as tx:
        seen = tx.persist_validated(STREAM, record, envelope)
        assert not seen.durable and seen.status is PersistenceStatus.ARCHIVED
    assert counts(database) == [0, 0, 0, 0]


def test_rp26_reopen_reads_raw_and_receipt(database, repo, provisioned):
    result = persist(repo, provisioned[2])
    reopened = RawRepository(SQLiteDatabase(database.path))
    with reopened.read() as reader:
        assert reader.get_raw_record(result.receipt.raw_record_id).raw_payload == RAW
        assert reader.get_receipt(result.receipt.coordinates) == result.receipt
        assert reader.list_receipts(result.receipt.raw_record_id) == [result.receipt]


def test_rp27_concurrent_identity_is_written_once(database, repo, provisioned):
    gate = Barrier(2, timeout=4)

    def save(offset):
        gate.wait()
        return persist(repo, provisioned[2], offset=offset)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save, (0, 1)))
    assert {result.status for result in results} == {PersistenceStatus.ARCHIVED, PersistenceStatus.DUPLICATE}
    assert all(result.durable for result in results)
    assert results[0].receipt.raw_record_id == results[1].receipt.raw_record_id
    assert counts(database) == [1, 2, 0, 1]


def test_rp28_disabled_attribution_and_revoked_credential_allow_historical_archive(database, repo, provisioned):
    service, issued, context = provisioned
    service.revoke_credential(issued.credential.credential_id)
    with SourceRepository.transaction(database, write=True) as registry:
        registry.disable_binding(context.binding_id)
        registry.disable_source(context.source_id)
        registry.disable_client(context.client_id)
        registry.disable_environment(context.environment_id)
    assert persist(repo, context).status is PersistenceStatus.ARCHIVED


@pytest.mark.parametrize("field", ["environment_id", "source_id", "binding_id", "credential_id", "client_id"])
def test_rp29_inconsistent_attribution_cannot_archive(database, repo, provisioned, field):
    other = provision(database)[2]
    spoofed = provisioned[2].model_copy(update={field: getattr(other, field)})
    record, envelope = delivery(spoofed)
    with pytest.raises(RawIntegrityError) as failure:
        repo.persist_validated(STREAM, record, envelope)
    assert failure.value.code is IntegrityCode.SOURCE_CONTEXT
    assert counts(database) == [0, 0, 0, 0]
    quarantined = repo.persist_quarantine(STREAM, record, QuarantineReason.INVALID_SOURCE_CONTEXT)
    assert quarantined.durable
    assert counts(database) == [0, 1, 1, 0]


def test_rp30_pending_read_is_bounded_without_duplicate_or_quarantine(database, repo, provisioned):
    context = provisioned[2]
    first = persist(repo, context)
    persist(repo, context, offset=1)
    persist(repo, context, offset=2, raw=b"conflict")
    second = persist(repo, context, offset=3, message_id="other")
    with repo.read() as reader:
        assert {raw.raw_record_id for raw in reader.list_pending()} == {
            first.receipt.raw_record_id, second.receipt.raw_record_id,
        }
        assert len(reader.list_pending(limit=1)) == 1
        assert len(reader.list_receipts(first.receipt.raw_record_id, limit=2, offset=1)) == 2
        for invalid in (0, 101, True):
            with pytest.raises(ValueError, match="Page limit"):
                reader.list_pending(limit=invalid)
    assert counts(database) == [2, 4, 1, 2]


def test_rp31_provenance_reaches_registry_snapshot(database, repo, provisioned):
    _, _, context = provisioned
    record, envelope = delivery(context)
    result = repo.persist_validated(STREAM, record, envelope)
    with repo.read() as reader:
        archived = reader.get_raw_record(result.receipt.raw_record_id)
        receipt = reader.get_receipt(result.receipt.coordinates)
    assert receipt.metadata.received_at == archived.source.received_at == envelope.received_at
    assert receipt.metadata.authorized_at == archived.source.authorized_at == context.authorized_at
    assert receipt.metadata.source_config == archived.source.source_config == context.source_config
    assert receipt.value_sha256 == hashlib.sha256(record.value).hexdigest()
    assert receipt.fingerprint == record_fingerprint(record)
    with SourceRepository.transaction(database) as registry:
        binding = registry.get_binding(archived.source.binding_id)
        assert (binding.environment_id, binding.client_id, binding.source_id, binding.external_source_id) == (
            context.environment_id, context.client_id, context.source_id, context.external_source_id,
        )
        assert registry.get_credential(archived.source.credential_id).client_id == binding.client_id


def test_rp32_evidence_available_only_through_explicit_interfaces(database, repo, provisioned, caplog):
    _, issued, context = provisioned
    key = issued.api_key.get_secret_value()
    sensitive = b"synthetic secret/evidence"
    first = persist(repo, context, raw=sensitive)
    record = KafkaRecord(TOPIC, 2, 0, key.encode(), sensitive, (("private", b"synthetic raw header"),))
    quarantined = repo.persist_quarantine(STREAM, record, QuarantineReason.MALFORMED_ENVELOPE)
    with repo.read() as reader:
        raw = reader.get_raw_record(first.receipt.raw_record_id)
        evidence = reader.get_quarantine(quarantined.receipt.receipt_id)
    with pytest.raises(TransportIntegrityError) as error:
        repo.persist_quarantine(STREAM, replace(record, key=b"changed"), QuarantineReason.MALFORMED_ENVELOPE)
    with database.read_only() as connection:
        digest = connection.execute("SELECT secret_digest FROM client_credentials").fetchone()[0]
        metadata = connection.execute("SELECT receipt_metadata FROM raw_delivery_receipts WHERE outcome='ARCHIVED'")
        metadata_json = metadata.fetchone()[0]
    representations = (repr(raw), repr(evidence), repr(first), repr(quarantined), str(error.value), caplog.text,
                       metadata_json)
    for value in (key, digest, sensitive.decode(), "synthetic raw header"):
        assert all(value not in item for item in representations)
    assert raw.raw_payload == sensitive and evidence.key_bytes == key.encode()


def test_raw_transaction_can_join_explicit_owner_and_roll_back(database, provisioned):
    context = provisioned[2]
    one, first = delivery(context)
    two, second = delivery(context, offset=1)
    with pytest.raises(RuntimeError, match="discard whole batch"), database.connect(immediate=True) as connection:
        owned = RawTransaction(connection)
        assert not owned.persist_validated(STREAM, one, first).durable
        assert not owned.persist_validated(STREAM, two, second).durable
        raise RuntimeError("discard whole batch")
    assert counts(database) == [0, 0, 0, 0]
    with database.connect(immediate=True) as connection:
        owned = RawTransaction(connection)
    with pytest.raises(RawStorageUnavailable, match="^raw_storage_unavailable$"):
        owned.persist_validated(STREAM, one, first)


def test_sql_constraints_and_history_are_enforced(database, repo, provisioned):
    stored = persist(repo, provisioned[2])
    with database.connect(immediate=True) as connection:
        statements = (
            "UPDATE raw_records SET raw_payload = x'FF'",
            "DELETE FROM raw_records",
            "DELETE FROM raw_delivery_receipts",
            "UPDATE raw_processing_state SET status = 'COMPLETE'",
            "DELETE FROM source_bindings",
            "UPDATE client_credentials SET client_id = 'invalid'",
            "INSERT INTO raw_processing_state SELECT * FROM raw_processing_state",
            """INSERT INTO raw_quarantine (quarantine_id, receipt_id, reason_code, existing_raw_record_id, quarantined_at)
               SELECT 'de12ab00-9fd4-44eb-9011-000000000001', receipt_id, 'MESSAGE_ID_CONFLICT',
                      raw_record_id, processed_at FROM raw_delivery_receipts""",
        )
        for statement in statements:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement)
        assert connection.execute("SELECT raw_record_id FROM raw_records").fetchone() == (str(stored.receipt.raw_record_id),)


def test_sql_rejects_duplicate_identities_and_invalid_archive_shapes(database, repo, provisioned):
    persist(repo, provisioned[2])
    with database.connect(immediate=True) as connection:
        for table, id_column, test_values in (
            ("raw_records", "raw_record_id", (
                {"message_id": "bad-size", "payload_size_bytes": 1},
                {"message_id": "bad-config", "source_config": "[]"},
                {"message_id": "bad-time", "archived_at": "2026-12-06T00:00:00.0+00"}, {},
            )),
            ("raw_delivery_receipts", "receipt_id", (
                {"outcome": "UNKNOWN", "record_offset": 1}, {"outcome": "DUPLICATE"},
            )),
        ):
            cursor = connection.execute(f"SELECT * FROM {table}")
            fields = [column[0] for column in cursor.description]
            row = dict(zip(fields, cursor.fetchone(), strict=True))
            for invalid in test_values:
                params = {**row, id_column: str(uuid4()), **invalid}
                sql = f"INSERT INTO {table} ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})"
                with pytest.raises(sqlite3.IntegrityError):
                    connection.execute(sql, tuple(params.values()))


def test_missing_storage_and_invalid_coordinates_never_return_a_receipt(tmp_path, repo):
    missing = RawRepository(SQLiteDatabase(tmp_path / "missing.sqlite3"))
    record = KafkaRecord(TOPIC, 0, 0, None, b"bad", None)
    with pytest.raises(RawStorageUnavailable, match="^raw_storage_unavailable$"), missing.read():
        pytest.fail("missing database opened")
    for invalid in (replace(record, offset=-1), replace(record, partition=True), replace(record, key="not bytes"),
                    replace(record, headers=[("fixture", None)]), replace(record, headers=((b"fixture", None),))):
        with pytest.raises(RawIntegrityError, match="^invalid_transport_record$"):
            repo.persist_quarantine(STREAM, invalid, QuarantineReason.MALFORMED_ENVELOPE)
