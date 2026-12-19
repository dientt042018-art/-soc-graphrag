"""DS.02 live acceptance: actual checked handoffs -> sync -> read-only CQ queries.

Caller supplies the isolated Neo4j target, fresh journal and live SQLite reader.
No test data synthesized, no ground truth used for retrieval, no production writes.
"""
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from fix06c_resolution_verification import graph_statistics
from fix06d_projection_verification import collect, read
from kg08r4_correlation import MAPPINGS, Event, evaluate, load_references, predict
from soc_graphrag.modules.knowledge_graph import mapping_v21 as m
from soc_graphrag.modules.knowledge_graph import projection_v21 as p
from soc_graphrag.modules.knowledge_graph import retrieval_v21 as q
from soc_graphrag.modules.knowledge_graph import synchronization_v21 as sync
from soc_graphrag.modules.source_registry.scope import load_scope_plan

PINS = {
    'schema_v21.py': '0a4989d676644d09ac1867c03677ce532c5f20961f42aef847fd7d54f07b237a',
    'mapping_v21.py': 'd6b848abba4af4fcdaed10fd2882725b2c1795f6fd6062ec2b8b0ef5e213c9a4',
    'resolution_v21.py': 'c88e2cef1341841eb90640be9997d2a9f4dfe1c2c5cebfa0645a9d56eb08964c',
    'projection_v21.py': '05099c6299faff2462d8787c2acd854aad3a447cbe429d900a2c64cfe893a696',
    'synchronization_v21.py': '6b0787ade62d2e866cddb3486fcaae483aa5f7f3ad809205ab7e24877c2ee19a',
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def pages(method, **kwargs):
    offset, rows = 0, []
    while True:
        page = method(**kwargs, limit=50, offset=offset)
        rows.extend(page['items'])
        check(len(rows) <= 266, 'unexpected page membership')
        if not page['truncated']:
            check(page['next_offset'] is None, 'invalid terminal page')
            return rows
        check(page['next_offset'] == offset + 50 and len(page['items']) == 50, 'invalid continuation')
        offset = page['next_offset']


def event_order(row):
    return (row['props'].get('record_time_ms', 2**63-1), row['props']['record_id'])


def journal_snapshot(path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        return (db.execute('SELECT * FROM state ORDER BY id').fetchall(),
                db.execute('SELECT * FROM intents ORDER BY id').fetchall())


def verify_kg(reader, environment_id, dataset, output, *, repo_root, driver, target, journal, baseline):
    """Run one new isolated acceptance target, then verify direct evidence queries.

    baseline is the *accepted E readback audit*, not an input to graph construction.
    Caller retains the responsibility for isolation and cleanup. Do not run D/E
    live write hooks on this target before this call. No ACK into v1 SQLite tables.
    """
    root = Path(repo_root)
    for file, digest in PINS.items():
        check(sha256((root/'backend/src/soc_graphrag/modules/knowledge_graph'/file).read_bytes()).hexdigest() == digest,
              f'accepted module changed: {file}')
    check(sha256((root/'resources/graph_schema/v2.1.cypher').read_bytes()).hexdigest() ==
          '8724bfe1b928ed124e4842959b622a3823f6d2be2905396c953974e850abb3e8', 'DDL changed')
    check(isinstance(target, p.IsolatedReplayTarget) and target.environment_id == str(environment_id), 'isolated target required')
    check(not Path(journal).exists(), 'new isolated journal required')
    engine = m.GraphMappingEngine(root/'resources/graph_mappings', root/'resources/ocsf/ocsf-1.7.0.compiled.json')
    items, records = collect(reader, environment_id, dataset, target)
    expected = p.build_snapshot(items, engine, target)
    service = sync.ReplaySynchronization(journal, driver, engine, target, initialize=True)
    initial = sync.synchronize_reader(reader, service)
    check(initial['scanned_events'] == 266 and initial['batch_outcomes'] == ['PROJECTED']*6, 'initial sweep differs')
    # Use a new service object on the existing journal for ordinary restart/replay.
    service = sync.ReplaySynchronization(journal, driver, engine, target)
    replay = sync.synchronize_reader(reader, service)
    check(replay['scanned_events'] == 266 and replay['batch_outcomes'] == ['ACK_RECOVERED']*6, 'replay differs')
    actual = read(driver, target)
    check(p._same(actual, expected), 'graph readback differs')
    check(service.status()['pending'] is None and service.status()['acknowledged_fingerprint'] == actual.fingerprint,
          'graph not acknowledged')
    journal_before_queries = journal_snapshot(journal)

    access = q.EvidenceReader(driver, target)
    timings = defaultdict(list)

    def call(name, method, *args, **kwargs):
        t = perf_counter()
        try:
            return method(*args, **kwargs)
        finally:
            timings[name].append((perf_counter()-t)*1000)

    events = {row['props']['record_id']: row for row in expected.events}
    entities = {row['props']['entity_id']: row for row in expected.entities}
    edges = {row['props']['rel_id']: row for row in expected.relationships}
    incident, adjacent = defaultdict(list), defaultdict(set)
    for edge in edges.values():
        incident[edge['record_id']].append(edge)
        adjacent[edge['entity_id']].add(edge['record_id'])
    sorted_events = sorted(events.values(), key=event_order)

    def select_events(**kwargs):
        return pages(lambda **p_: call('events', access.events, **kwargs, **p_))

    def check_events(rows, predicate, description):
        want = [row for row in sorted_events if predicate(row['props'])]
        check(p._canonical(rows) == p._canonical(want), description)

    check_events(select_events(), lambda _: True, 'event pagination/order differs')
    first = call('events', access.events, limit=1)
    check(first['truncated'] and first['next_offset'] == 1 and first['items'] == sorted_events[:1], 'budget/continuation differs')
    for cid in sorted({row['props']['class_uid'] for row in events.values()}):
        check_events(select_events(class_uid=cid), lambda v, cid=cid: v['class_uid']==cid, 'class filter differs')
    for source in sorted({row['props']['source_id'] for row in events.values()}):
        check_events(select_events(source_id=source), lambda v, source=source: v['source_id']==source, 'source filter differs')
    for kind in sorted({row['props']['source_event_type'] for row in events.values()}):
        check_events(select_events(source_event_type=kind), lambda v, kind=kind: v['source_event_type']==kind, 'subtype filter differs')
    auth_pairs = {(x['props']['source_event_type'], x['props']['status_id']) for x in events.values()
                  if x['props']['class_uid']==3002 and 'status_id' in x['props']}
    for kind, status in sorted(auth_pairs):
        check_events(select_events(class_uid=3002, source_event_type=kind, status_id=status),
                     lambda v, kind=kind, status=status: v['class_uid']==3002 and v['source_event_type']==kind and v.get('status_id')==status,
                     'authentication status/subtype differs')
    # All observed values, including the fallback IP values. Match recorded text
    # only, not a global identity or a claim that all raw IP fields are indexed.
    def scopes(v):
        return {v.get(k) for k in ('host_scope','sensor_scope','account_observation_scope')} - {None}
    for prop, arg, scope_fields in [('observed_ips','observed_ip',('sensor_scope','host_scope')),
                                    ('observed_account_labels','observed_account',('account_observation_scope',))]:
        pairs = {(v, x['props'][field]) for x in events.values() for v in x['props'].get(prop, [])
                 for field in scope_fields if field in x['props']}
        for value, scope in sorted(pairs):
            check_events(select_events(scope=scope, **{arg:value}), lambda v, scope=scope, value=value, prop=prop: scope in scopes(v) and value in v.get(prop,[]),
                         'observed-value filter differs')

    for entity_id, row in entities.items():
        v = row['props']
        found = pages(lambda **kw: call('entities', access.entities, **kw), entity_type=v['entity_type'],
                      value=v['identity_value'], scope=v['identity_scope'])
        want = [x for x in entities.values() if all(x['props'][k]==v[k] for k in ('entity_type','identity_value','identity_scope'))]
        check(p._canonical(found) == p._canonical(sorted(want, key=lambda x:x['props']['entity_id'])), 'scoped entity lookup differs')
        linked = pages(lambda entity_id=entity_id, **kw: call('entity_events', access.entity_events, entity_id, **kw))
        check_events(linked, lambda v, entity_id=entity_id: v['record_id'] in adjacent[entity_id], 'one-hop traversal differs')
        for role in sorted({e['type'] for e in edges.values() if e['entity_id']==entity_id}):
            want_ids = {e['record_id'] for e in edges.values() if e['entity_id']==entity_id and e['type']==role}
            linked = pages(lambda entity_id=entity_id, role=role, **kw: call('entity_events', access.entity_events, entity_id, role=role, **kw))
            check_events(linked, lambda v, want_ids=want_ids: v['record_id'] in want_ids, 'role-filtered traversal differs')
    # Entity type listing, including the absent URL class.
    for kind in sorted(q.s.ENTITY_LABELS):
        found = pages(lambda **kw: call('entities', access.entities, **kw), entity_type=kind)
        want = sorted((x for x in entities.values() if x['props']['entity_type']==kind), key=lambda x:x['props']['entity_id'])
        check(p._canonical(found)==p._canonical(want), 'entity type listing differs')

    by_id = {str(item.handoff.event.event_id): (rid, item) for rid, item in records.items()}
    trace, occurrence_counts, auxiliary_counts, raw_views = 0, Counter(), Counter(), []
    for eid, (rid, item) in by_id.items():
        result = call('event', access.event, eid)
        check(result is not None and p._canonical(result['event'])==p._canonical(events[eid]), 'event detail differs')
        e, scope = item.handoff.event, item.scope
        payload = m.strict_json(e.payload_json)
        pins = [m.canonical([str(x.raw_record_id), m.strict_json(x.reference_json)['sha256']]) for x in item.handoff.raw_references]
        check(result['raw_reference_pins']==pins and len(scope.evidence)==len(pins), 'raw reference coverage differs')
        for edge in result['relationships']:
            original = edges[edge['props']['rel_id']]
            check(original['record_id']==eid and original['type']==edge['type'] and
                  original['props']==edge['props'] and entities[original['entity_id']]['props']==edge['entity_props'], 'edge detail differs')
            check(m.get(payload, edge['props']['field_path'])==edge['props']['observed_value'], 'edge field path differs from normalized payload')
        check({x['props']['rel_id'] for x in result['relationships']}=={x['props']['rel_id'] for x in incident[eid]}, 'edge coverage differs')
        # FIELD_DIAGNOSTIC rows repeat fallback evidence. Only the resolved
        # candidate observations carry extraction_status in D's persisted contract.
        occurrence_counts.update(o['identity_status'] for o in result['observations'] if 'extraction_status' in o)
        auxiliary_counts.update(o['role'] for o in result['observations'] if 'extraction_status' not in o)
        raw_views.append(Event(rid, eid, str(e.environment_id), MAPPINGS[e.mapping_ref.mapping_id][0], payload,
                               scope.status, scope.sensor_scope, scope.host_scope, scope.account_observation_scope))
        trace += 1

    # CQ09: scoped temporal window around each Alert, not an inference of causality.
    for row in events.values():
        v = row['props']
        if v['class_uid']==2004:
            scope, t = v['sensor_scope'], v['record_time_ms']
            lo, hi = t-2000, t+2000
            check_events(select_events(scope=scope,start_ms=lo,end_ms=hi),
                         lambda e, scope=scope, lo=lo, hi=hi: scope in scopes(e) and lo<=e.get('record_time_ms',2**63-1)<=hi, 'timeline differs')

    # Online retrieval never reads relationship references or scans the Cartesian
    # product; offline oracle still evaluates all pairs independently on raw OCSF.
    actual_matches = {rule:set() for rule in ('EC.01','EC.02','EC.03-O')}
    candidate_counts, seed_counts, seed_status = Counter(), Counter(), Counter()
    seed_results = []
    for eid,(rid,item) in by_id.items():
        kind = MAPPINGS[item.handoff.event.mapping_ref.mapping_id][0]
        rule = {'alert':'EC.01','dns':'EC.02','ssh':'EC.03-O'}.get(kind)
        if rule is None:
            continue
        result = call('correlate', access.correlate, eid, rule)
        check(not result['truncated'], 'incomplete correlation')
        seed_counts[rule] += 1
        seed_status[result['status']] += 1
        candidate_counts[rule] += result.get('evaluated_candidates',0)
        seed_results.append({'rule':rule, 'seed_record_id':rid, 'status':result['status'],
                             'evaluated_candidates':result.get('evaluated_candidates',0),
                             'matches':len(result['matches'])})
        for match in result['matches']:
            other = match['event']['props']['record_id']
            check(other in by_id, 'unknown correlation target')
            actual_matches[rule].add((rid,by_id[other][0]))
    offline = predict(raw_views)
    check(sum(len(v) for v in offline.values())==3294, 'offline pair coverage differs')
    for rule, pairs in offline.items():
        want = {pair for pair,status in pairs.items() if status in {'IDENTIFIER_MATCH_MS','OBSERVATION_CANDIDATE'}}
        check(actual_matches[rule]==want, f'{rule} live match set differs')
    # Only now use reference pairs and compare with accepted E report.
    report = evaluate(offline, load_references(dataset,set(records)))
    check(report['EC.01']['status']==report['EC.02']['status']=='PASS_MS' and len(report['EC.03-O']['recovered'])==6
          and not report['EC.03-O']['additional'], 'reference recovery differs')
    for rule in q.BLOCKED:
        check(access.correlate(next(iter(events)),rule)['status']=='BLOCKED','strict rule changed')
    plan = load_scope_plan(root / 'resources/source_registry/development-ds02-scopes.json')
    producers = {str(a.source_id): a.producer for a in plan.assignments}
    stats = graph_statistics(set(events), {k:SimpleNamespace(properties=v['props']) for k,v in entities.items()},
                             {k:SimpleNamespace(relationship_type=v['type'],record_id=v['record_id'],entity_id=v['entity_id']) for k,v in edges.items()},
                             {k:v['props']['source_id'] for k,v in events.items()},
                             {k:producers[v['props']['source_id']] for k,v in events.items()})
    old = json.loads(Path(baseline).read_text(encoding='utf-8'))
    event_ids = {rid:str(item.handoff.event.event_id) for rid,item in records.items()}
    check(old['milestone']=='FIX.06E' and old['status']=='PASS' and old['event_ids']==event_ids and
          sorted(old['entity_ids'])==sorted(entities) and sorted(old['relationship_ids'])==sorted(edges) and
          old['graph_statistics']==stats and p._canonical(report)==p._canonical(old['correlation']), 'accepted E evidence differs')
    check(trace==266 and occurrence_counts['RESOLVED_OBSERVED_LABEL']==437 and occurrence_counts['FALLBACK_ONLY']==24,
          'occurrence or provenance coverage differs')
    check(p._same(read(driver,target),actual) and service.resume()=='IDLE', 'read-only queries changed graph or ACK')
    check(journal_snapshot(journal)==journal_before_queries, 'read-only queries changed Journal rows')
    with closing(sqlite3.connect(journal)) as db:
        check(db.execute('PRAGMA integrity_check').fetchall()==[('ok',)], 'journal integrity differs')
        journal_counts = dict(db.execute('SELECT status,count(*) FROM intents GROUP BY status').fetchall())
        check(journal_counts=={'ACKED':12}, 'initial/replay intent counts differ')
    result = {'milestone':'FIX.06F','status':'PASS_BOUNDED_QUERY_ACCEPTANCE', 'retrieval_version':q.VERSION,
              'database_id':target.database_id,'graph_statistics':stats,'snapshot_fingerprint':actual.fingerprint,
              'event_ids':event_ids,'entity_ids':sorted(entities),'relationship_ids':sorted(edges),
              'scope_and_raw_trace_events':trace,'occurrence_states':dict(occurrence_counts),
              'auxiliary_observations_by_role':dict(auxiliary_counts),
              'initial_sweep':initial,'replay_sweep':replay,'journal_status':service.status(),
              'journal_counts':journal_counts,'journal_integrity':'PASS',
              'offline_pair_count':3294,'live_seed_counts':dict(seed_counts),'live_candidate_counts':dict(candidate_counts),
              'live_seed_status':dict(seed_status),'live_match_sets':{k:sorted(v) for k,v in actual_matches.items()},
              'live_seed_results':seed_results,'read_only_queries_preserved_journal':True,
              'correlation':report,'exact_readback':True,'read_only_queries_preserved_graph':True,
              'timing_ms':{k:{'calls':len(v),'median':sorted(v)[len(v)//2],'max':max(v)} for k,v in timings.items()},
              'timing_scope':'wall time including target/catalog checks, no v1 comparative benchmark',
              'cq':{'CQ01':'PASS_OBSERVED_IP_AND_ONE_HOP','CQ02':'PASS_OBSERVED_ACCOUNT_SCOPE',
                    'CQ03':'PASS_STATUS_AND_SUBTYPE_FILTER_NOT_LOGIN_INFERENCE','CQ04':'PASS_LIVE_MATCH_SET',
                    'CQ05':'PASS_LIVE_MATCH_SET','CQ06':'CANDIDATE_ONLY','CQ07':'BLOCKED','CQ08':'BLOCKED',
                    'CQ09':'PASS_SCOPED_TIMELINE','CQ10':'PASS_DNS_OCCURRENCE_READBACK',
                    'CQ11':'PASS_HTTP_EVENT_READBACK_NO_FULL_URL','CQ12':'PASS_VERIFIED_RAW_PINS_AND_FIELD_PATH',
                    'CQ13':'RULE_LEVEL_ONLY','CQ14':'NOT_IMPLEMENTED_GRAPHRAG'},
              'limits':{'v1_comparison':'NOT_RUN','false_merge_split_accuracy':'NO_IDENTITY_GROUND_TRUTH',
                        'research_scale':'NOT_RUN','production_worker':False,'graph_rag':False,
                        'target_must_remain_exclusive_and_stable':True}}
    Path(output).write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return result
