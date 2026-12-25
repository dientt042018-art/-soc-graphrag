"""CQ.06D.1 regression tests using existing repository fixtures; no live LLM."""
import pytest
from test_int10c_retrieval_execution import (
    Spy, execute, prepare, service, graph, case, engine, setup, valid_report,
    scoped_reads,
)
from test_int10a_query_understanding import literal, objective, ready, reference, run
from soc_graphrag.modules.graphrag.prompts import output_schema
from soc_graphrag.modules.graph_retrieval import RetrievalPlanner, RetrievalPlan
from soc_graphrag.modules.graph_retrieval.assembler import EvidenceAssembler
from soc_graphrag.modules.graph_retrieval.models import EvidenceRef
from soc_graphrag.modules.graph_retrieval.retrieval import GetEvent, ExpandEntity


def consumer(source_role='SOURCE_IP', role='SOURCE_IP', output='EVENTS'):
    ref = reference('obs')
    if source_role is not None:
        ref['source_role'] = source_role
    if role is not None:
        ref['relationship_role'] = role
    return objective('related', expected=output, subjects=[ref])


def observation(rid):
    return objective('obs', expected='OBSERVATIONS', subjects=[literal(rid, 'EVENT_ID')])


def test_provider_schema():
    assert 'source_role' in output_schema()['$defs']['ObjectiveSubject']['properties']


@pytest.mark.parametrize('role', ['SOURCE_IP', 'DESTINATION_IP'])
def test_plan_and_binding(service, graph, role):
    plan, query = prepare(service, observation(sorted(graph[4])[0]), consumer(role), question=f"Inspect {sorted(graph[4])[0]} and find related events.")
    assert query.status == 'READY'
    first, second = plan.steps
    assert first.request_type is GetEvent
    assert second.request_type is ExpandEntity
    binding, = second.input_bindings
    assert binding.upstream_step_id == first.step_id
    assert binding.result_type == 'OBSERVATIONS'
    assert binding.source_role == role
    assert binding.argument == 'entity_id'
    assert second.parameters.role == 'SOURCE_IP'
    assert second.parameters.pin_to_bound_identity_scope
    assert RetrievalPlan.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize('source,role,reason', [
    (None, 'SOURCE_IP', 'OBSERVATION_SOURCE_ROLE_REQUIRED'),
    ('SOURCE_IP', 'HAS_ACCOUNT', 'RELATIONSHIP_ENTITY_TYPE_MISMATCH'),
])
def test_invalid_reference(service, graph, source, role, reason):
    from soc_graphrag.modules.graphrag.query_models import QueryRequest, TrustedContext, Mode
    ctx = TrustedContext.model_validate(dict(environment_id=service.context['environment_id'], graph_target_id=service.context['target_id'], allow_all_sources=True, mode=Mode.QUERY))
    query = run(ready(observation(sorted(graph[4])[0]), consumer(source, role)), QueryRequest(question=f"Inspect {sorted(graph[4])[0]} and find related events.", context=ctx))
    assert query.status != 'READY'
    assert query.reason == reason


def test_real_fixture_binding(service, graph):
    rid = sorted(graph[4])[0]
    bundle = service.retrieve(GetEvent(rid))
    expected = {r['entity_id'] for r in bundle.data['relationships'] if r['type'] == 'SOURCE_IP'}
    assert expected, 'Fixture must contain a source IP relationship'
    spy = Spy(service)
    result = execute(spy, observation(rid), consumer(), question=f"Inspect {rid} and find related events.")
    calls = [r for r in spy.calls if isinstance(r, ExpandEntity)]
    assert {r.entity_id for r in calls} == expected
    props = {e['props']['entity_id']: e['props'] for e in bundle.data['entities']}
    for call in calls:
        assert call.role == 'SOURCE_IP'
        assert call.filters.scope == props[call.entity_id]['identity_scope']
    assert result.status == 'COMPLETE', result
    assert result.budget.llm_calls == 0


def test_missing_relationship(service, graph):
    rid = sorted(graph[4])[0]
    bundle = service.retrieve(GetEvent(rid))
    roles = {r['type'] for r in bundle.data['relationships']}
    role = next(r for r in ('QUERIES_DOMAIN', 'REQUESTS_URL', 'DESTINATION_IP') if r not in roles)
    spy = Spy(service)
    result = execute(spy, observation(rid), consumer(role, None, 'EXISTS'), question=f"Inspect {rid} and check related events.")
    assert not any(isinstance(r, ExpandEntity) for r in spy.calls)
    assert result.objectives[-1].exists == 'FALSE'
    assert result.status == 'COMPLETE'


def test_failed_upstream(service, graph):
    def fail(req, bundle):
        if isinstance(req, GetEvent):
            raise OSError('fixture outage')
        return bundle
    spy = Spy(service, fail)
    result = execute(spy, observation(sorted(graph[4])[0]), consumer(output='EXISTS'), question=f"Inspect {sorted(graph[4])[0]} and check related events.")
    assert result.steps[-1].status == 'SKIPPED'
    assert result.steps[-1].tool_calls == 0
    assert result.objectives[-1].exists != 'FALSE'


def test_scoped_projection_is_not_false(service, graph, scoped_reads):
    rid = sorted(graph[4])[0]
    props = service.retrieve(GetEvent(rid)).data['events'][0]['props']
    spy = Spy(service)
    result = execute(spy, objective('seed'), objective('obs', expected='OBSERVATIONS', subjects=[reference('seed')]), consumer(output='EXISTS'), allowed_scopes=(props['host_scope'],), selected_scope=props['host_scope'])
    assert result.steps[1].status == 'COMPLETE', result
    assert result.steps[-1].status == 'PARTIAL'
    assert 'OBSERVATION_ENTITY_SEEDS_NOT_AVAILABLE' in result.steps[-1].diagnostics
    assert result.objectives[-1].exists == 'UNKNOWN'
    assert not any(isinstance(r, ExpandEntity) for r in spy.calls)


def test_assembler_dedup_scope_and_upstream_isolation():
    # Unit test of extraction after evidence verification, not graph validation.
    assembler = EvidenceAssembler()
    store = assembler._store
    for key, scope in [('a', 'scope1'), ('b', 'scope2'), ('c', 'scope3')]:
        store.entities[key] = {'props': {'entity_id': key, 'identity_scope': scope, 'value': '192.0.2.1'}}
    for key, eid, role in [('r1','a','SOURCE_IP'), ('r2','a','SOURCE_IP'), ('r3','b','SOURCE_IP'), ('r4','c','SOURCE_IP'), ('r5','c','DESTINATION_IP')]:
        store.relationships[key] = {'entity_id': eid, 'type': role}
    refs = [EvidenceRef(kind='entities', key=k) for k in ('a','b','c')]
    refs += [EvidenceRef(kind='relationships', key=k) for k in ('r1','r2','r3','r5')]
    selected = assembler.observation_entity_seeds(refs, 'SOURCE_IP')
    assert [(p['entity_id'], p['identity_scope']) for p in selected] == [('a','scope1'), ('b','scope2')]
    assert assembler.observation_entity_seeds(refs, 'QUERIES_DOMAIN') == []
    assert [p['entity_id'] for p in assembler.observation_entity_seeds(refs, 'DESTINATION_IP')] == ['c']
