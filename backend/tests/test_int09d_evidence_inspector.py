"""Traceability tests with real migrated SQLite and the existing runtime graph double."""

import base64
import json
from hashlib import sha256
from threading import Event
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
import test_int09c_evidence_retrieval as bundle_fixtures
import test_kg_int01c as fixture

from soc_graphrag.modules.graphrag.graph_retrieval import evidence as r
from soc_graphrag.modules.graphrag.graph_retrieval.graph import GraphQueryService
from soc_graphrag.modules.graphrag.graph_retrieval.inspector import EvidenceInspector
from soc_graphrag.modules.knowledge_graph import projection_v21 as p
from soc_graphrag.modules.normalized_storage.runtime_scope import RuntimeScopeError

case = bundle_fixtures.case
engine = bundle_fixtures.engine
graph = bundle_fixtures.graph
setup = bundle_fixtures.setup
valid_report = bundle_fixtures.valid_report


@pytest.fixture
def inspector(graph):
    return EvidenceInspector(graph[0])


def _rid(graph):
    return sorted(graph[4])[0]


def _trace(bundle):
    assert bundle.status == 'FOUND' and bundle.metadata['complete']
    trace = bundle.data['traceability']
    assert trace['status'] == 'VERIFIED' and all(trace['checks'].values())
    return trace


def _fail(bundle, reason=None):
    assert bundle.status == 'ERROR' and not bundle.metadata['complete']
    assert not bundle.provenance and not bundle.data['events']
    assert bundle.data['raw'] is None and 'traceability' not in bundle.data
    if reason:
        assert bundle.metadata['reason'] == reason


def test_scoped_chain(inspector, graph):
    rid = _rid(graph)
    bundle = inspector.inspect(rid)
    proof = _trace(bundle)
    assert proof['scope']['status'] == 'VERIFIED_REPLAY_SCOPE'
    assert proof['projection_fingerprint'] == bundle.provenance[rid]['projection_fingerprint']
    assert proof['normalized_lineage_sha256'] == bundle.provenance[rid]['normalized_lineage_sha256']
    assert proof['validation']['report_sha256'] == bundle.data['normalized']['validation_report_sha256']
    assert proof['raw_references'][0]['dataset_record_ids']
    assert len(proof['raw_references'][0]['source_snapshot_sha256']) == 64
    assert bundle.data['relationships'] and bundle.data['observations']
    assert bundle.data['raw'] is None
    assert not any(proof[key] for key in ('authenticity_proven', 'causal_proof',
        'normalization_reexecuted', 'toolkit_reexecuted', 'raw_field_lineage_proven'))
    assert not bundle.metadata['session_snapshot']
    assert 'credential_id' not in bundle.to_json() and 'source_config' not in bundle.to_json()


def test_unscoped_chain_is_not_identity_proof(inspector, graph):
    bundle = inspector.inspect(graph[5])
    proof = _trace(bundle)
    assert proof['scope']['status'] == 'MISSING_SCOPE'
    assert not proof['scope']['provenance_sha256']
    assert not proof['raw_references'][0]['dataset_record_ids']
    assert not bundle.data['relationships'] and bundle.data['observations']


def test_raw_bytes_opt_in_and_ordinal(inspector, graph):
    rid = _rid(graph)
    result = inspector.inspect(rid, raw_ordinal=0)
    trace = _trace(result)
    raw = result.data['raw']
    assert raw['raw_record_id'] == trace['raw_references'][0]['raw_record_id']
    assert sha256(base64.b64decode(raw['payload'], validate=True)).hexdigest() == raw['payload_sha256']
    assert raw['binding_id'] == trace['raw_references'][0]['binding_id']
    missing = inspector.inspect(rid, raw_ordinal=1)
    assert missing.status == 'UNAVAILABLE' and missing.metadata['reason'] == 'RAW_ORDINAL_NOT_FOUND'
    assert missing.data['traceability']['status'] == 'VERIFIED' and missing.data['raw'] is None
    assert not missing.metadata['complete']


def test_other_requests_still_c_contract(inspector, graph):
    req = r.GetEvent(_rid(graph))
    old = r.EvidenceRetrievalService(graph[0]).retrieve(req)
    new = inspector.retrieve(req)
    assert new.to_json() == old.to_json() and 'traceability' not in new.data


def test_missing_or_foreign_event(inspector, graph):
    assert inspector.inspect(str(uuid5(NAMESPACE_URL, 'not-projected'))).status == 'UNAVAILABLE'
    q = graph[0]
    foreign = EvidenceInspector(GraphQueryService(q.service, q.target_id, uuid4()))
    result = foreign.inspect(_rid(graph))
    assert result.status == 'UNAVAILABLE' and not result.data['events'] and not result.provenance


def test_valid_report_rewrite_with_new_digest_detected(inspector, graph):
    # C alone accepts a different well-formed VALID report with its matching hash;
    # D binds the actual report to the original projected lineage.
    rid = _rid(graph)
    report = b'{"report_version":1,"event_source":"changed","validation":{"findings":[]},"issues":[]}'
    with graph[2].connect(immediate=True) as conn:
        conn.execute('UPDATE normalized_events SET validation_report=?,validation_report_sha256=? WHERE event_id=?',
                     (report, sha256(report).hexdigest(), rid))
    assert r.EvidenceRetrievalService(graph[0]).retrieve(r.InspectEvidence(rid)).status == 'FOUND'
    _fail(inspector.inspect(rid), 'TRACEABILITY_MISMATCH')


def test_valid_pointer_rewrite_detected(inspector, graph):
    rid = _rid(graph)
    with graph[2].connect(immediate=True) as conn:
        value = json.loads(conn.execute('SELECT raw_ref_json FROM normalized_event_raw_refs WHERE event_id=?',
                                        (rid,)).fetchone()[0])
        value['adaptation_pointer'] = '/different'
        conn.execute('UPDATE normalized_event_raw_refs SET raw_ref_json=? WHERE event_id=?', (json.dumps(value), rid))
    assert r.EvidenceRetrievalService(graph[0]).retrieve(r.InspectEvidence(rid)).status == 'FOUND'
    _fail(inspector.inspect(rid), 'TRACEABILITY_MISMATCH')


def test_archived_source_snapshot_change_detected(inspector, graph):
    # Only disposable test database: production immutability triggers stay intact.
    rid = graph[5]
    raw_id = _trace(inspector.inspect(rid))['raw_references'][0]['raw_record_id']
    with graph[2].connect(immediate=True) as conn:
        conn.execute('DROP TRIGGER raw_records_no_update')
        config = json.loads(conn.execute('SELECT source_config FROM raw_records WHERE raw_record_id=?',
                                         (raw_id,)).fetchone()[0])
        config['test_fixture_changed'] = True
        conn.execute('UPDATE raw_records SET source_config=? WHERE raw_record_id=?', (json.dumps(config), raw_id))
    assert r.EvidenceRetrievalService(graph[0]).retrieve(r.InspectEvidence(rid)).status == 'FOUND'
    _fail(inspector.inspect(rid), 'TRACEABILITY_MISMATCH')


def test_graph_fingerprint_and_ack_forged_together_detected(inspector, graph):
    # Graph and ACK agree internally but no longer match the actual archive.
    rid = graph[5]  # unscoped Event has no incident edges
    node = next(n for n in graph[1].nodes if n['props'].get('record_id') == rid)
    props = node['props']
    props['normalized_lineage_sha256'] = 'f' * 64
    props.pop('projection_fingerprint')
    props['projection_fingerprint'] = p._hash({
        'event': props, 'labels': sorted(node['labels']), 'entities': [], 'relationships': [],
    })
    with graph[2].connect(immediate=True) as conn:
        conn.execute('UPDATE graph_projection_state SET fingerprint=? WHERE event_id=?',
                     (props['projection_fingerprint'], rid))
    assert r.EvidenceRetrievalService(graph[0]).retrieve(r.InspectEvidence(rid)).status == 'FOUND'
    _fail(inspector.inspect(rid), 'TRACEABILITY_MISMATCH')


def test_missing_ack_or_pending(inspector, graph):
    rid = _rid(graph)
    with graph[2].connect(immediate=True) as conn:
        conn.execute('UPDATE graph_sync_jobs SET initialization_pending=1')
    assert inspector.inspect(rid).status == 'UNAVAILABLE'
    with graph[2].connect(immediate=True) as conn:
        conn.execute('UPDATE graph_sync_jobs SET initialization_pending=0')
        conn.execute('UPDATE graph_projection_state SET fingerprint=? WHERE event_id=?', ('0' * 64, rid))
    _fail(inspector.inspect(rid))


def test_invalid_archived_scope_fails_closed(inspector, graph, monkeypatch):
    def reject(*args):
        raise RuntimeScopeError('fixture scope rejected')
    monkeypatch.setattr(graph[0].service.scope_reader, 'read_graph_event', reject)
    _fail(inspector.inspect(_rid(graph)), 'ARCHIVED_LINEAGE_INVALID')


def test_labels_order_not_semantic(inspector, graph, monkeypatch):
    original = graph[0].event

    def reversed_labels(rid):
        result = original(rid)
        for row in result['relationships']:
            row['entity_labels'] = list(reversed(row['entity_labels']))
        return result

    monkeypatch.setattr(graph[0], 'event', reversed_labels)
    _trace(inspector.inspect(_rid(graph)))


def test_changed_returned_occurrence_detected(inspector, graph, monkeypatch):
    original = graph[0].event

    def omit_edge(rid):
        result = original(rid)
        result['relationships'] = result['relationships'][1:]
        return result

    monkeypatch.setattr(graph[0], 'event', omit_edge)
    _fail(inspector.inspect(_rid(graph)), 'TRACEABILITY_MISMATCH')


def test_bundle_budget_and_bad_input(inspector, graph, monkeypatch):
    rid = _rid(graph)
    _fail(inspector.inspect(rid, raw_ordinal=True))
    monkeypatch.setattr(r, 'MAX_BUNDLE_BYTES', 1024)
    bundle = inspector.inspect(rid)
    assert bundle.status == 'UNAVAILABLE' and bundle.metadata['reason'] == 'BUNDLE_BYTES_LIMIT'
    assert not bundle.data['events'] and 'traceability' not in bundle.data


def test_no_mutation(inspector, graph):
    db, driver = graph[2], graph[1]
    with db.read_only() as conn:
        before = tuple(conn.iterdump())
    writes = driver.writes
    for rid in sorted(graph[4] | {graph[5]}):
        _trace(inspector.inspect(rid, raw_ordinal=0))
    with db.read_only() as conn:
        assert tuple(conn.iterdump()) == before
    assert driver.writes == writes



def test_multiple_raw_refs_all_checked(setup, engine):
    runtime, _, tid, plan, raws, _, contexts = setup
    db = runtime.state.database
    rid = fixture.store(db, contexts[0], raws[0], 10, engine)
    raw2 = fixture._archive(db, contexts[0], raws[0], 11)
    with db.connect(immediate=True) as conn:
        meta = json.loads(conn.execute('SELECT raw_ref_json FROM normalized_event_raw_refs WHERE event_id=?',
                                       (str(rid),)).fetchone()[0])
        meta['raw_record_id'] = str(raw2)
        conn.execute('INSERT INTO normalized_event_raw_refs(event_id,raw_record_id,ordinal,raw_ref_json) VALUES (?,?,?,?)',
                     (str(rid), str(raw2), 1, json.dumps(meta)))
    job = fixture.create(setup)
    assert runtime.run_job(job, Event()).counts == {'PROJECTED': 1}
    inspector = EvidenceInspector(GraphQueryService(runtime, tid, plan.environment_id))
    trace = _trace(inspector.inspect(str(rid)))
    assert [ref['ordinal'] for ref in trace['raw_references']] == [0, 1]
    assert inspector.inspect(str(rid), raw_ordinal=1).data['raw']['raw_record_id'] == str(raw2)
    # Even with raw_ordinal=0, second referenced payload damage must fail.
    with db.connect(immediate=True) as conn:
        conn.execute('DROP TRIGGER raw_records_no_update')
        conn.execute('UPDATE raw_records SET raw_payload=randomblob(payload_size_bytes) WHERE raw_record_id=?',
                     (str(raw2),))
    _fail(inspector.inspect(str(rid), raw_ordinal=0))


def test_acceptance_verifier_on_disposable_target(setup, engine):
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    runtime, driver, tid, plan, raws, _, contexts = setup
    rid = str(fixture.store(runtime.state.database, contexts[0], raws[0], 42, engine))
    job = fixture.create(setup)
    assert runtime.run_job(job, Event()).counts == {'PROJECTED': 1}
    node = next(n for n in driver.nodes if n['props'].get('record_id') == rid)
    dataset_id = plan.assignments[0].archive_members[0] + ':1'
    baseline = {
        'target_id': str(tid), 'record_ids': {dataset_id: rid}, 'validation_statuses': {'VALID': 1},
        'graph': {
            'fingerprints': {rid: node['props']['projection_fingerprint']},
            'entity_ids': [n['props']['entity_id'] for n in driver.nodes if 'Entity' in n['labels']],
            'relationship_ids': [e['props']['rel_id'] for e in driver.edges],
        },
    }
    script = Path(__file__).resolve().parents[2] / 'scripts/verify-int09d-evidence-inspector.py'
    spec = spec_from_file_location('int09d_verifier_test', script)
    verifier = module_from_spec(spec)
    spec.loader.exec_module(verifier)
    result = verifier.verify(runtime, baseline, plan.environment_id)
    assert result['events_verified'] == result['lineage_hashes_recomputed'] == 1
    assert result['raw_records_verified'] == 1 and result['durable_state_preserved']


def test_warning_report_is_checked_and_sanitized(setup, engine):
    runtime, _, tid, plan, raws, _, contexts = setup
    db = runtime.state.database
    rid = str(fixture.store(db, contexts[0], raws[0], 43, engine))
    report = json.dumps({
        'report_version': 1, 'event_source': 'fixture',
        'validation': {'findings': [{
            'code': 'validation_attribute_recommended_missing', 'level': 'warning',
            'message': 'untrusted fixture message should never appear in report summary',
            'details': {'attribute_path': 'user.uid'},
        }]}, 'issues': [],
    }).encode()
    with db.connect(immediate=True) as conn:
        conn.execute('UPDATE normalized_events SET validation_report=?,validation_report_sha256=?,validation_status=?'
                     ' WHERE event_id=?', (report, sha256(report).hexdigest(), 'VALID_WITH_WARNINGS', rid))
    job = fixture.create(setup)
    assert runtime.run_job(job, Event()).counts == {'PROJECTED': 1}
    inspector = EvidenceInspector(GraphQueryService(runtime, tid, plan.environment_id))
    bundle = inspector.inspect(rid)
    trace = _trace(bundle)
    assert trace['validation']['status'] == 'VALID_WITH_WARNINGS'
    assert trace['validation']['findings'][0]['target_path'] == 'user.uid'
    assert 'untrusted fixture message' not in bundle.to_json()
