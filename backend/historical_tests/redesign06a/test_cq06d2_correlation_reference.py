"""CQ.06D.2: existing oracle corpus and isolated verified-evidence extraction."""
import pytest
from test_int10b_retrieval_planning import cases, query
from test_int10a_query_understanding import objective, reference, run
from soc_graphrag.modules.graph_retrieval import RetrievalPlanner, RetrievalPlan
from soc_graphrag.modules.graph_retrieval.assembler import EvidenceAssembler
from soc_graphrag.modules.graph_retrieval.models import EvidenceRef, InputBinding
from soc_graphrag.modules.graph_retrieval.retrieval import GetEvent, InspectEvidence
from pydantic import ValidationError

@pytest.mark.parametrize('output,tool', [('EVENTS', GetEvent), ('OBSERVATIONS', GetEvent), ('EVIDENCE_DETAILS', InspectEvidence)])
def test_matched_binding(cases, output, tool):
    case = cases['U07']
    original = query(case)
    draft = case.oracle.model_dump(mode='json', exclude_none=True)
    parent = next(o for o in draft['objectives'] if o['expected_output'] == 'CORRELATIONS')
    draft['objectives'].append(objective('matched', expected=output, subjects=[reference(parent['objective_id'])]))
    result = run(draft, original.request)
    planned = RetrievalPlanner().plan(result)
    assert planned.status == 'READY', (result.reason, planned.reason)
    step = planned.plan.steps[-1]
    assert step.request_type is tool
    binding, = step.input_bindings
    assert binding.result_type == 'CORRELATIONS'
    assert binding.argument == 'record_id'
    assert binding.result_field == 'data.correlations[].matched_record_id'
    assert RetrievalPlan.model_validate_json(planned.plan.model_dump_json()) == planned.plan

@pytest.mark.parametrize('override', [{'source_role':'SOURCE_IP'}, {'argument':'entity_id'}, {'result_field':'data.events[].props.record_id'}])
def test_invalid_binding(override):
    data = dict(upstream_step_id='corr', result_type='CORRELATIONS', argument='record_id', result_field='data.correlations[].matched_record_id')
    with pytest.raises(ValidationError):
        InputBinding.model_validate(data | override)

def test_matched_only_dedup_and_isolation():
    assembler = EvidenceAssembler()
    store = assembler._store
    for key in ('seed1','seed2','match','other'):
        store.events[key] = {'props': {'record_id':key}}
    for key, seed, match in [('r1','seed1','match'), ('r2','seed2','match'), ('r3','seed1','other')]:
        store.correlations[key] = {'seed_record_id':seed,'matched_record_id':match}
    refs = [EvidenceRef(kind='events',key=k) for k in ('seed1','seed2','match','other')]
    selected = refs + [EvidenceRef(kind='correlations',key=k) for k in ('r1','r2')]
    assert assembler.correlation_event_seeds(selected) == [{'record_id':'match'}]
    assert assembler.correlation_event_seeds(refs) == []
    assert assembler.correlation_event_seeds(selected[4:]) == []
