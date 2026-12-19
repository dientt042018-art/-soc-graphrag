"""DS.02 replay/acceptance helpers. No live HTTP, Kafka, Toolkit or Neo4j."""
import base64
import json
import os
import runpy
from collections import Counter
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pytest
from test_kg08r3_scope_handoff import _apply, _db, _store

from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord
from soc_graphrag.modules.acquisition.contracts import (
    build_envelope,
    build_partition_key,
    serialize_envelope,
)
from soc_graphrag.modules.raw_ingestion.models import KafkaStreamIdentity
from soc_graphrag.modules.raw_ingestion.repository import RawRepository

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope='module')
def helper():
    return runpy.run_path(str(ROOT / 'scripts/verify-kg-runtime.py'))


@pytest.fixture(scope='module')
def actual_data(helper, tmp_path_factory):
    path = os.environ.get('SOC_TEST_DS02_DEVELOPMENT')
    if not path:
        pytest.skip('Set SOC_TEST_DS02_DEVELOPMENT to verified DS.02 directory')
    root = Path(path)
    plan = helper['load_scope_plan'](helper['PLAN'])
    # Synthetic time-context fixture tests the sender's byte/digest binding only.
    # Live acceptance must use the original Simulator pack, not this fixture.
    clocks = tmp_path_factory.mktemp('clock-fixture') / 'clock.jsonl'
    with clocks.open('w', encoding='utf-8') as out:
        for row in helper['lines'](root / 'provenance.jsonl'):
            if row['source'] != 'openssh':
                continue
            with (root / row['file']).open('rb') as f:
                f.seek(row['offset'])
                raw = f.read(row['bytes'])
            out.write(json.dumps({'payload': base64.b64encode(raw).decode(), 'provenance': {'raw_sha256': row['sha256']}, 'time_context': {'year': 2022, 'utc_offset': '+00:00', 'source_ref': 'synthetic-test-only'}}) + '\n')
    messages = helper['load_messages'](plan, root, clocks)
    return root, plan, clocks, messages


def test_plan_bytes_and_phases(helper, actual_data):
    root, plan, clocks, messages = actual_data
    assert len(messages) == 266
    assert len(helper['select_phase'](messages, 'initial')) == 265
    assert helper['select_phase'](messages, 'incremental')[0][0]['event_type'] == 'flow'
    assert helper['select_phase'](messages, 'duplicate') == messages[:1]
    assert Counter((r['source'], r['event_type']) for r, _, _ in messages) == {('suricata', 'flow'): 52, ('suricata', 'alert'): 9, ('suricata', 'dns'): 22, ('openssh', 'login_success'): 29, ('linux_audit', 'user_auth'): 7, ('linux_audit', 'user_acct'): 28, ('linux_audit', 'user_start'): 23, ('apache_access', 'http_request'): 96}
    assert [m.message_id for _, _, m in helper['load_messages'](plan, root, clocks)] == [m.message_id for _, _, m in messages]
    assert all(m.validated_payload.sha256 == r['sha256'] for r, _, m in messages)


def test_missing_clock_rejected(helper, actual_data, tmp_path):
    root, plan, _, _ = actual_data
    f = tmp_path / 'empty.jsonl'
    f.write_text('')
    with pytest.raises(RuntimeError, match='Missing original'):
        helper['load_messages'](plan, root, f)


def test_clock_digest_rejected(helper, actual_data, tmp_path):
    root, plan, clocks, _ = actual_data
    row = helper['lines'](clocks)[0]
    row['provenance']['raw_sha256'] = '0' * 64
    f = tmp_path / 'bad.jsonl'
    f.write_text(json.dumps(row) + '\n')
    with pytest.raises(RuntimeError, match='digest mismatch'):
        helper['load_messages'](plan, root, f)


def test_conflicting_clock_rejected(helper, actual_data, tmp_path):
    root, plan, clocks, _ = actual_data
    row = helper['lines'](clocks)[0]
    row['time_context']['year'] = 2021
    f = tmp_path / 'bad.jsonl'
    f.write_text(clocks.read_text() + json.dumps(row) + '\n')
    with pytest.raises(RuntimeError, match='Conflicting'):
        helper['load_messages'](plan, root, f)


def test_rekey_edges(helper):
    s = helper['s']
    old = str(uuid5(NAMESPACE_URL, 'old'))
    new = str(uuid5(NAMESPACE_URL, 'new'))
    entity = '1' * 64
    edge = {'record_id': new, 'entity_id': entity, 'type': 'SOURCE_IP', 'props': {'field_path': '/src_endpoint/ip'}}
    assert helper['rekey_edges']([edge], {new: 'dataset:1'}, {'dataset:1': old}) == {s.relationship_id(old, 'SOURCE_IP', '/src_endpoint/ip', entity)}
    assert s.relationship_id(old, 'SOURCE_IP', '/src_endpoint/ip', entity) != s.relationship_id(new, 'SOURCE_IP', '/src_endpoint/ip', entity)


def test_pages(helper):
    def read(limit, offset):
        return {'items': list(range(offset, min(offset+limit, 51))), 'truncated': offset == 0, 'next_offset': 50 if offset == 0 else None}
    assert helper['all_pages'](read, 51) == list(range(51))


def test_bad_cursor_rejected(helper):
    def read(limit, offset):
        return {'items': list(range(50)), 'truncated': True, 'next_offset': 0}
    with pytest.raises(RuntimeError, match='pagination'):
        helper['all_pages'](read, 266)


def test_receipt_and_archive_verification(helper, actual_data, tmp_path):
    root, plan, _, messages = actual_data
    db, registry, key = _db(tmp_path, plan)
    _apply(db, plan)
    stream = KafkaStreamIdentity(cluster_id='fixture-cluster', topic_incarnation='fixture-topic')
    topic = 'soc.raw.logs.v1'
    ledger = tmp_path / 'receipts.jsonl'
    entries = []
    contexts = {a.external_source_id: registry.authorize_ingestion(key, a.external_source_id) for a in plan.assignments}
    for i, (row, a, msg) in enumerate(messages[:-1]):
        context = contexts[a.external_source_id]
        envelope = build_envelope(msg, context, received_at=context.authorized_at)
        record = KafkaRecord(topic, 0, i, build_partition_key(plan.environment_id, a.source_id), serialize_envelope(envelope), None)
        receipt = RawRepository(db).persist_validated(stream, record, envelope).receipt
        item = _store(db, context, msg.validated_payload.raw, receipt.raw_record_id, i)
        # Only a fixture: do not claim the real normalization worker/Toolkit ran.
        with db.connect(immediate=True) as conn:
            conn.execute("UPDATE raw_processing_state SET status='COMPLETED', quality_decision='READY', processing_run_id=?, processing_unit_id=?, snapshot_sha256=?, attempt_count=1, normalized_event_id=? WHERE raw_record_id=?", (item.event.processing_run_id, item.event.processing_unit_id, '1'*64, str(item.event.event_id), str(receipt.raw_record_id)))
        entries.append({'phase': 'initial', 'record_id': row['record_id'], 'message_id': msg.message_id, 'sha256': row['sha256'], 'cluster_id': stream.cluster_id, 'topic_incarnation': stream.topic_incarnation, 'topic': topic, 'partition': 0, 'offset': i})
    ledger.write_text(''.join(json.dumps(x)+'\n' for x in entries), encoding='utf-8')
    broker = {'cluster_id': stream.cluster_id, 'topic_incarnation': stream.topic_incarnation, 'topic': topic, 'group': 'fixture', 'partitions': {0: {'low': 0, 'high': 265, 'committed': 265}}}
    records, ids, summary = helper['verify_archive'](db, plan, root, messages, [ledger], broker, 265)
    assert len(records) == len(ids) == 265 and summary['receipt_outcomes'] == {'ARCHIVED': 265}
    entries[0]['offset'] = 1
    ledger.write_text(''.join(json.dumps(x)+'\n' for x in entries), encoding='utf-8')
    with pytest.raises(RuntimeError, match='matching archive receipt'):
        helper['verify_archive'](db, plan, root, messages, [ledger], broker, 265)
