"""Bundle contract tests using the accepted B graph fixture and real SQLite.

Cypher is modeled by the existing graph double, not executed by Neo4j here.
"""
import base64
import json
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
import test_int09b_graph_query as b
import test_kg_int01c as c

from soc_graphrag.modules.graphrag.graph_retrieval import evidence as r
from soc_graphrag.modules.graphrag.graph_retrieval.graph import EventFilter
from soc_graphrag.modules.knowledge_graph import schema_v21 as schema

case, engine, setup, graph = b.case, b.engine, b.setup, b.graph


@pytest.fixture(autouse=True)
def valid_report(monkeypatch):
    # C used a placeholder report; supply a valid INT.09A report BEFORE
    # projection so the actual lineage/fingerprint covers those bytes.
    original = c.store
    def store(db, *args, **kwargs):
        rid = original(db, *args, **kwargs)
        report = b'{"report_version":1,"event_source":"fixture","validation":{"findings":[]},"issues":[]}'
        with db.connect(immediate=True) as conn:
            conn.execute('UPDATE normalized_events SET validation_report=?,validation_report_sha256=? WHERE event_id=?',
                         (report, sha256(report).hexdigest(), str(rid)))
        return rid
    monkeypatch.setattr(c, 'store', store)


@pytest.fixture
def service(graph):
    return r.EvidenceRetrievalService(graph[0])


def test_find_events_partial_and_final_page(service, graph):
    first = service.retrieve(r.FindEvents(limit=2))
    assert first.status is r.RetrievalStatus.PARTIAL and first.metadata['next_offset'] == 2
    assert len(first.data['events']) == len(first.provenance) == 2
    last = service.retrieve(r.FindEvents(limit=2, offset=2))
    assert last.status == 'FOUND' and last.metadata['page_exhausted'] and not last.metadata['complete']
    assert set(first.provenance) | set(last.provenance) == graph[4] | {graph[5]}
    assert not set(first.provenance) & set(last.provenance)
    assert json.loads(first.to_json())['version'] == r.VERSION
    assert 'observations_json' not in first.data['events'][0]['props']


def test_empty_and_later_empty_are_not_global_negative(service):
    empty = service.retrieve(r.FindEvents(EventFilter(source_id=str(uuid4()))))
    assert empty.status == 'EMPTY' and empty.metadata['complete']
    later = service.retrieve(r.FindEvents(offset=10))
    assert later.status == 'EMPTY' and not later.metadata['complete']
    assert later.metadata['coverage'] == 'REQUESTED_PROJECTED_EVIDENCE_ONLY'


def test_detail_links_observations_and_provenance(service, graph):
    rid = sorted(graph[4])[0]
    detail = service.retrieve(r.GetEvent(rid))
    assert detail.status == 'FOUND' and detail.metadata['complete']
    assert detail.data['relationships'] and detail.data['observations']
    assert all(x['record_id'] == rid for x in detail.data['relationships'])
    assert {x['entity_id'] for x in detail.data['relationships']} == {x['props']['entity_id'] for x in detail.data['entities']}
    assert detail.provenance[rid]['raw_references']
    assert detail.data['normalized'] is detail.data['raw'] is None
    assert isinstance(detail.data['events'][0]['props']['record_time'], str)


def test_unscoped_detail_has_observations_not_edges(service, graph):
    result = service.retrieve(r.GetEvent(graph[5]))
    assert result.status == 'FOUND'
    assert result.data['observations'] and not result.data['relationships'] and not result.data['entities']
    assert result.provenance[graph[5]]['scope_status'] == 'MISSING_SCOPE'


def test_expand_preserves_seed_and_filtered_page(service, graph):
    result = service.retrieve(r.ExpandEntity(graph[3], role='HAS_ACCOUNT', filters=EventFilter(class_uid=3002), limit=1))
    assert result.status == 'PARTIAL'
    assert result.data['entities'][0]['props']['entity_id'] == graph[3]
    assert not result.data['relationships']  # no invented edge: use GetEvent
    assert service.retrieve(r.ExpandEntity(graph[3], role='SOURCE_IP')).status == 'EMPTY'
    assert service.retrieve(r.ExpandEntity('f'*64)).status == 'UNAVAILABLE'


def test_find_entities_keeps_scoped_ids(service, graph, monkeypatch):
    q, driver = graph[:2]
    original = driver.run
    def run(query, **params):
        if query.startswith('MATCH (n:Entity) WHERE'):
            assert params['kind'] == 'Account'
            return c.Rows([n for n in driver.nodes if 'Account' in n['labels'] and n['props']['environment_id'] == params['env']])
        return original(query, **params)
    monkeypatch.setattr(driver, 'run', run)
    result = service.retrieve(r.FindEntities('Account'))
    assert result.status == 'FOUND' and result.data['entities'][0]['props']['entity_id'] == graph[3]
    assert result.provenance == {}  # entity list alone not a log citation


def test_exact_aggregate_and_budget(service):
    result = service.retrieve(r.AggregateEvents(group_by='scope_status'))
    assert result.data['aggregate']['count'] == 3 and result.metadata['complete']
    assert not result.metadata['individual_evidence_listed'] and result.provenance == {}
    limit = service.retrieve(r.AggregateEvents(max_events=1))
    assert limit.status == 'UNAVAILABLE' and limit.data['aggregate'] is None and not limit.metadata['complete']


def test_distinct_account_aggregate_uses_verified_relationships(service):
    result = service.retrieve(r.AggregateEvents(
        operation="COUNT_DISTINCT", field="entity_id", metric_role="HAS_ACCOUNT"
    ))
    assert result.status == "FOUND"
    assert result.data["aggregate"]["count"] == 3
    assert result.data["aggregate"]["metric_value"] == 1
    assert result.metadata["complete"]


def test_inspect_reads_normalized_and_exact_raw(service, graph):
    rid = sorted(graph[4])[0]
    normal = service.retrieve(r.InspectEvidence(rid))
    assert normal.status == 'FOUND' and normal.data['raw'] is None
    result = service.retrieve(r.InspectEvidence(rid, raw_ordinal=0))
    assert result.status == 'FOUND'
    raw = result.data['raw']
    assert sha256(base64.b64decode(raw['payload'])).hexdigest() == raw['payload_sha256']
    assert sha256(result.data['normalized']['payload_json'].encode()).hexdigest() == result.provenance[rid]['payload_sha256']
    assert raw['raw_record_id'] == result.provenance[rid]['raw_references'][0]['raw_record_id']
    assert 'credential_id' not in result.to_json() and 'source_config' not in result.to_json()
    missing = service.retrieve(r.InspectEvidence(rid, raw_ordinal=1))
    assert missing.status == 'UNAVAILABLE' and not missing.metadata['complete']


def test_inspect_corrupt_archive_fails_without_evidence(service, graph):
    rid = sorted(graph[4])[0]
    with graph[2].connect(immediate=True) as conn:
        conn.execute('UPDATE normalized_events SET payload_sha256=? WHERE event_id=?', ('0'*64, rid))
    result = service.retrieve(r.InspectEvidence(rid))
    assert result.status == 'ERROR' and not result.provenance and not result.data['events']


def test_correlate_blocked_insufficient_and_missing(service, graph):
    rid = sorted(graph[4])[0]
    blocked = service.retrieve(r.CorrelateEvent(rid, 'EC.03'))
    assert blocked.status == 'UNAVAILABLE' and blocked.metadata['correlation_status'] == 'BLOCKED'
    assert blocked.metadata['correlation_reason'] == 'NO_AUTHORITATIVE_ACCOUNT_NAMESPACE'
    insufficient = service.retrieve(r.CorrelateEvent(graph[5], 'EC.03-O'))
    assert insufficient.status == 'UNAVAILABLE' and insufficient.metadata['correlation_status'] == 'INSUFFICIENT_SEED'
    missing = service.retrieve(r.GetEvent(str(uuid5(NAMESPACE_URL, 'no-event'))))
    assert missing.status == 'UNAVAILABLE' and missing.metadata['reason'] == 'EVENT_NOT_FOUND'


@pytest.mark.parametrize('status,insufficient,wanted', [('MATCHES', 0, 'FOUND'),
    ('MATCHES', 1, 'PARTIAL'), ('NO_MATCH_IN_RETRIEVED_CANDIDATES', 0, 'EMPTY'),
    ('NO_MATCH_IN_RETRIEVED_CANDIDATES', 1, 'PARTIAL')])
def test_correlation_status_adapter_only(service, graph, monkeypatch, status, insufficient, wanted):
    # Adapter test only: intentionally stub rule output; no claim actual EC match.
    a, b_id = sorted(graph[4])
    seed = graph[0].event(a)['event']
    match = graph[0].event(b_id)['event']
    matches = [{'event': match, 'outcome': 'OBSERVATION_CANDIDATE', 'reason': 'fixture'}] if status == 'MATCHES' else []
    monkeypatch.setattr(graph[0], 'correlate', lambda *args: {'status': status, 'seed': seed, 'matches': matches,
        'rule_version': 'fixture', 'evaluated_candidates': len(matches)+insufficient,
        'candidate_outcomes': {'INSUFFICIENT': insufficient}, 'truncated': False})
    result = service.retrieve(r.CorrelateEvent(a, 'EC.03-O'))
    assert result.status == wanted and not result.data['relationships']
    assert result.metadata['correlation_status'] == status
    if matches:
        assert result.data['correlations'][0]['outcome'] == 'OBSERVATION_CANDIDATE'
        assert result.data['correlations'][0]['physical_edge'] is False
        assert set(result.provenance) == {a, b_id}


def test_pending_and_ack_mismatch(service, graph):
    db = graph[2]
    with db.connect(immediate=True) as conn:
        conn.execute('UPDATE graph_sync_jobs SET initialization_pending=1')
    assert service.retrieve(r.FindEvents()).status == 'UNAVAILABLE'
    with db.connect(immediate=True) as conn:
        conn.execute('UPDATE graph_sync_jobs SET initialization_pending=0')
        conn.execute('UPDATE graph_projection_state SET fingerprint=?', ('0'*64,))
    result = service.retrieve(r.FindEvents())
    assert result.status == 'ERROR' and not result.provenance and not result.data['events']


def test_invalid_and_budget_contract(service, graph, monkeypatch):
    with pytest.raises(TypeError):
        service.retrieve({'cypher': 'MATCH (n) DELETE n'})
    assert service.retrieve(r.FindEvents(EventFilter(class_uid=True))).status == 'ERROR'
    assert service.retrieve(r.InspectEvidence(sorted(graph[4])[0], raw_ordinal=True)).status == 'ERROR'
    monkeypatch.setattr(r, 'MAX_BUNDLE_BYTES', 1000)
    result = service.retrieve(r.FindEvents())
    assert result.status == 'UNAVAILABLE' and result.metadata['reason'] == 'BUNDLE_BYTES_LIMIT'
    assert not result.data['events'] and not result.provenance and result.metadata['next_offset'] is None


def test_correlation_budget_failure_not_empty(service, graph, monkeypatch):
    def fail(*args):
        raise schema.SchemaV21Error('candidate budget exceeded; no complete result')
    monkeypatch.setattr(graph[0], 'correlate', fail)
    result = service.retrieve(r.CorrelateEvent(sorted(graph[4])[0], 'EC.03-O'))
    assert result.status == 'UNAVAILABLE' and not result.metadata['complete']


def test_no_mutations(service, graph):
    q, driver, db, aid, scoped, _, _ = graph
    with db.read_only() as conn:
        before = tuple(conn.iterdump())
    writes = driver.writes
    service.retrieve(r.FindEvents())
    service.retrieve(r.ExpandEntity(aid))
    service.retrieve(r.AggregateEvents())
    service.retrieve(r.InspectEvidence(sorted(scoped)[0], raw_ordinal=0))
    with db.read_only() as conn:
        assert tuple(conn.iterdump()) == before
    assert driver.writes == writes
