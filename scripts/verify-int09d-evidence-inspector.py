"""Read-only traceability acceptance against the exact KG.INT.01D DS.02 baseline."""

import argparse
import base64
import json
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.graphrag.graph_retrieval.graph import GraphQueryService
from soc_graphrag.modules.graphrag.graph_retrieval.inspector import (
    TRACE_VERSION,
    EvidenceInspector,
)
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.runtime_sync_v21 import RuntimeSyncService
from soc_graphrag.modules.source_registry.scope import load_scope_plan

BASELINE_SHA256 = '735ef1c5bd7f0b8db2cd0fe31b77cac422cae1fc59a3e4f03698737ee2d6748d'
POLICY_SHA256 = 'e44339243b16d178f3dea9f6ebf74d3183cb6e1d99000870599e263a19f528c4'


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def archive_digest(db):
    # Full logical database state, including schema, registry, receipts and ACKs.
    # For the small acceptance baseline only, never part of an inspector request.
    digest = sha256()
    with db.read_only() as conn:
        for sql in conn.iterdump():
            digest.update(sql.encode('utf-8'))
            digest.update(b'\n')
    return digest.hexdigest()


def verify(runtime, baseline, environment_id):
    db = runtime.state.database
    target_id = UUID(baseline['target_id'])
    expected = baseline['graph']
    records = baseline['record_ids']
    ids = set(records.values())
    require(len(ids) == len(records) == len(expected['fingerprints']), 'Invalid baseline membership')
    require(set(expected['fingerprints']) == ids and ids, 'Invalid fingerprint membership')
    before = archive_digest(db)
    audit = runtime.verify_target(target_id)
    require(audit.confirmed == audit.present == len(ids) and audit.pending == 0 and not audit.findings,
            'Target audit failed before inspection')
    inspector = EvidenceInspector(GraphQueryService(runtime, target_id, environment_id))
    raw_ids, entity_ids, edge_ids, lineage_hashes = set(), set(), set(), set()
    validation, scope_status = Counter(), Counter()
    for dataset_id, rid in sorted(records.items()):
        bundle = inspector.inspect(rid, raw_ordinal=0)
        require(bundle.status == 'FOUND' and bundle.metadata['complete'],
                f'Inspector {rid}: {bundle.metadata["reason"]}')
        trace = bundle.data['traceability']
        require(trace['version'] == TRACE_VERSION and trace['status'] == 'VERIFIED'
                and trace['record_id'] == rid and len(trace['checks']) == 7 and all(trace['checks'].values()),
                'Incomplete trace checks')
        props = bundle.data['events'][0]['props']
        pin = bundle.provenance[rid]
        normal, raw = bundle.data['normalized'], bundle.data['raw']
        require(props['record_id'] == rid and len(bundle.data['events']) == 1
                and props['projection_fingerprint'] == trace['projection_fingerprint'] == expected['fingerprints'][rid]
                and props['normalized_lineage_sha256'] == trace['normalized_lineage_sha256']
                == pin['normalized_lineage_sha256'], 'Graph or lineage fingerprint differs')
        lineage_hashes.add(trace['normalized_lineage_sha256'])
        require(sha256(normal['payload_json'].encode('utf-8')).hexdigest() == normal['payload_sha256']
                == pin['payload_sha256'], 'Normalized digest differs')
        require(trace['validation']['report_sha256'] == normal['validation_report_sha256']
                and trace['validation']['status'] == normal['validation_status'], 'Validation proof differs')
        refs = trace['raw_references']
        # Accepted DS.02 development dataset has one original raw reference/Event.
        require(len(refs) == len(normal['raw_references']) == 1 and refs[0]['ordinal'] == 0,
                'Unexpected DS.02 raw reference membership')
        ref = refs[0]
        require(trace['scope']['status'] == 'VERIFIED_REPLAY_SCOPE'
                and trace['scope']['provenance_sha256'] == runtime.replay_plan.provenance_sha256
                and dataset_id in ref['dataset_record_ids'], 'Replay scope/dataset provenance differs')
        require(len(ref['source_snapshot_sha256']) == 64 and ref['raw_record_id'] == raw['raw_record_id']
                and ref['binding_id'] == raw['binding_id'] and raw['source_id'] == pin['source_id'],
                'Raw origin differs')
        original = base64.b64decode(raw['payload'], validate=True)
        require(len(original) == raw['payload_size_bytes']
                and sha256(original).hexdigest() == raw['payload_sha256'] == ref['payload_sha256'],
                'Raw byte proof differs')
        raw_ids.add(raw['raw_record_id'])
        validation[normal['validation_status']] += 1
        scope_status[trace['scope']['status']] += 1
        require(not trace['normalization_reexecuted'] and not trace['toolkit_reexecuted']
                and not trace['raw_field_lineage_proven'] and not trace['authenticity_proven']
                and not trace['causal_proof'] and not bundle.metadata['session_snapshot'],
                'Traceability overclaims its guarantee')
        for node in bundle.data['entities']:
            entity_ids.add(node['props']['entity_id'])
        for edge in bundle.data['relationships']:
            require(edge['record_id'] == rid, 'Relationship record differs')
            edge_ids.add(edge['props']['rel_id'])
    require(len(raw_ids) == len(lineage_hashes) == len(ids)
            and dict(validation) == baseline['validation_statuses'], 'Raw/lineage/validation coverage differs')
    require(entity_ids == set(expected['entity_ids']) and edge_ids == set(expected['relationship_ids']),
            'Graph relationship/entity coverage differs')
    example = min(ids)
    summary = inspector.inspect(example)
    require(summary.status == 'FOUND' and summary.data['raw'] is None
            and summary.data['traceability']['status'] == 'VERIFIED', 'Default inspector exposed raw bytes')
    missing = inspector.inspect(example, raw_ordinal=1)
    require(missing.status == 'UNAVAILABLE' and not missing.metadata['complete']
            and missing.data['raw'] is None, 'Missing raw ordinal reported as complete')
    end = runtime.verify_target(target_id)
    require(asdict(end) == asdict(audit) and archive_digest(db) == before,
            'Read-only acceptance changed database or graph state')
    return {
        'status': 'PASS', 'mode': 'read-only', 'trace_version': TRACE_VERSION,
        'events_verified': len(ids), 'lineage_hashes_recomputed': len(lineage_hashes),
        'raw_records_verified': len(raw_ids), 'entities_verified': len(entity_ids),
        'relationships_verified': len(edge_ids), 'validation_statuses': dict(validation),
        'scope_statuses': dict(scope_status), 'target_audit': asdict(end),
        'durable_state_preserved': True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expect-database', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--replay-plan', type=Path, required=True)
    parser.add_argument('--replay-dataset', type=Path, required=True)
    parser.add_argument('--record-id', help='Inspect one Event instead of running full acceptance')
    parser.add_argument('--raw-ordinal', type=int, help='Include one original raw payload (Base64)')
    args = parser.parse_args()
    if args.raw_ordinal is not None and args.record_id is None:
        parser.error('--raw-ordinal requires --record-id')
    raw = args.baseline.read_bytes()
    require(sha256(raw).hexdigest() == BASELINE_SHA256, 'Use exact accepted KG.INT.01D graph report')
    baseline = json.loads(raw)
    require(baseline['status'] == 'PASS_VERIFY' and len(baseline['record_ids']) == 266,
            'KG.INT.01D baseline not accepted')
    settings = Settings()
    require(settings.sqlite_database == args.expect_database.resolve(), 'Configured SQLite path differs')
    plan = load_scope_plan(args.replay_plan)
    engine = GraphMappingEngine(PROJECT_ROOT / 'resources/graph_mappings',
                                PROJECT_ROOT / 'resources/ocsf/ocsf-1.7.0.compiled.json')
    with open_driver(settings) as driver:
        runtime = RuntimeSyncService(SQLiteDatabase(settings.sqlite_database), driver, 'neo4j',
                                     baseline['database_id'], engine,
                                     replay_plan=plan, replay_dataset=args.replay_dataset)
        require(runtime.artifacts.reference.sha256 == POLICY_SHA256, 'Runtime policy differs from accepted target')
        if args.record_id is not None:
            inspector = EvidenceInspector(GraphQueryService(runtime, UUID(baseline['target_id']), plan.environment_id))
            bundle = inspector.inspect(args.record_id, raw_ordinal=args.raw_ordinal)
            print(bundle.to_json())
            return 0 if bundle.status == 'FOUND' else 1
        result = verify(runtime, baseline, plan.environment_id)
    print(json.dumps(result | {'baseline_sha256': BASELINE_SHA256, 'runtime_policy_sha256': POLICY_SHA256},
                     indent=2, default=str))


if __name__ == '__main__':
    raise SystemExit(main())
