from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_int10a_query_understanding import objective, ready, reference, request, run
from test_qa03d_objective_schema import aggregate, entity
from test_int10c_retrieval_execution import (case, engine, graph, service, setup, valid_report, prepare, Spy)
from soc_graphrag.modules.graph_retrieval import RetrievalPlanner, RetrievalExecutor
from soc_graphrag.modules.graph_retrieval.retrieval import AggregateEvents, ExpandEntity
from soc_graphrag.modules.graph_retrieval.models import EvidenceRef
from soc_graphrag.modules.graph_retrieval.assembler import EvidenceAssembler
from soc_graphrag.modules.graph_retrieval.graph import GraphQueryService, EventFilter
from soc_graphrag.modules.knowledge_graph import schema_v21 as schema

@pytest.fixture
def aggregation_fixture(monkeypatch):
    # Separate graph double: real identity generation, deterministic memberships.
    env = str(uuid4())
    reader = object.__new__(GraphQueryService)
    reader.environment_id = env
    nodes = {}
    for name, value, sensor in [('a','192.0.2.1','a'), ('b','192.0.2.1','b'), ('c','192.0.2.2','a')]:
        scope = f'ds02:{env}:{"a"*64}:sensor:{sensor}'
        eid = schema.entity_id(env, 'IPAddress', 'OBSERVED_LABEL', scope, 'observed_ipv4', value)
        nodes[name] = dict(entity_id=eid, entity_type='IPAddress', identity_scope=scope, environment_id=env, identity_value=value)
    membership = ['a','a','b','c']
    rows = [{'props': {'record_id':str(i), 'sensor_scope':nodes[name]['identity_scope']}} for i,name in enumerate(membership)]
    def read_rows(tx, cypher, *, skip, take, **params):
        selected = [r for r in rows if not params.get('scopes') or r['props']['sensor_scope'] in params['scopes']]
        return selected[skip:skip+take]
    def verified(row):
        node = nodes[membership[int(row['props']['record_id'])]]
        return SimpleNamespace(entities=[{'props':node}], relationships=[{'type':'SOURCE_IP','entity_id':node['entity_id']}])
    monkeypatch.setattr(reader, '_read', lambda fn: fn(None))
    monkeypatch.setattr(reader, '_rows', read_rows)
    monkeypatch.setattr(reader, '_check_scope', lambda scope: None)
    monkeypatch.setattr(reader, '_verified_record', verified)
    return reader, nodes

@pytest.mark.parametrize('target, names, count', [('entity_id', {'a'}, 2), ('entity_value', {'a','b'}, 3)])
def test_ranked_seed_membership(aggregation_fixture, target, names, count):
    reader, nodes = aggregation_fixture
    result = reader.aggregate_events(group_by=target, group_role='SOURCE_IP', group_entity_type='IPAddress', group_order='VALUE_DESC', group_limit=1, include_entity_seeds=True)
    assert len(result['groups']) == 1
    group = result['groups'][0]
    assert group['count'] == count
    assert {s['entity_id'] for s in group['entity_seeds']} == {nodes[n]['entity_id'] for n in names}
    assert {s['identity_scope'] for s in group['entity_seeds']} == {nodes[n]['identity_scope'] for n in names}

@pytest.mark.parametrize('target', ['ENTITY_ID', 'ENTITY_VALUE'])
def test_reference_execution(service, graph, target):
    first = aggregate(group_by=entity(target, 'Account', 'HAS_ACCOUNT'), order='VALUE_DESC', limit=1)
    second = objective('related', subjects=[reference(first['objective_id']) | {'relationship_role':'HAS_ACCOUNT'}])
    plan, query = prepare(service, first, second)
    assert plan.steps[0].parameters.include_entity_seeds
    spy = Spy(service)
    result = RetrievalExecutor(spy).execute(plan, query)
    assert result.status == 'COMPLETE', result
    payload = next(iter(result.evidence_set.aggregations.values()))
    assert len(payload['groups']) == 1
    seeds = payload['groups'][0]['entity_seeds']
    assert {s['entity_id'] for s in seeds} == {graph[3]}
    assert {c.entity_id for c in spy.calls if isinstance(c, ExpandEntity)} == {graph[3]}
    assert set(result.evidence_set.events) == graph[4]
    assert result.budget.llm_calls == 0

@pytest.mark.parametrize('field,value', [('entity_id','invalid'), ('environment_id','invalid')])
def test_invalid_seed_rejected(service, field, value):
    first = aggregate(group_by=entity('ENTITY_VALUE','Account','HAS_ACCOUNT'), order='VALUE_DESC', limit=1)
    second = objective('related', subjects=[reference(first['objective_id']) | {'relationship_role':'HAS_ACCOUNT'}])
    plan, query = prepare(service, first, second)
    def corrupt(req, bundle):
        if isinstance(req, AggregateEvents):
            payload = bundle.data['aggregate']
            groups = [dict(g, entity_seeds=[dict(s, **{field:value}) for s in g['entity_seeds']]) for g in payload['groups']]
            return replace(bundle, data=bundle.data | {'aggregate':payload | {'groups':groups}})
        return bundle
    spy = Spy(service, corrupt)
    result = RetrievalExecutor(spy).execute(plan, query)
    assert result.status == 'FAILED', result
    assert not any(isinstance(c, ExpandEntity) for c in spy.calls)
    assert not result.evidence_set.aggregations

@pytest.mark.parametrize('group', [None, {'target':'EVENT_PROPERTY','property':'severity_id'}])
def test_nonentity_group_rejected(group):
    first = aggregate(**({'group_by':group} if group else {}))
    second = objective('related', subjects=[reference(first['objective_id'])])
    assert run(ready(first, second), request()).status != 'READY'

def test_standalone_aggregate_unchanged():
    query = run(ready(aggregate(group_by=entity())), request())
    assert not RetrievalPlanner().plan(query).plan.steps[0].parameters.include_entity_seeds

def test_assembler_uses_only_referenced_aggregate():
    a = EvidenceAssembler()
    a._store.aggregations['a'] = {'groups':[{'entity_seeds':[{'entity_id':'one'}, {'entity_id':'two'}]}]}
    a._store.aggregations['b'] = {'groups':[{'entity_seeds':[{'entity_id':'other'}]}]}
    assert a.aggregate_entity_seeds([EvidenceRef(kind='aggregations',key='a')]) == [{'entity_id':'one'}, {'entity_id':'two'}]
