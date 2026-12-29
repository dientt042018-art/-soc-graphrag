"""Verify the evidence bundle contract on the existing accepted DS.02 target."""
import argparse
import base64
import json
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.graphrag.graph_retrieval import evidence as r
from soc_graphrag.modules.graphrag.graph_retrieval.graph import GraphQueryService
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.runtime_sync_v21 import RuntimeSyncService
from soc_graphrag.modules.source_registry.scope import load_scope_plan

BASELINE_SHA256 = '735ef1c5bd7f0b8db2cd0fe31b77cac422cae1fc59a3e4f03698737ee2d6748d'
POLICY_SHA256 = 'e44339243b16d178f3dea9f6ebf74d3183cb6e1d99000870599e263a19f528c4'
TABLES = ('raw_records', 'raw_delivery_receipts', 'raw_quarantine', 'raw_processing_state',
          'normalized_events', 'normalized_event_raw_refs', 'graph_sync_jobs',
          'graph_sync_job_items', 'graph_projection_state')


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def state(db):
    with db.read_only() as conn:
        return {table: sha256(repr(sorted(map(repr, conn.execute('SELECT * FROM '+table)))).encode()).hexdigest()
                for table in TABLES}


def pages(service, req, key, id_key, expected_max):
    rows = {}
    while True:
        bundle = service.retrieve(req)
        require(bundle.status in ('FOUND', 'PARTIAL', 'EMPTY'), f'{bundle.operation}: {bundle.metadata["reason"]}')
        require(json.loads(bundle.to_json())['version'] == r.VERSION, 'Bundle not JSON serializable')
        for row in bundle.data[key]:
            key_id = row['props'][id_key]
            require(key_id not in rows, 'Duplicate across pages')
            rows[key_id] = row
        require(len(rows) <= expected_max, 'Unexpected membership')
        next_offset = bundle.metadata['next_offset']
        if next_offset is None:
            require(bundle.status != 'PARTIAL' and bundle.metadata['page_exhausted'], 'Missing continuation')
            return rows
        require(bundle.status == 'PARTIAL' and next_offset == req.offset + req.limit, 'Invalid continuation')
        req = replace(req, offset=next_offset)


def verify(runtime, baseline, environment_id):
    db = runtime.state.database
    tid = UUID(baseline['target_id'])
    expected = baseline['graph']
    record_ids = baseline['record_ids']
    ids = set(record_ids.values())
    require(len(ids) == len(record_ids) == len(expected['fingerprints']), 'Invalid baseline membership')
    before = state(db)
    audit = runtime.verify_target(tid)
    require(audit.confirmed == audit.present == len(ids) and audit.pending == 0 and not audit.findings,
            'Target audit failed')
    svc = r.EvidenceRetrievalService(GraphQueryService(runtime, tid, environment_id))
    events = pages(svc, r.FindEvents(limit=17), 'events', 'record_id', len(ids))
    require(set(events) == ids and {rid: x['props']['projection_fingerprint'] for rid, x in events.items()} ==
            expected['fingerprints'], 'Event membership/fingerprint mismatch')
    entity_ids, edge_ids, raw_ids = set(), set(), set()
    adjacency = defaultdict(set)
    validation = Counter()
    for rid in sorted(ids):
        bundle = svc.retrieve(r.InspectEvidence(rid, raw_ordinal=0))
        require(bundle.status == 'FOUND' and bundle.metadata['complete'], f'Inspect {rid}: {bundle.metadata["reason"]}')
        require(len(bundle.data['events']) == 1 and bundle.data['events'][0] == events[rid], 'Detail mismatch')
        pin = bundle.provenance[rid]
        normal, raw = bundle.data['normalized'], bundle.data['raw']
        require(sha256(normal['payload_json'].encode()).hexdigest() == pin['payload_sha256'], 'Normalized digest mismatch')
        require(len(pin['raw_references']) == 1 and pin['raw_references'][0]['raw_record_id'] == raw['raw_record_id'],
                'Raw reference mismatch')
        require(raw['payload_sha256'] == pin['raw_references'][0]['payload_sha256'] ==
                sha256(base64.b64decode(raw['payload'], validate=True)).hexdigest(), 'Raw digest mismatch')
        raw_ids.add(raw['raw_record_id'])
        validation[normal['validation_status']] += 1
        for node in bundle.data['entities']:
            entity_ids.add(node['props']['entity_id'])
        for edge in bundle.data['relationships']:
            require(edge['record_id'] == rid, 'Relationship endpoint mismatch')
            edge_ids.add(edge['props']['rel_id'])
            adjacency[edge['entity_id']].add(rid)
    require(len(raw_ids) == len(ids) and dict(validation) == baseline['validation_statuses'], 'Archive coverage mismatch')
    require(entity_ids == set(expected['entity_ids']) and edge_ids == set(expected['relationship_ids']), 'Graph IDs mismatch')
    found_entities = set()
    for kind in ('IPAddress', 'Account', 'Device', 'Domain', 'URL'):
        found_entities.update(pages(svc, r.FindEntities(kind, limit=7), 'entities', 'entity_id', len(entity_ids)))
    require(found_entities == entity_ids, 'Entity search mismatch')
    for eid, linked in adjacency.items():
        found = pages(svc, r.ExpandEntity(eid, limit=7), 'events', 'record_id', len(ids))
        require(set(found) == linked, 'Expansion mismatch')
    agg = svc.retrieve(r.AggregateEvents(group_by='class_uid'))
    require(agg.status == 'FOUND' and agg.data['aggregate']['count'] == len(ids) and agg.metadata['complete'], 'Aggregate failed')
    require({g['value']: g['count'] for g in agg.data['aggregate']['groups']} ==
            dict(Counter(row['props']['class_uid'] for row in events.values())), 'Aggregate groups differ')
    seed_counts, match_counts = {}, {}
    for rule, kind in [('EC.01', 'alert'), ('EC.02', 'dns'), ('EC.03-O', 'ssh_login_accepted')]:
        seeds = [rid for rid, row in events.items() if row['props']['source_event_type'] == kind]
        pairs = set()
        for seed in seeds:
            bundle = svc.retrieve(r.CorrelateEvent(seed, rule))
            require(bundle.status in ('FOUND', 'EMPTY', 'PARTIAL', 'UNAVAILABLE') and
                    bundle.metadata.get('correlation_status') in ('MATCHES', 'NO_MATCH_IN_RETRIEVED_CANDIDATES', 'INSUFFICIENT_SEED'),
                    'Unexpected correlation response')
            for match in bundle.data['correlations']:
                require(match['physical_edge'] is False and match['seed_record_id'] == seed and match['rule'] == rule and
                        match['outcome'] == ('OBSERVATION_CANDIDATE' if rule == 'EC.03-O' else 'IDENTIFIER_MATCH_MS'),
                        'Correlation semantics changed')
                pairs.add((seed, match['matched_record_id']))
        wanted = {(record_ids[a], record_ids[b]) for a, b in expected['matches'][rule]}
        require(pairs == wanted and len(seeds) == expected['seed_counts'][rule], 'Correlation baseline differs')
        seed_counts[rule], match_counts[rule] = len(seeds), len(pairs)
    seed = min(ids)
    require(svc.retrieve(r.GetEvent(seed)).status == 'FOUND', 'GetEvent failed')
    for rule in expected['strict_blocked']:
        blocked = svc.retrieve(r.CorrelateEvent(seed, rule))
        require(blocked.status == 'UNAVAILABLE' and blocked.metadata['correlation_status'] == 'BLOCKED', 'Strict rule no longer blocked')
    require(svc.retrieve(r.AggregateEvents(max_events=1)).status == 'UNAVAILABLE', 'Budget not enforced')
    require(svc.retrieve(r.ExpandEntity('f'*64)).status == 'UNAVAILABLE', 'Missing seed misclassified')
    after = runtime.verify_target(tid)
    require(asdict(after) == asdict(audit) and state(db) == before, 'Read-only acceptance changed state')
    return {'status': 'PASS', 'mode': 'read-only', 'bundle_version': r.VERSION,
            'events_verified': len(events), 'raw_records_verified': len(raw_ids), 'entities_verified': len(entity_ids),
            'relationships_verified': len(edge_ids), 'validation_statuses': dict(validation), 'seed_counts': seed_counts,
            'match_counts': match_counts, 'strict_blocked': expected['strict_blocked'], 'target_audit': asdict(after),
            'durable_state_preserved': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expect-database', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--replay-plan', type=Path, required=True)
    parser.add_argument('--replay-dataset', type=Path, required=True)
    args = parser.parse_args()
    raw = args.baseline.read_bytes()
    require(sha256(raw).hexdigest() == BASELINE_SHA256, 'Use exact accepted D report')
    baseline = json.loads(raw)
    require(baseline['status'] == 'PASS_VERIFY' and len(baseline['record_ids']) == 266, 'D baseline not accepted')
    settings = Settings()
    require(settings.sqlite_database == args.expect_database.resolve(), 'Configured SQLite path differs')
    plan = load_scope_plan(args.replay_plan)
    engine = GraphMappingEngine(PROJECT_ROOT / 'resources/graph_mappings', PROJECT_ROOT / 'resources/ocsf/ocsf-1.7.0.compiled.json')
    with open_driver(settings) as driver:
        runtime = RuntimeSyncService(SQLiteDatabase(settings.sqlite_database), driver, 'neo4j', baseline['database_id'],
                                     engine, replay_plan=plan, replay_dataset=args.replay_dataset)
        require(runtime.artifacts.reference.sha256 == POLICY_SHA256, 'Runtime policy differs from accepted D target')
        result = verify(runtime, baseline, plan.environment_id)
    print(json.dumps(result | {'baseline_sha256': BASELINE_SHA256, 'runtime_policy_sha256': POLICY_SHA256}, indent=2, default=str))


if __name__ == '__main__':
    main()
