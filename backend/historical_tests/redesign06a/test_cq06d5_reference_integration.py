"""Cross-objective integration; existing graph double, not live Neo4j/Gemini."""
import pytest
from test_int10c_retrieval_execution import (
    case, engine, graph, service, setup, valid_report, prepare, Spy,
)
from test_int10a_query_understanding import objective, reference, ready, run, request, literal
from test_int10b_retrieval_planning import cases, query
from test_qa03d_objective_schema import aggregate, entity
from soc_graphrag.modules.graph_retrieval import RetrievalPlanner, RetrievalExecutor
from soc_graphrag.modules.graph_retrieval.retrieval import GetEvent, ExpandEntity, AggregateEvents


def refs(result, index):
    return {r.key for r in result.objectives[index].evidence if r.kind == 'events'}


def test_event_observation_entity_event_chain(service, graph):
    rid = sorted(graph[4])[0]
    plan, q = prepare(service,
        objective('seed', subjects=[literal(rid, 'EVENT_ID')]),
        objective('obs', expected='OBSERVATIONS', subjects=[reference('seed')]),
        objective('related', subjects=[reference('obs') | {
            'source_role':'HAS_ACCOUNT', 'relationship_role':'HAS_ACCOUNT'}]),
        question=f'Inspect {rid} and find events for its account.')
    spy = Spy(service)
    result = RetrievalExecutor(spy).execute(plan, q)
    assert result.status == 'COMPLETE', result
    assert refs(result, 0) == refs(result, 1) == {rid}
    assert refs(result, 2) == graph[4]
    assert [c.entity_id for c in spy.calls if isinstance(c, ExpandEntity)] == [graph[3]]
    assert result.budget.llm_calls == 0


@pytest.mark.parametrize('target', ['ENTITY_ID', 'ENTITY_VALUE'])
def test_aggregate_event_observation_chain(service, graph, target):
    plan, q = prepare(service,
        aggregate(group_by=entity(target, 'Account', 'HAS_ACCOUNT'), order='VALUE_DESC', limit=1),
        objective('related', subjects=[reference() | {'relationship_role':'HAS_ACCOUNT'}]),
        objective('obs', expected='OBSERVATIONS', subjects=[reference('related')]))
    spy = Spy(service)
    result = RetrievalExecutor(spy).execute(plan, q)
    assert result.status == 'COMPLETE', result
    assert refs(result, 1) == refs(result, 2) == graph[4]
    assert {c.record_id for c in spy.calls if isinstance(c, GetEvent)} == graph[4]
    assert [c.entity_id for c in spy.calls if isinstance(c, ExpandEntity)] == [graph[3]]
    assert sum(isinstance(c, AggregateEvents) for c in spy.calls) == 1
    assert result.budget.llm_calls == 0


@pytest.mark.parametrize('tail', ['EVENTS', 'OBSERVATIONS', 'EVIDENCE_DETAILS'])
def test_correlation_chain_plan(cases, tail):
    original = query(cases['U07'])
    draft = cases['U07'].oracle.model_dump(mode='json', exclude_none=True)
    parent = next(o for o in draft['objectives'] if o['expected_output'] == 'CORRELATIONS')
    draft['objectives'].append(objective('matched', expected=tail, subjects=[reference(parent['objective_id'])]))
    if tail == 'OBSERVATIONS':
        draft['objectives'].append(objective('related', subjects=[reference('matched') | {
            'source_role':'SOURCE_IP', 'relationship_role':'SOURCE_IP'}]))
    q = run(draft, original.request)
    planned = RetrievalPlanner().plan(q)
    assert planned.status == 'READY', (q.reason, planned.reason)
    matched = next(s for s in planned.plan.steps if s.input_bindings and s.input_bindings[0].result_type == 'CORRELATIONS')
    assert matched.input_bindings[0].argument == 'record_id'
    if tail == 'OBSERVATIONS':
        binding, = planned.plan.steps[-1].input_bindings
        assert binding.upstream_step_id == matched.step_id
        assert binding.result_type == 'OBSERVATIONS'
        assert binding.source_role == 'SOURCE_IP'
        assert binding.argument == 'entity_id'


@pytest.mark.parametrize('output', ['EXISTS', 'EVIDENCE_DETAILS'])
def test_nonreferenceable_output(output):
    # EVIDENCE_DETAILS itself needs a valid event seed.
    first = objective('seed')
    parent = objective('parent', expected=output, subjects=[reference('seed')] if output == 'EVIDENCE_DETAILS' else [])
    q = run(ready(first, parent, objective('child', subjects=[reference('parent')])), request())
    assert q.status != 'READY'


@pytest.fixture(autouse=True)
def trace_evidence_conflict(monkeypatch):
    """Report the exact conflicting rows without changing production behavior."""
    import sys
    from pprint import pformat
    from soc_graphrag.modules.graph_retrieval.assembler import EvidenceAssembler
    original = EvidenceAssembler.add

    def traced(self, bundle, step_id, **kwargs):
        previous = sys.gettrace()
        def trace(frame, event, arg):
            if frame.f_code is original.__code__ and event == "exception":
                exc_type, exc, _ = arg
                if exc_type.__name__ == "EvidenceConflict":
                    loc = frame.f_locals
                    print("\n=== EVIDENCE CONFLICT ===")
                    print("step:", step_id, "kind:", loc.get("kind"), "key:", loc.get("key"))
                    old, new = loc.get("existing"), loc.get("row")
                    if isinstance(old, dict) and isinstance(new, dict):
                        for key in sorted(old.keys() | new.keys()):
                            if key not in old or key not in new or old[key] != new[key]:
                                print("field:", key)
                                print("existing:", pformat(old[key]) if key in old else "<MISSING>")
                                print("incoming:", pformat(new[key]) if key in new else "<MISSING>")
                    else:
                        print("existing:", pformat(old), "incoming:", pformat(new))
                    print("=== END CONFLICT ===")
            return trace if frame.f_code is original.__code__ else None
        sys.settrace(trace)
        try:
            return original(self, bundle, step_id, **kwargs)
        finally:
            sys.settrace(previous)

    monkeypatch.setattr(EvidenceAssembler, "add", traced)
