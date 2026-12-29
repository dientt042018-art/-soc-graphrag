"""Exercise new query operations with actual runtime ACK checks and a graph double.

The double models selection, not Cypher execution; live acceptance is separate.
"""
from threading import Event
from uuid import uuid4

import pytest
import test_kg_int01c as fixture

from soc_graphrag.modules.graphrag.graph_retrieval.graph import (
    EventEntityFilter,
    EventFilter,
    GraphQueryLimit,
    GraphQueryService,
)
from soc_graphrag.modules.knowledge_graph import schema_v21 as s
from soc_graphrag.modules.knowledge_graph.synchronization.models import SyncBlocked

case = fixture.case
engine = fixture.engine
setup = fixture.setup


@pytest.fixture
def graph(setup, engine, monkeypatch):
    service, driver, tid, plan, raws, before, contexts = setup
    db = service.state.database
    first = fixture.store(db, contexts[0], raws[0], 1, engine)
    second = fixture.store(db, contexts[0], raws[0], 2, engine)
    ordinary = fixture.store(db, before, raws[0], 3, engine)
    job = fixture.create(setup)
    assert service.run_job(job, Event()).counts == {'PROJECTED': 3}
    reader = GraphQueryService(service, tid, plan.environment_id)
    account = next(n for n in driver.nodes if 'Account' in n['labels'])
    account_id = account['props']['entity_id']
    original_run = driver.run
    seen = []

    def query(query_text, **params):
        # Simulate the new selection semantics only. All integrity checks and
        # actual SQLite ACK reads still run via the accepted runtime reader.
        if query_text.startswith('MATCH (n:Entity {entity_id:$id}) WHERE'):
            assert 'n.environment_id=$env' in query_text
            return fixture.Rows(n for n in driver.nodes if n['props'].get('entity_id') == params['id']
                                and n['props']['environment_id'] == params['env'])
        if query_text.startswith('MATCH (e:Event) WHERE') and '$class_uid IS NULL' in query_text or (
                query_text.startswith('MATCH (e:Event)-[r]->(n:Entity {entity_id:$id}) WHERE')):
            assert 'e.environment_id=$env' in query_text
            assert 'e.projection_version=$projection' in query_text
            assert 'e.scope_status IN' in query_text
            seen.append((query_text, params.copy()))
            rows = [n for n in driver.nodes if 'Event' in n['labels'] and n['props']['environment_id'] == params['env']]
            if 'id' in params:
                assert 'WITH DISTINCT e' in query_text
                eligible = {e['record_id'] for e in driver.edges if e['entity_id'] == params['id'] and
                            (params.get('role') is None or e['type'] == params['role'])}
                rows = [n for n in rows if n['props']['record_id'] in eligible]
            def matches(n):
                v = n['props']
                scopes = {v.get(k) for k in s.REPLAY_FIELDS}
                return (all(params.get(k) is None or v.get(k) == params[k] for k in
                            ('class_uid', 'source_event_type', 'source_id', 'status_id'))
                        and (not params.get('source_ids') or v['source_id'] in params['source_ids'])
                        and (params.get('scope') is None or params['scope'] in scopes)
                        and (not params.get('scopes') or not scopes.isdisjoint(params['scopes']))
                        and (params.get('start_ms') is None or v.get('record_time_ms', -2**63) >= params['start_ms'])
                        and (params.get('end_ms') is None or v.get('record_time_ms', 2**63-1) <= params['end_ms'])
                        and (params.get('ip') is None or params['ip'] in v.get('observed_ips', []))
                        and (params.get('account') is None or params['account'] in v.get('observed_account_labels', [])))
            rows = sorted(filter(matches, rows), key=lambda n: (n['props'].get('record_time_ms', 2**63-1), n['props']['record_id']))
            skip = params.get('skip', 0)
            return fixture.Rows(rows[skip:skip+params['take']])
        return original_run(query_text, **params)
    monkeypatch.setattr(driver, 'run', query)
    return reader, driver, db, account_id, {str(first), str(second)}, str(ordinary), seen


def test_exact_count_and_group(graph):
    q, _, _, _, scoped, ordinary, _ = graph
    assert q.aggregate_events()['count'] == 3
    assert q.aggregate_events(group_by='class_uid')['groups'] == [{'value': 3002, 'count': 3}]
    result = q.aggregate_events(group_by='scope_status')
    assert result['complete'] and result['coverage'] == 'MATCHING_PROJECTED_EVENTS'
    assert result['groups'] == [{'value': 'MISSING_SCOPE', 'count': 1}, {'value': 'VERIFIED_REPLAY_SCOPE', 'count': 2}]
    assert {n['props']['record_id'] for n in q.events()['items']} == scoped | {ordinary}


def test_expand_filtered_pages(graph):
    q, _, _, aid, scoped, _, seen = graph
    f = EventFilter(class_uid=3002, source_event_type='ssh_login_accepted', start_ms=1642723200000, end_ms=1642723200000)
    first = q.expand_entity(aid, filters=f, role='HAS_ACCOUNT', limit=1)
    second = q.expand_entity(aid, filters=f, role='HAS_ACCOUNT', limit=1, offset=first['next_offset'])
    assert first['seed']['props']['entity_id'] == aid
    assert first['truncated'] and first['next_offset'] == 1 and not second['truncated']
    assert {v['props']['record_id'] for page in (first, second) for v in page['items']} == scoped
    query, params = seen[-1]
    assert 'WITH DISTINCT e RETURN' in query and query.endswith('SKIP $skip LIMIT $take')
    assert params['take'] == 2 and params['start_ms'] == params['end_ms'] == 1642723200000
    assert q.expand_entity(aid, filters=EventFilter(start_ms=1642723200001))['items'] == []


def test_entity_aggregate_and_empty_seed(graph):
    q, _, _, aid, _, _, _ = graph
    assert q.aggregate_events(entity_id=aid, role='HAS_ACCOUNT', group_by='source_event_type')['groups'] == [
        {'value': 'ssh_login_accepted', 'count': 2}]
    assert q.expand_entity(aid, role='SOURCE_IP')['seed'] is not None
    assert q.expand_entity(aid, role='SOURCE_IP')['items'] == []
    assert q.expand_entity('f'*64)['seed'] is None
    assert q.aggregate_events(entity_id='f'*64)['count'] == 0


def test_source_scope_observed_filters_and_parity(graph):
    q, _, _, aid, _, _, _ = graph
    source = q.expand_entity(aid)['items'][0]['props']['source_id']
    scope = q.expand_entity(aid)['seed']['props']['identity_scope']
    f = EventFilter(source_id=source, observed_account='jhall', scope=scope)
    assert q.aggregate_events(filters=f)['count'] == len(q.events(source_id=source, observed_account='jhall', scope=scope)['items']) == 2
    assert q.aggregate_events(filters=EventFilter(source_id=str(uuid4())))['count'] == 0
    assert q.aggregate_events(filters=EventFilter(scope=scope, observed_account='no-match'))['count'] == 0


def test_account_entity_filter_keeps_event_authority_and_exact_role(graph):
    q, _, _, aid, _, _, _ = graph
    event = q.expand_entity(aid)['items'][0]['props']
    filters = EventFilter(
        source_ids=(event['source_id'],),
        scopes=(event['host_scope'],),
        entity_filters=(EventEntityFilter('Account', 'jhall', 'HAS_ACCOUNT'),),
    )
    query, params = q._selection(filters, None, None, extended=True)
    assert 'e.source_id IN $source_ids' in query
    assert 'scope IN [e.sensor_scope,e.host_scope,e.account_observation_scope]' in query
    assert 'e.environment_id=$env' in query and 'n.environment_id=$env' in query
    assert 'n.identity_scope=e.account_observation_scope' in query
    assert 'n.identity_scope IN $scopes' not in query
    assert 'type(link)=$entity_role_0' in query
    assert params['entity_role_0'] == 'HAS_ACCOUNT'


def test_account_group_uses_identity_scope_inside_selected_host(graph):
    q, _, _, aid, _, _, _ = graph
    event = q.expand_entity(aid)['items'][0]['props']
    aggregate = q.aggregate_events(
        filters=EventFilter(scope=event['host_scope']),
        group_by='entity_id',
        group_role='HAS_ACCOUNT',
        group_entity_type='Account',
    )
    assert aggregate['groups'] == [{'value': aid, 'count': 2, 'metric_value': 2}]


def test_budget_no_partial_count(graph):
    q, _, _, aid, _, _, _ = graph
    with pytest.raises(GraphQueryLimit, match='BUDGET'):
        q.aggregate_events(max_events=2)
    with pytest.raises(GraphQueryLimit):
        q.aggregate_events(entity_id=aid, max_events=1)
    assert q.aggregate_events(max_events=3)['count'] == 3


@pytest.mark.parametrize('kwargs', [
    {'group_by': 'class_uid) DELETE e'}, {'role': 'HAS_ACCOUNT'}, {'entity_id': 'bad'},
    {'max_events': 0}, {'max_events': 10_001}, {'max_events': True},
    {'filters': EventFilter(class_uid=True)}, {'filters': EventFilter(source_event_type='unsupported')},
    {'filters': EventFilter(start_ms=10, end_ms=9)},
    {'filters': EventFilter(scope='unknown')}, {'filters': EventFilter(source_id='not-a-uuid')},
    {'filters': EventFilter(scopes=('unknown',))}, {'filters': EventFilter(source_ids=('not-a-uuid',))},
])
def test_bad_query_rejected_before_read(graph, kwargs):
    q, _, _, _, _, _, seen = graph
    with pytest.raises(s.SchemaV21Error):
        q.aggregate_events(**kwargs)
    assert not seen


def test_ack_and_graph_mutation_fail_closed(graph):
    q, driver, db, aid, scoped, _, _ = graph
    event_id = next(iter(scoped))
    with db.connect(immediate=True) as conn:
        old = conn.execute('SELECT fingerprint FROM graph_projection_state WHERE event_id=?', (event_id,)).fetchone()[0]
        conn.execute('UPDATE graph_projection_state SET fingerprint=? WHERE event_id=?', ('a'*64, event_id))
    with pytest.raises(s.SchemaV21Error, match='ACK'):
        q.aggregate_events(entity_id=aid)
    with db.connect(immediate=True) as conn:
        conn.execute('UPDATE graph_projection_state SET fingerprint=? WHERE event_id=?', (old, event_id))
    node = next(n for n in driver.nodes if n['props'].get('record_id') == event_id)
    node['props']['projection_fingerprint'] = 'b'*64
    with pytest.raises(s.SchemaV21Error):
        q.expand_entity(aid)


def test_pending_intent_blocks_new_operations(graph):
    q, _, db, aid, _, _, _ = graph
    with db.connect(immediate=True) as conn:
        conn.execute('UPDATE graph_sync_jobs SET initialization_pending=1')
    with pytest.raises(SyncBlocked):
        q.aggregate_events()
    with pytest.raises(SyncBlocked):
        q.expand_entity(aid)


def test_reads_do_not_write(graph):
    q, driver, db, aid, _, _, _ = graph
    def state():
        with db.read_only() as conn:
            return [list(map(tuple, conn.execute('SELECT * FROM '+table))) for table in
                    ('graph_sync_jobs', 'graph_sync_job_items', 'graph_projection_state')]
    before, writes = state(), driver.writes
    q.aggregate_events(group_by='source_id')
    q.expand_entity(aid)
    assert state() == before and driver.writes == writes


def test_acceptance_verifier_uses_real_sqlite_and_readback(graph):
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    q, driver, _, _, scoped, ordinary, _ = graph
    path = Path(__file__).resolve().parents[2] / 'scripts/verify-int09b-graph-query.py'
    spec = spec_from_file_location('verify_int09b', path)
    verifier = module_from_spec(spec)
    spec.loader.exec_module(verifier)
    baseline = {'target_id': q.target_id, 'record_ids': {rid: rid for rid in scoped | {ordinary}}, 'graph': {
        'fingerprints': {n['props']['record_id']: n['props']['projection_fingerprint'] for n in driver.nodes if 'Event' in n['labels']},
        'entity_ids': [n['props']['entity_id'] for n in driver.nodes if 'Entity' in n['labels']],
        'relationship_ids': [edge['props']['rel_id'] for edge in driver.edges],
    }}
    result = verifier.verify(q.service, baseline, q.environment_id)
    assert result['status'] == 'PASS' and result['events_verified'] == 3
    assert result['aggregate_groups']['class_uid'] == {3002: 3}
    assert result['entities_verified'] == 3 and result['relationships_verified'] == 6
    assert result['durable_state_preserved']


def test_aggregate_is_not_limited_to_first_page(graph, setup, engine):
    q, _, db, _, _, _, _ = graph
    service, _, tid, plan, raws, before, _ = setup
    for index in range(4, 56):
        fixture.store(db, before, raws[0], index, engine)
    job = service.create_job(tid, plan.environment_id).job.job_id
    assert service.run_job(job, Event()).counts == {'PROJECTED': 52}
    page = q.events()
    assert len(page['items']) == 50 and page['truncated']
    assert q.aggregate_events()['count'] == 55
    assert q.aggregate_events(group_by='scope_status')['groups'] == [
        {'value': 'MISSING_SCOPE', 'count': 53}, {'value': 'VERIFIED_REPLAY_SCOPE', 'count': 2}]
