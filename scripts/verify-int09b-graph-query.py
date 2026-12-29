"""Read-only live verification of INT.09B against the accepted KG.INT.01D graph."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.graphrag.graph_retrieval.graph import (
    EventFilter,
    GraphQueryLimit,
    GraphQueryService,
)
from soc_graphrag.modules.knowledge_graph import schema_v21 as s
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.runtime_sync_v21 import RuntimeSyncService
from soc_graphrag.modules.source_registry.scope import load_scope_plan

BASELINE_SHA256 = '735ef1c5bd7f0b8db2cd0fe31b77cac422cae1fc59a3e4f03698737ee2d6748d'
POLICY_SHA256 = 'e44339243b16d178f3dea9f6ebf74d3183cb6e1d99000870599e263a19f528c4'
TABLES = ('raw_records', 'raw_delivery_receipts', 'raw_quarantine', 'raw_processing_state',
          'normalized_events', 'normalized_event_raw_refs', 'graph_sync_jobs',
          'graph_sync_job_items', 'graph_projection_state')


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def durable_state(db):
    with db.read_only() as conn:
        return {table: sha256(repr(sorted(map(repr, conn.execute(f'SELECT * FROM {table}')))).encode()).hexdigest()
                for table in TABLES}


def all_pages(method, *args, max_rows=266, **kwargs):
    rows = []
    offset = 0
    while True:
        page = method(*args, **kwargs, limit=50, offset=offset)
        rows.extend(page['items'])
        require(len(rows) <= max_rows, 'Unexpected graph membership or pagination overflow')
        if not page['truncated']:
            require(page['next_offset'] is None, 'Invalid final page')
            return rows
        require(page['next_offset'] == offset + 50 and len(page['items']) == 50, 'Invalid continuation')
        offset = page['next_offset']


def ids(rows):
    values = {row['props']['record_id'] for row in rows}
    require(len(values) == len(rows), 'Duplicate Event in paginated result')
    return values


def groups(result):
    require(result['complete'] is True and result['coverage'] == 'MATCHING_PROJECTED_EVENTS', 'Incomplete aggregate')
    values = {row['value']: row['count'] for row in result['groups']}
    require(len(values) == len(result['groups']) and sum(values.values()) == result['count'], 'Invalid aggregate groups')
    return values


def verify(service, baseline, environment_id):
    target_id = UUID(baseline['target_id'])
    db = service.state.database
    expected = baseline['graph']
    expected_ids = set(baseline['record_ids'].values())
    count = len(expected_ids)
    require(count > 1 and count == len(baseline['record_ids']) and expected_ids == set(expected['fingerprints']), 'D membership differs')
    before = durable_state(db)
    audit = service.verify_target(target_id)
    require(audit.confirmed == audit.present == count and audit.pending == 0 and not audit.findings, 'Target audit failed')
    q = GraphQueryService(service, target_id, environment_id)
    rows = all_pages(q.events, max_rows=count)
    require(ids(rows) == expected_ids, 'Event membership mismatch')
    props = {row['props']['record_id']: row['props'] for row in rows}
    require({rid: row['projection_fingerprint'] for rid, row in props.items()} == expected['fingerprints'], 'Fingerprint mismatch')
    # Independent class/source/type distribution from the normalized archive.
    with db.read_only() as conn:
        archived = conn.execute("SELECT event_id,class_uid,source_id,json_extract(mapping_ref_json,'$.mapping_id') FROM normalized_events WHERE environment_id=? AND graph_eligible=1",
                                (str(environment_id),)).fetchall()
    require({row[0] for row in archived} == expected_ids and len(archived) == count, 'SQLite membership mismatch')
    counts = {'class_uid': Counter(row[1] for row in archived),
              'source_id': Counter(row[2] for row in archived),
              'source_event_type': Counter(s.SOURCE_TYPES[row[3]][1] for row in archived)}
    require(q.aggregate_events()['count'] == count, 'Total count mismatch')
    observed = {}
    for key, value in counts.items():
        observed[key] = groups(q.aggregate_events(group_by=key))
        require(observed[key] == dict(value), f'Aggregate mismatch: {key}')
    for cls, class_count in counts['class_uid'].items():
        require(q.aggregate_events(filters=EventFilter(class_uid=cls))['count'] == class_count, 'Filtered class count mismatch')
    # Compare expansion with independently read full per-Event edge details,
    # whose exact rel/entity IDs were accepted by D and fingerprint-checked here.
    adjacency = defaultdict(set)
    roles = defaultdict(set)
    edge_ids = set()
    for rid in sorted(expected_ids):
        detail = q.event(rid)
        require(detail is not None and detail['event']['props']['projection_fingerprint'] == expected['fingerprints'][rid], 'Detail mismatch')
        for edge in detail['relationships']:
            eid = edge['entity_props']['entity_id']
            adjacency[eid].add(rid)
            roles[(eid, edge['type'])].add(rid)
            edge_ids.add(edge['props']['rel_id'])
    require(set(adjacency) == set(expected['entity_ids']) and edge_ids == set(expected['relationship_ids']), 'Graph edge/Entity IDs mismatch')
    for eid, linked in adjacency.items():
        require(ids(all_pages(q.expand_entity, eid, max_rows=count)) == linked, 'Unfiltered expansion mismatch')
        # At least one actual role and combined class/source/time filter for each Entity.
        role = min(r for e, r in roles if e == eid)
        relevant = roles[(eid, role)]
        sample = props[min(relevant)]
        filters = EventFilter(class_uid=sample['class_uid'], source_id=sample['source_id'],
                              start_ms=sample.get('record_time_ms'), end_ms=sample.get('record_time_ms'))
        wanted = {rid for rid in relevant if props[rid]['class_uid'] == filters.class_uid and
                  props[rid]['source_id'] == filters.source_id and
                  (filters.start_ms is None or props[rid].get('record_time_ms') == filters.start_ms)}
        require(ids(all_pages(q.expand_entity, eid, filters=filters, role=role, max_rows=count)) == wanted, 'Filtered expansion mismatch')
    # High-degree Entity aggregation and real pagination exercise.
    hub = max(adjacency, key=lambda eid: (len(adjacency[eid]), eid))
    require(q.aggregate_events(entity_id=hub)['count'] == len(adjacency[hub]), 'Distinct Entity aggregate mismatch')
    require(groups(q.aggregate_events(entity_id=hub, group_by='class_uid')) == dict(Counter(props[rid]['class_uid'] for rid in adjacency[hub])), 'Entity groups mismatch')
    try:
        q.aggregate_events(max_events=1)
    except GraphQueryLimit:
        pass
    else:
        raise RuntimeError('Aggregate limit not enforced')
    after = service.verify_target(target_id)
    require(asdict(after) == asdict(audit) and durable_state(db) == before, 'Read-only verification state changed')
    return {'status': 'PASS', 'mode': 'read-only', 'target_id': str(target_id), 'environment_id': str(environment_id),
            'events_verified': len(props), 'entities_verified': len(adjacency), 'relationships_verified': len(edge_ids),
            'aggregate_groups': observed, 'filtered_expansions_verified': len(adjacency),
            'hub_distinct_event_count': len(adjacency[hub]), 'aggregate_budget_rejected': True,
            'durable_state_preserved': True, 'target_audit': asdict(after)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expect-database', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--replay-plan', type=Path, required=True)
    parser.add_argument('--replay-dataset', type=Path, required=True)
    args = parser.parse_args()
    raw = args.baseline.read_bytes()
    require(sha256(raw).hexdigest() == BASELINE_SHA256, 'Use exact accepted KG.INT.01D final graph report')
    baseline = json.loads(raw)
    require(baseline['status'] == 'PASS_VERIFY' and len(baseline['record_ids']) == 266, 'D baseline not accepted')
    settings = Settings()
    require(settings.sqlite_database == args.expect_database.resolve(), 'Configured SQLite path differs')
    plan = load_scope_plan(args.replay_plan)
    engine = GraphMappingEngine(PROJECT_ROOT / 'resources/graph_mappings', PROJECT_ROOT / 'resources/ocsf/ocsf-1.7.0.compiled.json')
    with open_driver(settings) as driver:
        service = RuntimeSyncService(SQLiteDatabase(settings.sqlite_database), driver, 'neo4j', baseline['database_id'], engine,
                                     replay_plan=plan, replay_dataset=args.replay_dataset)
        require(service.artifacts.reference.sha256 == POLICY_SHA256, 'Runtime policy differs from accepted D target')
        result = verify(service, baseline, plan.environment_id)
    print(json.dumps(result | {'baseline_sha256': BASELINE_SHA256, 'runtime_policy_sha256': POLICY_SHA256}, indent=2, default=str))


if __name__ == '__main__':
    main()
