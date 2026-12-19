"""KG.INT.01D: explicit DS.02 HTTP replay and read-only main-store acceptance.

Uses existing app, broker, worker, SQLite and runtime graph CLI. Never resets a
store, inserts raw/normalized records directly, or writes a second graph.
"""
import argparse
import base64
import json
import os
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.kafka import KafkaAdmin, KafkaConsumer
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import (
    TimeContext,
    validate_external_message,
)
from soc_graphrag.modules.knowledge_graph import projection_v21 as p
from soc_graphrag.modules.knowledge_graph import schema_v21 as s
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.runtime_retrieval_v21 import (
    RuntimeEvidenceReader,
)
from soc_graphrag.modules.knowledge_graph.runtime_sync_v21 import RuntimeSyncService
from soc_graphrag.modules.normalized_storage.runtime_scope import RuntimeScopeReader
from soc_graphrag.modules.raw_ingestion.models import (
    KafkaCoordinates,
    KafkaStreamIdentity,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.scope import (
    load_scope_plan,
    scope_metadata,
    verify_dataset,
)
from soc_graphrag.modules.source_registry.service import SourceRegistryService
from soc_graphrag.worker.graph_sync_worker import run_graph_sync_worker

PLAN = PROJECT_ROOT / 'resources/source_registry/development-ds02-scopes.json'
DB = PROJECT_ROOT / 'data/metadata/soc-graphrag.sqlite3'
COUNT = 266
SEEDS = {'suricata/alert': 'EC.01', 'suricata/dns': 'EC.02', 'openssh/login_success': 'EC.03-O'}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def lines(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]


def load_messages(plan, dataset, ssh_pack):
    verify_dataset(plan, dataset)
    root = Path(dataset).resolve()
    clocks = {}
    for row in lines(ssh_pack):
        if row.get('time_context'):
            digest = sha256(base64.b64decode(row['payload'], validate=True)).hexdigest()
            require(digest == row['provenance']['raw_sha256'], 'SSH pack digest mismatch')
            clock = TimeContext.model_validate(row['time_context'])
            require(digest not in clocks or clocks[digest] == clock, 'Conflicting SSH clocks')
            clocks[digest] = clock
    assignments = {(a.producer, a.host_partition): a for a in plan.assignments}
    result = []
    for row in lines(root / 'provenance.jsonl'):
        a = assignments[row['source'], row['host']]
        path = (root / row['file']).resolve()
        require(path.is_relative_to(root / 'raw'), 'Raw path escapes dataset')
        with path.open('rb') as f:
            f.seek(row['offset'])
            raw = f.read(row['bytes'])
        require(len(raw) == row['bytes'] and sha256(raw).hexdigest() == row['sha256'], 'Raw changed')
        ssh = row['source'] == 'openssh'
        clock = clocks.get(row['sha256']) if ssh else None
        require(not ssh or clock is not None, 'Missing original digest-bound SSH time context')
        # Stable logical ID across sender invocations. No ground truth used.
        message_id = 'kg-int01d-' + sha256((plan.provenance_sha256 + ':' + row['record_id']).encode()).hexdigest()
        msg = validate_external_message({
            'contract_version': '1.0', 'message_id': message_id,
            'external_source_id': a.external_source_id,
            'content_type': 'application/json' if row['source'] == 'suricata' else 'text/plain',
            'log_type_hint': 'ssh_login_accepted' if ssh else row['event_type'],
            'payload_encoding': 'base64', 'payload': base64.b64encode(raw).decode('ascii'),
            'time_context': clock.model_dump() if clock else None,
        })
        result.append((row, a, msg))
    require(len(result) == COUNT and len({m.message_id for _, _, m in result}) == COUNT, 'DS.02 membership mismatch')
    # Leave one real Flow for the incremental/recovery test (deterministic).
    last = next(i for i in range(len(result)-1, -1, -1) if result[i][0]['event_type'] == 'flow')
    result.append(result.pop(last))
    return result


def select_phase(messages, phase):
    return {'initial': messages[:-1], 'incremental': messages[-1:], 'duplicate': messages[:1]}[phase]


def broker_state(settings):
    identity = KafkaAdmin(settings).topic_identity(settings.kafka_raw_topic)
    consumer = KafkaConsumer(settings, managed_offsets=True)
    try:
        offsets = consumer.committed_offsets(settings.kafka_raw_topic, identity.partitions)
        bounds = {i: consumer.watermarks(settings.kafka_raw_topic, i) for i in sorted(identity.partitions)}
    finally:
        consumer.close()
    return {'cluster_id': identity.cluster_id, 'topic_incarnation': identity.topic_id,
            'topic': settings.kafka_raw_topic, 'group': settings.kafka_consumer_group_id,
            'partitions': {i: {'low': low, 'high': high, 'committed': offsets[i]} for i, (low, high) in bounds.items()}}


def database(settings):
    require(settings.sqlite_database == DB.resolve() and DB.is_file(), 'Expected existing project SQLite')
    require(settings.app_env == 'development', 'Development only')
    require(settings.kafka_bootstrap_servers == '127.0.0.1:9092' and settings.neo4j_uri == 'bolt://127.0.0.1:7687', 'Expected existing loopback Docker endpoints')
    require(settings.kafka_raw_topic == 'soc.raw.logs.v1' and settings.kafka_consumer_group_id == 'soc-raw-ingestion-v1', 'Unexpected project stream or group')
    db = SQLiteDatabase(DB.resolve())
    with db.read_only() as conn:
        require([x[0] for x in conn.execute('SELECT version FROM schema_migrations ORDER BY version')] == list(range(1, 11)), 'Expected migrations 1..10')
    return db


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError('Unexpected HTTP redirect; request not retried')


def send(settings, db, plan, messages, phase, output):
    require(settings.api_host == '127.0.0.1', 'Expected loopback API')
    require(output.parent.is_dir() and not output.exists(), 'New receipt ledger required')
    opener = build_opener(ProxyHandler({}), NoRedirect())
    url = f'http://127.0.0.1:{settings.api_port}'
    with opener.open(url + '/health/acquisition', timeout=10) as response:
        require(response.status == 200 and json.load(response)['status'] == 'ready', 'Gateway not ready')
    stream = broker_state(settings)
    before = {'initial': 0, 'incremental': 265, 'duplicate': 266}[phase]
    require(sum(v['high'] for v in stream['partitions'].values()) == before and
            all(v['low'] == 0 and (v['committed'] == v['high'] or
                v['high'] == 0 and v['committed'] is None) for v in stream['partitions'].values()),
            'Broker is not drained or contains unexpected history; inspect rather than reset')
    with db.read_only() as conn:
        require(all(conn.execute(f'SELECT count(*) FROM {t}').fetchone()[0] == before
                    for t in ('raw_records', 'raw_delivery_receipts', 'normalized_events')),
                'Unexpected archive membership; finish or reconcile the previous phase')
        require(conn.execute('SELECT count(*) FROM raw_quarantine').fetchone()[0] == 0, 'Quarantine must be investigated')
        require(conn.execute('SELECT count(*) FROM graph_projection_state').fetchone()[0] == before,
                'Finish graph synchronization before the next replay phase')
        if phase == 'initial':
            require(conn.execute('SELECT count(*) FROM graph_sync_jobs').fetchone()[0] == 0, 'Unexpected graph job history')
    registry = SourceRegistryService(db)
    issued = registry.issue_credential(plan.client_id, expires_at=datetime.now(UTC) + timedelta(hours=2))
    try:
        # All bindings must be verified before the first request.
        for a in plan.assignments:
            context = registry.authorize_ingestion(issued.api_key, a.external_source_id)
            require((context.environment_id, context.client_id, context.source_id, context.binding_id) == (plan.environment_id, plan.client_id, a.source_id, a.binding_id), 'Wrong registered binding')
            require(context.source_config.get('soc_identity_scope') == scope_metadata(plan, a), 'Provision scopes before sending')
        with RawRepository(db).read() as reader:
            existing = [reader.get_by_message(plan.client_id, m.message_id) for _, _, m in messages]
            require(all(x is not None for x in existing) if phase == 'duplicate' else all(x is None for x in existing), 'Unexpected existing message; do not replay blindly')
        with output.open('x', encoding='utf-8') as out:
            for row, _, message in messages:
                request = Request(url + '/api/v1/logs', data=message.model_dump_json().encode(), method='POST', headers={
                    'Authorization': 'Bearer ' + issued.api_key.get_secret_value(), 'Content-Type': 'application/json'})
                try:
                    with opener.open(request, timeout=max(30, settings.kafka_producer_caller_wait_timeout_s + 10)) as response:
                        reply = json.load(response)
                        require(response.status == 202 and reply['status'] == 'accepted' and reply['message_id'] == message.message_id, 'Unexpected HTTP acceptance')
                except (HTTPError, URLError, TimeoutError) as exc:
                    raise RuntimeError(f'Stopped at {message.message_id}; HTTP outcome not confirmed; inspect broker/receipts before retry ({type(exc).__name__})') from None
                delivery = reply['delivery']
                require(delivery['topic'] == stream['topic'] and type(delivery['partition']) is int and type(delivery['offset']) is int and delivery['partition'] in stream['partitions'] and delivery['offset'] >= 0, 'Unexpected delivery coordinates')
                entry = {'phase': phase, 'record_id': row['record_id'], 'message_id': message.message_id,
                         'sha256': row['sha256'], 'cluster_id': stream['cluster_id'], 'topic_incarnation': stream['topic_incarnation'], **delivery}
                out.write(json.dumps(entry) + '\n')
                out.flush()
                os.fsync(out.fileno())
        return {'phase': phase, 'http_accepted': len(messages), 'ledger': str(output)}
    finally:
        registry.revoke_credential(issued.credential.credential_id)


def verify_archive(db, plan, dataset, messages, ledgers, broker, count):
    expected = messages[:count]
    by_id = {m.message_id: (row, a, m) for row, a, m in expected}
    receipts = [entry for path in ledgers for entry in lines(path)]
    expected_phases = {'initial': {m.message_id for _, _, m in messages[:-1]},
                       'incremental': {messages[-1][2].message_id}, 'duplicate': {messages[0][2].message_id}}
    phases = Counter(x['phase'] for x in receipts)
    require(phases['initial'] == 265 and phases['incremental'] == int(count == COUNT) and
            phases['duplicate'] in ((0, 1) if count == COUNT else (0,)) and sum(phases.values()) == len(receipts) == count + phases['duplicate'], 'Receipt ledger phase count mismatch')
    require(all(x['phase'] in expected_phases and x['message_id'] in expected_phases[x['phase']] for x in receipts), 'Receipt phase membership mismatch')
    require({x['message_id'] for x in receipts} == set(by_id), 'Receipt coverage mismatch')
    coords_seen, outcomes = set(), Counter()
    records, ids, timings = {}, {}, Counter()
    scope_reader = RuntimeScopeReader(db, replay_plan=plan, replay_dataset=dataset)
    with db.read_only() as conn:
        require(conn.execute('PRAGMA integrity_check').fetchall() == [('ok',)] and not conn.execute('PRAGMA foreign_key_check').fetchall(), 'SQLite integrity failure')
        counts = {t: conn.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in ('raw_records', 'raw_delivery_receipts', 'raw_quarantine', 'normalized_events', 'normalized_event_raw_refs')}
        require(counts == {'raw_records': count, 'raw_delivery_receipts': len(receipts), 'raw_quarantine': 0, 'normalized_events': count, 'normalized_event_raw_refs': count}, f'Archive not drained or unexpected data: {counts}')
    with RawRepository(db).read() as reader:
        for entry in receipts:
            row, a, msg = by_id[entry['message_id']]
            require((entry['record_id'], entry['sha256']) == (row['record_id'], row['sha256']), 'Ledger identity mismatch')
            require((entry['cluster_id'], entry['topic_incarnation'], entry['topic']) == (broker['cluster_id'], broker['topic_incarnation'], broker['topic']), 'Kafka incarnation differs')
            coord = KafkaCoordinates(stream=KafkaStreamIdentity(cluster_id=entry['cluster_id'], topic_incarnation=entry['topic_incarnation']), topic=entry['topic'], partition=entry['partition'], offset=entry['offset'])
            key = (coord.partition, coord.offset)
            require(key not in coords_seen, 'Duplicate ledger coordinate')
            coords_seen.add(key)
            receipt = reader.get_receipt(coord)
            outcome = 'DUPLICATE' if entry['phase'] == 'duplicate' else 'ARCHIVED'
            require(receipt is not None and receipt.outcome.value == outcome and receipt.metadata is not None and receipt.metadata.message_id == msg.message_id and receipt.metadata.payload_sha256 == row['sha256'], 'HTTP delivery lacks matching archive receipt')
            raw = reader.get_by_message(plan.client_id, msg.message_id)
            require(raw is not None and raw.raw_record_id == receipt.raw_record_id and raw.raw_payload == msg.validated_payload.raw and raw.time_context == msg.time_context and raw.log_type_hint == msg.log_type_hint and raw.content_type == msg.content_type, 'Archived raw differs')
            require((raw.source.environment_id, raw.source.client_id, raw.source.source_id, raw.source.binding_id, raw.source.external_source_id) == (plan.environment_id, plan.client_id, a.source_id, a.binding_id, a.external_source_id) and raw.source.source_config.get('soc_identity_scope') == scope_metadata(plan, a), 'Archived source mismatch')
            state = reader.get_processing_state(raw.raw_record_id)
            require(state is not None and state.status == 'COMPLETED' and state.quality_decision == 'READY' and state.normalized_event_id is not None, f'Normalization not READY: {row["record_id"]}')
            event_id = str(state.normalized_event_id)
            item = scope_reader.read_graph_event(state.normalized_event_id, plan.environment_id)
            require(item is not None and item.scope.status == 'VERIFIED_REPLAY_SCOPE' and len(item.scope.evidence) == 1 and row['record_id'] in item.scope.evidence[0].dataset_record_ids and item.scope.evidence[0].raw_record_id == raw.raw_record_id, 'Scope/lineage mismatch')
            if event_id not in records:
                records[event_id] = item
                ids[row['record_id']] = event_id
                timings[item.handoff.event.validation_status] += 1
            outcomes[outcome] += 1
    require(len(records) == len(ids) == count and outcomes['ARCHIVED'] == count, 'Record membership mismatch')
    require(sum(v['high'] for v in broker['partitions'].values()) == len(receipts), 'Broker end offsets differ from ledger')
    for partition, bounds in broker['partitions'].items():
        offsets = sorted(off for part, off in coords_seen if part == partition)
        require(bounds['low'] == 0 and offsets == list(range(bounds['high'])) and (bounds['committed'] == bounds['high'] or bounds['high'] == 0 and bounds['committed'] is None), f'Kafka partition {partition} not drained or ledger has gaps')
    if count == COUNT:
        require(timings == {'VALID': 256, 'VALID_WITH_WARNINGS': 10}, 'Validation statuses differ from F')
    return records, ids, {'counts': counts, 'receipt_outcomes': dict(outcomes), 'validation_statuses': dict(timings), 'record_ids': ids, 'broker': broker}


def all_pages(method, maximum, **kwargs):
    result, offset = [], 0
    while True:
        page = method(limit=50, offset=offset, **kwargs)
        result.extend(page['items'])
        require(len(result) <= maximum, 'Unexpected query membership')
        if not page['truncated']:
            require(page['next_offset'] is None, 'Invalid final page')
            return result
        require(page['next_offset'] == offset + 50 and len(page['items']) == 50, 'Invalid pagination')
        offset += 50


def rekey_edges(edges, live_to_record, original_ids):
    return {s.relationship_id(original_ids[live_to_record[e['record_id']]], e['type'], e['props']['field_path'], e['entity_id']) for e in edges}


def durable_state(db):
    with db.read_only() as conn:
        return {name: p._hash(sorted(map(repr, conn.execute(f'SELECT * FROM {name}').fetchall())))
                for name in ('raw_records', 'raw_delivery_receipts', 'raw_processing_state',
                             'normalized_events', 'normalized_event_raw_refs', 'graph_sync_jobs',
                             'graph_sync_job_items', 'graph_projection_state')}


def graph_verify(service, target_id, plan, records, ids, messages, baseline, count):
    before = durable_state(service.state.database)
    audit = service.verify_target(target_id)
    require(audit.confirmed == audit.present == count and not audit.pending and not audit.findings, f'ACK/graph audit differs: {audit}')
    access = RuntimeEvidenceReader(service, target_id, plan.environment_id)
    expected, entities, edges, adjacency = {}, {}, {}, defaultdict(set)
    live_to_record = {v: k for k, v in ids.items()}
    for rid, item in records.items():
        prepared = service.projection.prepare_item(item)
        snapshot = prepared.snapshot
        expected[rid] = snapshot.events[0]
        for entity in snapshot.entities:
            eid = entity['props']['entity_id']
            require(eid not in entities or entities[eid] == entity, 'Conflicting expected Entity')
            entities[eid] = entity
        detail = access.event(rid)
        require(detail is not None and p._canonical(detail['event']) == p._canonical(snapshot.events[0]), 'Event readback mismatch')
        actual_edges = {r['props']['rel_id']: r for r in detail['relationships']}
        require(len(actual_edges) == len(snapshot.relationships), 'Relationship count mismatch')
        for e in snapshot.relationships:
            rel_id, eid = e['props']['rel_id'], e['entity_id']
            r = actual_edges[rel_id]
            require(r['type'] == e['type'] and p._canonical(r['props']) == p._canonical(e['props']) and p._canonical(r['entity_props']) == p._canonical(entities[eid]['props']) and set(r['entity_labels']) == set(entities[eid]['labels']), 'Relationship readback differs')
            edges[rel_id] = e
            adjacency[eid].add(rid)
    require({r['props']['record_id'] for r in all_pages(access.events, count)} == set(expected), 'Event list mismatch')
    for cls in sorted({v['props']['class_uid'] for v in expected.values()}):
        require({r['props']['record_id'] for r in all_pages(access.events, count, class_uid=cls)} == {k for k, v in expected.items() if v['props']['class_uid'] == cls}, 'Class filter mismatch')
    for kind in s.ENTITY_LABELS:
        require({r['props']['entity_id'] for r in all_pages(access.entities, len(entities), entity_type=kind)} == {k for k, v in entities.items() if v['props']['entity_type'] == kind}, 'Entity list mismatch')
    # Scoped time, observed values, source and role filters on real records.
    for source in {v['props']['source_id'] for v in expected.values()}:
        members = {k for k, v in expected.items() if v['props']['source_id'] == source}
        require({r['props']['record_id'] for r in all_pages(access.events, count, source_id=source)} == members, 'Source filter mismatch')
        sample = expected[min(members)]['props']
        for param, field in (('observed_ip', 'observed_ips'), ('observed_account', 'observed_account_labels')):
            if sample.get(field):
                value = sample[field][0]
                require({r['props']['record_id'] for r in all_pages(access.events, count, source_id=source, **{param: value})} == {k for k in members if value in expected[k]['props'].get(field, [])}, 'Observed-value filter mismatch')
        if 'record_time_ms' in sample:
            t = sample['record_time_ms']
            require({r['props']['record_id'] for r in all_pages(access.events, count, source_id=source, start_ms=t-2000, end_ms=t+2000)} == {k for k in members if t-2000 <= expected[k]['props'].get('record_time_ms', -(2**63)) <= t+2000}, 'Timeline filter mismatch')
    for eid, neighbors in adjacency.items():
        require({r['props']['record_id'] for r in all_pages(access.entity_events, count, entity_id=eid)} == neighbors, 'Traversal mismatch')
    for role in {e['type'] for e in edges.values()}:
        eid = next(e['entity_id'] for e in edges.values() if e['type'] == role)
        require({r['props']['record_id'] for r in all_pages(access.entity_events, count, entity_id=eid, role=role)} == {e['record_id'] for e in edges.values() if e['entity_id'] == eid and e['type'] == role}, 'Role traversal mismatch')
    fallback = sum(o.get('identity_status') == 'FALLBACK_ONLY' and 'extraction_status' in o for v in expected.values() for o in json.loads(v['props']['observations_json']))
    isolated = count - len({e['record_id'] for e in edges.values()})
    matches = defaultdict(set)
    candidates = Counter()
    seed_count = Counter()
    for row, _, _ in messages[:count]:
        rule = SEEDS.get(row['source'] + '/' + row['event_type'])
        if rule:
            rid = ids[row['record_id']]
            result = access.correlate(rid, rule)
            require(not result['truncated'], 'Truncated correlation')
            seed_count[rule] += 1
            candidates[rule] += result.get('evaluated_candidates', 0)
            for match in result['matches']:
                expected_outcome = 'OBSERVATION_CANDIDATE' if rule == 'EC.03-O' else 'IDENTIFIER_MATCH_MS'
                require(match['outcome'] == expected_outcome, 'Correlation semantics changed')
                matches[rule].add((row['record_id'], live_to_record[match['event']['props']['record_id']]))
    for rule in ('EC.03', 'EC.04', 'EC.05'):
        require(access.correlate(next(iter(ids.values())), rule)['status'] == 'BLOCKED', 'Strict rule became unblocked')
    with service.target.driver.session(database=service.target.database) as session:
        totals = session.execute_read(lambda tx: dict(tx.run('MATCH (n) RETURN count(n) AS nodes, count(CASE WHEN n:GraphSyncTarget THEN 1 END) AS markers').single()))
        rel_total = session.execute_read(lambda tx: tx.run('MATCH ()-[r]->() RETURN count(r) AS n').single()['n'])
    require(totals == {'nodes': count + len(entities) + 1, 'markers': 1} and rel_total == len(edges), 'Unexpected graph objects')
    if count == COUNT:
        require(set(ids) == set(baseline['event_ids']), 'Dataset record coverage differs from F')
        require(set(entities) == set(baseline['entity_ids']), 'Entity IDs differ from F')
        require(rekey_edges(edges.values(), live_to_record, baseline['event_ids']) == set(baseline['relationship_ids']), 'Rekeyed relationship IDs differ from F')
        require({k: set(map(tuple, v)) for k, v in baseline['live_match_sets'].items()} == dict(matches), 'Correlation differs from F')
        require((len(entities), len(edges), fallback, isolated) == (66, 437, 24, 9), 'DS.02 topology differs')
        require(dict(candidates) == baseline['live_candidate_counts'] and dict(seed_count) == baseline['live_seed_counts'], 'Seed/candidate counts differ from F')
    require(service.verify_target(target_id) == audit and durable_state(service.state.database) == before, 'Query changed durable state or graph audit')
    return {'audit': asdict(audit), 'read_only_state_preserved': True, 'nodes': totals['nodes'], 'entities': len(entities), 'relationships': len(edges),
            'fallback_occurrences': fallback, 'isolated_events': isolated,
            'fingerprints': {rid: e['props']['projection_fingerprint'] for rid, e in expected.items()},
            'entity_ids': sorted(entities), 'relationship_ids': sorted(edges), 'seed_counts': dict(seed_count),
            'candidate_counts': dict(candidates), 'matches': {k: sorted(v) for k, v in matches.items()},
            'strict_blocked': ['EC.03', 'EC.04', 'EC.05'], 'baseline_rekeyed': count == COUNT}


def fault_before_ack(service, target_id, job_id, records, ids, messages, previous):
    """Opt-in one-item fault test. No modification to pinned runtime source."""
    require(previous['status'] == 'PASS_VERIFY' and previous['target_id'] == str(target_id) and
            previous['database_id'] == service.target.database_id and len(previous['record_ids']) == 265,
            'Verified initial report is required')
    require(all(ids.get(k) == v for k, v in previous['record_ids'].items()), 'Prior Event IDs changed')
    record_id = ids[messages[-1][0]['record_id']]
    require(record_id not in previous['record_ids'].values(), 'Expected one genuinely new Event')
    audit = service.verify_target(target_id)
    require(audit.confirmed == audit.present == 265 and audit.pending == 0 and not audit.findings, 'Initial target is not clean')
    job = service.state.summary(job_id).job
    items = service.state.items(job_id)
    require(job.target.target_id == str(target_id) and job.status.value == 'QUEUED' and not job.initialization_pending and
            len(items) == 1 and str(items[0].event_id) == record_id and items[0].status.value == 'PENDING' and
            items[0].desired_fingerprint is None, 'Expected a new single-item incremental job')
    prepared = service.projection.prepare_item(records[record_id])

    def exit_instead_of_ack(item, fingerprint, outcome):
        # RuntimeProjection.apply already committed and performed independent readback.
        # Check persisted intent in a second SQLite read before deliberate exit.
        require(str(item.event_id) == record_id and fingerprint == prepared.fingerprint and str(outcome) == 'CREATED', 'Unexpected ACK hook')
        persisted = service.state.items(job_id)[0]
        require(persisted.status.value == 'PROJECTING' and persisted.desired_fingerprint == fingerprint, 'Durable intent missing')
        print(json.dumps({'controlled_exit': 86, 'job_id': str(job_id), 'event_id': record_id, 'desired_fingerprint': fingerprint, 'neo4j_commit_readback': 'PASS', 'sqlite_ack': 'NOT_WRITTEN'}), flush=True)
        os._exit(86)

    service.state.acknowledge = exit_instead_of_ack
    run_graph_sync_worker(service, job_id)
    raise RuntimeError('Expected controlled pre-ACK exit did not occur; inspect job state')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('broker', 'plan', 'send', 'archive', 'verify', 'fault-before-ack'))
    parser.add_argument('--dataset', type=Path)
    parser.add_argument('--ssh-pack', type=Path)
    parser.add_argument('--phase', choices=('initial', 'incremental', 'duplicate'))
    parser.add_argument('--output', type=Path)
    parser.add_argument('--ledger', type=Path, action='append', default=[])
    parser.add_argument('--count', type=int, choices=(265, 266), default=266)
    parser.add_argument('--target-id', type=UUID)
    parser.add_argument('--job-id', type=UUID)
    parser.add_argument('--allow-process-exit', action='store_true', help='Explicit controlled exit after real commit, before ACK, for the single incremental item')
    parser.add_argument('--expected-database-id')
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--previous', type=Path, help='Earlier successful verify report to check append-only invariants')
    args = parser.parse_args()
    settings = Settings()
    db = database(settings)
    if args.mode == 'broker':
        print(json.dumps(broker_state(settings), indent=2))
        return
    require(args.dataset and args.ssh_pack, 'Supply actual dataset and SSH time pack')
    plan = load_scope_plan(PLAN)
    messages = load_messages(plan, args.dataset, args.ssh_pack)
    if args.mode == 'plan':
        print(json.dumps({'count': len(messages), 'initial': 265, 'incremental_record_id': messages[-1][0]['record_id'], 'duplicate_record_id': messages[0][0]['record_id'], 'provenance_sha256': plan.provenance_sha256}, indent=2))
        return
    if args.mode == 'send':
        require(args.phase and args.output, 'Explicit phase and new receipt ledger required')
        print(json.dumps(send(settings, db, plan, select_phase(messages, args.phase), args.phase, args.output), indent=2))
        return
    require(args.ledger and (args.mode == 'fault-before-ack' or args.output and not args.output.exists()), 'Supply receipt ledger(s) and new report path')
    records, ids, result = verify_archive(db, plan, args.dataset, messages, args.ledger, broker_state(settings), args.count)
    if args.mode in ('verify', 'fault-before-ack'):
        require(args.target_id and args.expected_database_id and args.baseline, 'Target ID, database ID, and accepted F audit required')
        require(sha256(args.baseline.read_bytes()).hexdigest() == 'dc614d2dc90a3a52d26f847cb4d54e4fee5bec002e0f08b38674aed74999c6f2', 'Expected accepted FIX.06F query audit (exact bytes)')
        engine = GraphMappingEngine(PROJECT_ROOT / 'resources/graph_mappings', PROJECT_ROOT / 'resources/ocsf/ocsf-1.7.0.compiled.json')
        with open_driver(settings) as driver:
            service = RuntimeSyncService(db, driver, 'neo4j', args.expected_database_id, engine, replay_plan=plan, replay_dataset=args.dataset)
            if args.mode == 'fault-before-ack':
                require(args.allow_process_exit and args.job_id and args.previous and args.count == COUNT and result['receipt_outcomes'] == {'ARCHIVED': 266}, 'Explicit single-item fault test requires initial report, job and no duplicate replay yet')
                fault_before_ack(service, args.target_id, args.job_id, records, ids, messages, json.loads(args.previous.read_text(encoding='utf-8')))
            result['graph'] = graph_verify(service, args.target_id, plan, records, ids, messages, json.loads(args.baseline.read_text(encoding='utf-8')), args.count)
        result['target_id'] = str(args.target_id)
        result['database_id'] = args.expected_database_id
        if args.previous:
            previous = json.loads(args.previous.read_text(encoding='utf-8'))
            require(previous['status'] == 'PASS_VERIFY' and previous['target_id'] == result['target_id'] and previous['database_id'] == result['database_id'], 'Previous report belongs to another target')
            require(all(result['record_ids'].get(k) == v for k, v in previous['record_ids'].items()), 'Prior Event ID changed')
            require(all(result['graph']['fingerprints'].get(k) == v for k, v in previous['graph']['fingerprints'].items()), 'Prior acknowledged projection changed')
            require(set(previous['graph']['entity_ids']) <= set(result['graph']['entity_ids']) and set(previous['graph']['relationship_ids']) <= set(result['graph']['relationship_ids']), 'Prior graph objects disappeared')
            result['previous_projection_preserved'] = True
    result['status'] = 'PASS_' + args.mode.upper()
    with args.output.open('x', encoding='utf-8') as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(json.dumps({'status': result['status'], 'output': str(args.output), 'count': args.count}, indent=2))


if __name__ == '__main__':
    main()
