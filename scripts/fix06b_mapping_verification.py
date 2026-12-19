"""DS.02 acceptance adapter for FIX.05E --scope-plan harness; no writes to graph.

Import verify_mappings while the temporary SQLite database is still open.
"""

import json
from collections import Counter
from ipaddress import ip_address
from pathlib import Path

from kg08r4_correlation import (
    COUNTS,
    MAPPINGS,
    Event,
    evaluate,
    load_references,
    predict,
)
from soc_graphrag.modules.knowledge_graph.mapping_v21 import (
    MISSING,
    GraphMappingEngine,
    get,
    normalize,
)

EXPECTED_PROPERTIES = {'native_flow_id': 83, 'start_time_ms': 52, 'end_time_ms': 52,
                       'sshd_pid': 29, 'observed_hostname': 29, 'audit_pid': 58,
                       'request_target': 96, 'dns_query_name': 22}
EXACT_PROPERTIES = {
    'flow': {'native_flow_id': '/unmapped/suricata_flow_id', 'start_time_ms': '/start_time', 'end_time_ms': '/end_time'},
    'alert': {'native_flow_id': '/unmapped/suricata_flow_id'},
    'dns': {'native_flow_id': '/unmapped/suricata_flow_id', 'dns_query_name': '/query/hostname'},
    'ssh': {'sshd_pid': '/unmapped/openssh_sshd_pid', 'observed_hostname': '/unmapped/openssh_observed_hostname'},
    'http': {'request_target': '/unmapped/apache_request_target'},
    **{kind: {'audit_pid': '/actor/process/pid'} for kind in ('user_auth', 'user_acct', 'user_start')},
}


def candidate_rules(cfg, mapping_id, payload):
    rules = {}
    for rule in cfg['entities']:
        if mapping_id in rule.get('mappings', [mapping_id]):
            rules[rule['path'], rule['relationship']] = (
                rule['entity'], rule['kind'],
                {key: (path, 'port') for key, path in rule['qualifiers'].items()}, {}, True,
            )
    for i, answer in enumerate(payload.get('answers', []) if cfg['class_uid'] == 4003 else []):
        rrtype = answer.get('type')
        path = f'/answers/{i}'
        fixed = {'occurrence_index': i, 'record_type': rrtype}
        if rrtype == 'CNAME':
            rules[path + '/rdata', 'DNS_ANSWER_DOMAIN'] = (
                'Domain', 'domain', {'ttl': (path + '/ttl', 'int')}, fixed, False,
            )
        elif rrtype in {'A', 'AAAA'}:
            try:
                valid = ip_address(normalize(answer.get('rdata'), 'ip')).version == {'A': 4, 'AAAA': 6}[rrtype]
            except (ValueError, TypeError):
                valid = False
            if valid:
                rules[path + '/rdata', 'DNS_ANSWER_IP'] = (
                    'IPAddress', 'ip', {'ttl': (path + '/ttl', 'int')}, fixed, False,
                )
    for i, _ in enumerate(payload.get('evidences', []) if cfg['class_uid'] == 2004 else []):
        path = f'/evidences/{i}'
        fixed = {'occurrence_index': i}
        for side, role in (('src', 'SOURCE_IP'), ('dst', 'DESTINATION_IP')):
            endpoint = f'{path}/{side}_endpoint'
            rules[endpoint + '/ip', role] = ('IPAddress', 'ip', {'port': (endpoint + '/port', 'port')}, fixed, True)
        rules[path + '/http_request/url/hostname', 'TARGET_DOMAIN'] = ('Domain', 'domain', {}, fixed, False)
        rules[path + '/http_request/url/url_string', 'REQUESTS_URL'] = ('URL', 'url', {}, fixed, False)
    return {key: rule for key, rule in rules.items() if isinstance(get(payload, key[0]), str) and get(payload, key[0])}


def verify_candidates(cfg, mapping_id, payload, preview):
    expected = candidate_rules(cfg, mapping_id, payload)
    actual = {(c.field_path, c.relationship_type): c for c in preview.candidates}
    if len(actual) != len(preview.candidates) or actual.keys() != expected.keys():
        raise ValueError('Candidate role or occurrence coverage mismatch')
    diagnostics = {(d['field_path'], d['reason']) for d in preview.diagnostics}
    for key, c in actual.items():
        entity, transform, dynamic, fixed, can_have_protocol = expected[key]
        observed = get(payload, c.field_path)
        qualifiers = dict(fixed)
        for name, (path, kind) in dynamic.items():
            try:
                value = get(payload, path)
                if value is not MISSING:
                    qualifiers[name] = normalize(value, kind)
            except (ValueError, TypeError):
                continue  # Malformed optional qualifiers remain absent.
        if entity == 'IPAddress' and can_have_protocol and 'protocol_num' in preview.event_properties:
            qualifiers['protocol_num'] = preview.event_properties['protocol_num']
        kind, canonical, reason = transform, None, 'IDENTITY_POLICY_PENDING'
        try:
            canonical = normalize(observed, transform)
            if transform == 'ip':
                address = ip_address(canonical)
                kind = f'ipv{address.version}'
                addresses = [address, getattr(address, 'ipv4_mapped', None)]
                if any(ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified
                       for ip in addresses if ip is not None):
                    reason = 'SPECIAL_IP_SCOPE_REQUIRED'
            elif entity == 'URL' or kind == 'uid':
                reason = 'NO_AUTHORITATIVE_NAMESPACE'
        except (ValueError, TypeError) as error:
            reason = str(error)
        status = 'PENDING_RESOLUTION' if reason == 'IDENTITY_POLICY_PENDING' else 'FALLBACK_ONLY'
        if ((c.entity_type, c.observed_value, c.canonical_value, c.identity_kind, c.qualifiers,
             c.identity_status, c.reason) != (entity, observed, canonical, kind, qualifiers, status, reason)
                or (status == 'FALLBACK_ONLY' and (c.field_path, reason) not in diagnostics)):
            raise ValueError(f'Candidate projection mismatch: {mapping_id} {key}')


def correlation_view(preview):
    """Reconstruct only R.4 inputs from mapping output, never from source payload."""
    p = preview.event_properties
    result = {}
    if 'record_time_ms' in p:
        result['time'] = p['record_time_ms']
    for target, prop in [('start_time', 'start_time_ms'), ('end_time', 'end_time_ms')]:
        if prop in p:
            result[target] = p[prop]
    native = {target: p[prop] for target, prop in [('suricata_flow_id', 'native_flow_id'),
              ('suricata_proto', 'native_protocol'), ('openssh_sshd_pid', 'sshd_pid')] if prop in p}
    if native:
        result['unmapped'] = native
    if 'protocol_num' in p:
        result['connection_info'] = {'protocol_num': p['protocol_num']}
    if 'account_label' in p:
        result['user'] = {'name': p['account_label']}
    if 'audit_pid' in p:
        result['actor'] = {'process': {'pid': p['audit_pid']}}
    endpoints = {}
    for role in ('src', 'dst'):
        end = {key: p[f'{role}_{key}'] for key in ('ip', 'port') if f'{role}_{key}' in p}
        if end:
            endpoints[f'{role}_endpoint'] = end
    if p['class_uid'] == 2004:
        occurrences = [o for o in json.loads(p['observations_json']) if o['role'] == 'EVIDENCE_OCCURRENCE']
        # For >1 evidence the existing R.4 rule deliberately returns INSUFFICIENT.
        result['evidences'] = [endpoints] if len(occurrences) == 1 else [{} for _ in occurrences]
    else:
        result.update(endpoints)
    return result


def verify_mappings(reader, environment_id, dataset, output, *, repo_root):
    """Compare 266 actual Handoff inputs and previews, then R.4 pair sets.

    The ground truth is read only after both predictions. No normalized fixtures
    and no Entity/Relationship identity allocation. Raises on a failed acceptance.
    """
    root = Path(repo_root)
    engine = GraphMappingEngine(root/'resources/graph_mappings', root/'resources/ocsf/ocsf-1.7.0.compiled.json')
    cursor = None
    seen_cursors, seen_events, seen_records = set(), set(), set()
    raw_views, projected_views = [], []
    classes, groups, properties, candidate_counts, fallback, scopes = (Counter() for _ in range(6))
    candidate_statuses, context_occurrences = Counter(), Counter()
    details = []
    while True:
        page = reader.read_graph_events(environment_id, limit=50, after_event_id=cursor)
        for item in page.items:
            e, scope = item.handoff.event, item.scope
            if (e.environment_id != environment_id or scope.status != 'VERIFIED_REPLAY_SCOPE'
                    or len(scope.evidence) != 1 or len(scope.evidence[0].dataset_record_ids) != 1):
                raise ValueError('Expected verified DS.02 scope per event')
            record = scope.evidence[0].dataset_record_ids[0]
            event_id = str(e.event_id)
            if event_id in seen_events or record in seen_records:
                raise ValueError('Duplicate event or dataset record')
            seen_events.add(event_id)
            seen_records.add(record)
            preview = engine.map(item)
            if preview.writable:
                raise ValueError('Mapping preview cannot be writable')
            p = preview.event_properties
            payload = json.loads(e.payload_json)
            kind = MAPPINGS[e.mapping_ref.mapping_id][0]
            classes[str(p['class_uid'])] += 1
            groups[kind] += 1
            properties.update(p.keys())
            scopes.update(k for k in ('sensor_scope','host_scope','account_observation_scope') if k in p)
            if p['record_id'] != event_id or p['payload_sha256'] != e.payload_sha256:
                raise ValueError('Event identity or payload digest changed')
            if any(k in p for k in ('network_scope','account_namespace','device_namespace','dns_scope','resource_scope')):
                raise ValueError('Authoritative scope invented')
            verify_candidates(engine.configs[e.class_uid][0], e.mapping_ref.mapping_id, payload, preview)
            for c in preview.candidates:
                candidate_counts[c.relationship_type] += 1
                candidate_statuses[c.identity_status] += 1
                if c.identity_status == 'FALLBACK_ONLY':
                    fallback[c.reason] += 1
            context_rows = [o for o in json.loads(p['observations_json']) if o['identity_status'] == 'CONTEXT_ONLY']
            contexts = {o['field_path']: o for o in context_rows}
            if len(contexts) != len(context_rows):
                raise ValueError(f'Duplicate context-only occurrence: {record}')
            for field, role in (('answers', 'DNS_ANSWER_OCCURRENCE'), ('evidences', 'EVIDENCE_OCCURRENCE')):
                if (field == 'answers' and kind != 'dns') or (field == 'evidences' and kind != 'alert'):
                    continue
                for index, value in enumerate(payload.get(field, [])):
                    observation = contexts.pop(f'/{field}/{index}', None)
                    if (not observation or observation['observed_value'] != value or observation['role'] != role
                            or observation['qualifiers']['occurrence_index'] != index):
                        raise ValueError(f'Array occurrence not traceable: {record} / {field}/{index}')
                    context_occurrences[role] += 1
            if contexts:
                raise ValueError(f'Unexpected context-only occurrence: {record}')
            for target, path in EXACT_PROPERTIES[kind].items():
                source = get(payload, path)
                if target not in p or type(p[target]) is not type(source) or p[target] != source:
                    raise ValueError(f'Exact field lost: {record} / {path}')
            args = (record,event_id,str(e.environment_id),kind)
            scope_args = (scope.status,scope.sensor_scope,scope.host_scope,scope.account_observation_scope)
            raw_views.append(Event(*args,payload,*scope_args))
            projected_views.append(Event(*args,correlation_view(preview),*scope_args))
            details.append({'record_id':record,'event_id':event_id,'class_uid':p['class_uid'],
                            'mapping_id':p['mapping_id'],'graph_mapping_sha256':preview.graph_mapping_sha256,
                            'property_names':sorted(p),'candidate_count':len(preview.candidates),
                            'diagnostics':list(preview.diagnostics)})
        cursor = page.next_after_event_id
        if cursor is None:
            break
        if cursor in seen_cursors or not page.items:
            raise ValueError('Invalid pagination')
        seen_cursors.add(cursor)
    raw_predictions = predict(raw_views)
    graph_predictions = predict(projected_views)
    parity_differences = {
        rule: [{'record_ids': pair, 'normalized': outcomes.get(pair), 'preview': graph_predictions[rule].get(pair)}
               for pair in sorted(outcomes.keys() | graph_predictions[rule].keys())
               if outcomes.get(pair) != graph_predictions[rule].get(pair)]
        for rule, outcomes in raw_predictions.items()
    }
    refs = load_references(dataset, seen_records)
    rules = evaluate(graph_predictions, refs)
    checks = {'class_counts':dict(classes)=={'3002':87,'4001':52,'4002':96,'4003':22,'2004':9},
              'source_counts':groups==COUNTS,
              'required_property_counts':all(properties[k]==v for k,v in EXPECTED_PROPERTIES.items()),
              'scope_counts':dict(scopes)=={'sensor_scope':83,'host_scope':183,'account_observation_scope':87},
              'all_pair_outcomes_unchanged':raw_predictions==graph_predictions,
              'EC01':rules['EC.01']['status']=='PASS_MS', 'EC02':rules['EC.02']['status']=='PASS_MS',
              'EC03O':len(rules['EC.03-O']['recovered'])==6 and not rules['EC.03-O']['additional'],
              'blocked_rules':all(rules[r]['status']=='BLOCKED' for r in ('EC.03','EC.04','EC.05'))}
    result = {'milestone':'FIX.06B','status':'PASS' if all(checks.values()) else 'FAIL',
              'records':len(seen_events),'class_counts':dict(classes),'source_counts':dict(groups),
              'property_counts':dict(properties),'scope_counts':dict(scopes),'candidate_counts':dict(candidate_counts),
              'fallback_counts':dict(fallback),'checks':checks,'correlation':rules,'details':details,
              'candidate_occurrences_verified':sum(candidate_counts.values()),
              'candidate_statuses':dict(candidate_statuses),'context_occurrences':dict(context_occurrences),
              'pair_outcomes_compared':sum(len(outcomes) for outcomes in raw_predictions.values()),
              'pair_outcome_differences':parity_differences,
              'graph_projection_performed':False,'identity_resolution_performed':False}
    Path(output).write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    if not all(checks.values()):
        raise ValueError('FIX.06B mapping acceptance failed; inspect report')
    return result
