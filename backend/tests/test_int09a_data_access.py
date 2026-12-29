"""Exercise scoped evidence access using real migrated SQLite, not live data."""

import base64
import json
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest

from soc_graphrag.cdm_core.contracts import MappingReference
from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import (
    build_envelope,
    build_partition_key,
    serialize_envelope,
    validate_external_message,
)
from soc_graphrag.modules.graphrag.graph_retrieval import storage
from soc_graphrag.modules.graphrag.graph_retrieval.storage import (
    EvidenceDataAccess,
    EvidenceIntegrityError,
    EvidenceReadLimit,
    EvidenceStorageUnavailable,
)
from soc_graphrag.modules.normalized_storage.models import (
    NormalizedEvent,
    NormalizedRawReference,
)
from soc_graphrag.modules.normalized_storage.repository import NormalizedEventRepository
from soc_graphrag.modules.raw_ingestion.models import KafkaStreamIdentity
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.provisioning import (
    load_config,
    provision_sources,
)
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.scope import load_scope_plan
from soc_graphrag.modules.source_registry.service import SourceRegistryService

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'resources/source_registry'
STREAM = KafkaStreamIdentity(cluster_id='test-int09a', topic_incarnation='test-int09a-topic')


def _sha(value):
    return sha256(value).hexdigest()


def _archive(db, ctx, payload, index):
    msg = validate_external_message({
        'contract_version': '1.0', 'message_id': f'int09a-{index}',
        'external_source_id': ctx.external_source_id, 'content_type': 'application/octet-stream',
        'payload_encoding': 'base64', 'payload': base64.b64encode(payload).decode('ascii'),
    })
    envelope = build_envelope(msg, ctx, received_at=ctx.authorized_at)
    record = KafkaRecord('test-int09a', 0, index, build_partition_key(ctx.environment_id, ctx.source_id),
                         serialize_envelope(envelope), None)
    result = RawRepository(db).persist_validated(STREAM, record, envelope)
    assert result.durable and result.receipt.raw_record_id is not None
    return result.receipt.raw_record_id


def _ref(ctx, raw_id, payload, ordinal=0, pointer=''):
    return NormalizedRawReference(raw_id, ordinal, json.dumps({
        'kind': 'cdm.raw.record.v1', 'raw_record_id': str(raw_id),
        'environment_id': str(ctx.environment_id), 'source_id': str(ctx.source_id),
        'sha256': _sha(payload), 'adaptation_pointer': pointer,
    }))


@pytest.fixture
def archive(tmp_path):
    db = SQLiteDatabase(tmp_path / 'int09a.sqlite3')
    with db.connect(immediate=True) as conn:
        assert apply_migrations(conn) == tuple(range(1, 14))
        provision_sources(SourceRepository(conn), load_config(CONFIG / 'development-ds02.json'))
    plan = load_scope_plan(CONFIG / 'development-ds02-scopes.json')
    registry = SourceRegistryService(db)
    key = registry.issue_credential(plan.client_id).api_key
    ctx, other = [registry.authorize_ingestion(key, item.external_source_id) for item in plan.assignments[:2]]
    raw = b'\xff\x00original\r\n'
    raw_id = _archive(db, ctx, raw, 0)
    other_id = _archive(db, other, b'other source', 1)
    payload = '{"class_uid":3002,"time":1642723200000}'
    report = b'{"report_version":1,"event_source":"fixture","validation":{"findings":[]},"issues":[]}'
    event = NormalizedEvent(
        event_id=uuid5(NAMESPACE_URL, 'int09a-fixture'), processing_run_id='int09a', processing_unit_id='1',
        environment_id=ctx.environment_id, source_id=ctx.source_id, class_uid=3002, event_time=1642723200000,
        payload_json=payload, payload_sha256=_sha(payload.encode()), mapping_ref=MappingReference(
            mapping_id='fixture', mapping_version='1', config_format_version=1, schema_version='1.7.0',
            config_sha256='0'*64, class_uid=3002, activity_id=1, type_uid=300201,
        ), schema_version='1.7.0', schema_compile_version=1, schema_sha256='0'*64,
        transform_revisions=(), validation_report=report, validation_report_sha256=_sha(report),
        validation_correlation_id='fixture', validation_status='VALID', toolkit_version='fixture',
        evidence_quality_status='NOT_ASSESSED', evidence_policy_id='technical-integrity', evidence_policy_version='1.0.0',
        decision_policy_version='2.0.0', graph_eligible=True, stored_at=datetime.now(UTC),
    )
    ref = _ref(ctx, raw_id, raw)
    assert NormalizedEventRepository(db).store(event, (ref,))[0] == 'STORED'
    return db, ctx, other, raw, raw_id, other_id, event, ref


def _reader(archive):
    return EvidenceDataAccess(archive[0], archive[1].environment_id)


def _snapshot(db):
    with db.read_only() as conn:
        return tuple(conn.iterdump())


def test_exact_reads_and_no_writes(archive):
    db, ctx, _, raw, raw_id, _, event, _ = archive
    before = _snapshot(db)
    access = _reader(archive)
    item = access.read_normalized(event.event_id, expected_sha256=event.payload_sha256)
    assert item.event == NormalizedEventRepository(db).get_event(event.event_id)
    assert item.raw_references[0].raw_record_id == raw_id
    assert item.raw_references[0].payload_sha256 == _sha(raw)
    evidence = access.read_raw(raw_id, expected_sha256=item.raw_references[0].payload_sha256)
    assert evidence.raw_payload == raw and evidence.payload_size_bytes == len(raw)
    assert evidence.source_id == ctx.source_id and evidence.binding_id == ctx.binding_id
    assert not hasattr(evidence, 'source_config') and not hasattr(evidence, 'credential_id')
    assert _snapshot(db) == before


def test_scope_and_missing(archive):
    db, ctx, other, _, raw_id, other_id, event, _ = archive
    scoped = EvidenceDataAccess(db, ctx.environment_id, source_id=ctx.source_id)
    assert scoped.read_raw(raw_id) is not None
    assert scoped.read_raw(other_id) is None
    assert scoped.read_raw(uuid4()) is None
    assert scoped.read_normalized(uuid5(NAMESPACE_URL, 'missing')) is None
    assert EvidenceDataAccess(db, ctx.environment_id, source_id=other.source_id).read_normalized(event.event_id) is None
    wrong = EvidenceDataAccess(db, uuid4())
    assert wrong.read_raw(raw_id) is None and wrong.read_normalized(event.event_id) is None


def test_invalid_input(archive):
    db, _, _, _, raw_id, _, event, _ = archive
    with pytest.raises(ValueError):
        EvidenceDataAccess(db, str(uuid4()))
    access = _reader(archive)
    with pytest.raises(ValueError):
        access.read_raw(event.event_id)
    with pytest.raises(ValueError):
        access.read_normalized(raw_id)
    with pytest.raises(ValueError):
        access.read_raw(raw_id, expected_sha256='bad')


def test_missing_database_not_created(tmp_path):
    path = tmp_path / 'missing.sqlite3'
    with pytest.raises(EvidenceStorageUnavailable):
        EvidenceDataAccess(SQLiteDatabase(path), uuid4()).read_raw(uuid4())
    assert not path.exists()


def test_pin_mismatch(archive):
    access = _reader(archive)
    with pytest.raises(EvidenceIntegrityError):
        access.read_raw(archive[4], expected_sha256='0'*64)
    with pytest.raises(EvidenceIntegrityError):
        access.read_normalized(archive[6].event_id, expected_sha256='0'*64)


@pytest.mark.parametrize('sql', [
    "UPDATE raw_records SET raw_payload = randomblob(payload_size_bytes) WHERE raw_record_id=?",
    "UPDATE raw_records SET payload_sha256 = printf('%064d',0) WHERE raw_record_id=?",
])
def test_raw_corruption(archive, sql):
    db, _, _, _, raw_id, _, event, _ = archive
    with db.connect(immediate=True) as conn:
        # Deliberately simulate disk/administrative corruption in this disposable fixture only.
        conn.execute("DROP TRIGGER raw_records_no_update")
        conn.execute(sql, (str(raw_id),))
    with pytest.raises(EvidenceIntegrityError):
        _reader(archive).read_raw(raw_id)
    with pytest.raises(EvidenceIntegrityError):
        _reader(archive).read_normalized(event.event_id)


@pytest.mark.parametrize('sql', [
    "UPDATE normalized_events SET payload_sha256 = printf('%064d',0) WHERE event_id=?",
    "UPDATE normalized_events SET validation_report_sha256 = printf('%064d',0) WHERE event_id=?",
    "UPDATE normalized_events SET class_uid=4001 WHERE event_id=?",
    "UPDATE normalized_events SET validation_status='VALID_WITH_WARNINGS' WHERE event_id=?",
    "DELETE FROM normalized_event_raw_refs WHERE event_id=?",
    "UPDATE normalized_event_raw_refs SET ordinal=2 WHERE event_id=?",
    "UPDATE normalized_event_raw_refs SET raw_ref_json=json_set(raw_ref_json,'$.source_id','wrong') WHERE event_id=?",
    "UPDATE normalized_event_raw_refs SET raw_ref_json=json_set(raw_ref_json,'$.adaptation_pointer','~bad') WHERE event_id=?",
    "UPDATE normalized_event_raw_refs SET raw_ref_json=json_set(raw_ref_json,'$.sha256',printf('%064d',0)) WHERE event_id=?",
])
def test_normalized_corruption(archive, sql):
    with archive[0].connect(immediate=True) as conn:
        conn.execute(sql, (str(archive[6].event_id),))
    with pytest.raises(EvidenceIntegrityError):
        _reader(archive).read_normalized(archive[6].event_id)


def test_cross_source_reference_rejected(archive):
    db, ctx, _, _, _, other_id, event, _ = archive
    ref = _ref(ctx, other_id, b'other source')
    with db.connect(immediate=True) as conn:
        conn.execute('UPDATE normalized_event_raw_refs SET raw_record_id=?, raw_ref_json=? WHERE event_id=?',
                     (str(other_id), ref.reference_json, str(event.event_id)))
    with pytest.raises(EvidenceIntegrityError):
        _reader(archive).read_normalized(event.event_id)


def test_duplicate_json_reference_rejected(archive):
    db, _, _, _, _, _, event, ref = archive
    bad = ref.reference_json[:-1] + ', "kind":"cdm.raw.record.v1"}'
    with db.connect(immediate=True) as conn:
        conn.execute('UPDATE normalized_event_raw_refs SET raw_ref_json=? WHERE event_id=?', (bad, str(event.event_id)))
    with pytest.raises(EvidenceIntegrityError):
        _reader(archive).read_normalized(event.event_id)


def test_multiple_references_and_noneligible(archive):
    db, ctx, _, raw, raw_id, _, event, ref = archive
    second = _archive(db, ctx, b'second raw', 2)
    new = replace(event, event_id=uuid5(NAMESPACE_URL, 'int09a-multi'), processing_unit_id='2', graph_eligible=False)
    assert NormalizedEventRepository(db).store(new, (ref, _ref(ctx, second, b'second raw', 1, '/records/0')))[0] == 'STORED'
    result = _reader(archive).read_normalized(new.event_id)
    assert result.event.graph_eligible is False
    assert [r.raw_record_id for r in result.raw_references] == [raw_id, second]
    assert result.raw_references[1].adaptation_pointer == '/records/0'
    assert result.raw_references[0].payload_sha256 == _sha(raw)


def test_limits(archive, monkeypatch):
    access = _reader(archive)
    monkeypatch.setattr(storage, 'MAX_RAW_REFERENCES', 0)
    with pytest.raises(EvidenceReadLimit, match='RAW_REFERENCE_LIMIT'):
        access.read_normalized(archive[6].event_id)
    monkeypatch.setattr(storage, 'MAX_NORMALIZED_BYTES', 1)
    with pytest.raises(EvidenceReadLimit, match='NORMALIZED_BYTES_LIMIT'):
        access.read_normalized(archive[6].event_id)


def test_warning_preserved(archive):
    db, _, _, _, _, _, event, ref = archive
    report = b'{"report_version":1,"event_source":"fixture","validation":{"findings":[{"code":"validation_attribute_enum_value_unknown","level":"warning","message":"fixture"}]},"issues":[]}'
    new = replace(event, event_id=uuid5(NAMESPACE_URL, 'int09a-warning'), processing_unit_id='3',
                  validation_status='VALID_WITH_WARNINGS', validation_report=report, validation_report_sha256=_sha(report))
    NormalizedEventRepository(db).store(new, (ref,))
    assert _reader(archive).read_normalized(new.event_id).event.validation_report == report


def test_live_verifier_contract_on_disposable_archive(archive):
    # Exercise the same verification function without claiming real DS.02 or live DB.
    import runpy

    db, ctx, other, raw, _, other_id, event, _ = archive
    rows = [{'record_id': 'fixture:0', 'sha256': _sha(raw), 'bytes': len(raw)}]
    records = {'fixture:0': str(event.event_id)}
    repo = NormalizedEventRepository(db)
    for index in range(1, 266):
        context = other if index == 1 else ctx
        body = b'other source' if index == 1 else f'fixture raw {index}'.encode()
        rid = other_id if index == 1 else _archive(db, context, body, index)
        new = replace(event, event_id=uuid5(NAMESPACE_URL, f'int09a-verifier-{index}'),
                      processing_unit_id=f'verifier-{index}', source_id=context.source_id)
        repo.store(new, (_ref(context, rid, body),))
        record_id = f'fixture:{index}'
        rows.append({'record_id': record_id, 'sha256': _sha(body), 'bytes': len(body)})
        records[record_id] = str(new.event_id)
    before = _snapshot(db)
    verify = runpy.run_path(str(ROOT / 'scripts/verify-int09a-data-access.py'))['verify']
    baseline = {'record_ids': records, 'validation_statuses': {'VALID': 266}}
    result = verify(db, ctx.environment_id, baseline, rows)
    assert result['normalized_verified'] == result['raw_verified'] == 266
    assert _snapshot(db) == before
    rows[0]['sha256'] = '0'*64
    with pytest.raises(RuntimeError, match='manifest'):
        verify(db, ctx.environment_id, baseline, rows)
