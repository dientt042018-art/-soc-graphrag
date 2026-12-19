"""FIX.06B: read-only mapping preview of checked ScopedGraphHandoffItem.

No entity ID, resolution, Neo4j writer or v1 activation. Input provenance must be
established by the repository and ReplayScopeReader, not by caller-supplied JSON.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from . import schema_v21 as s

VERSION = '1.0.0'
SCHEMA_SHA256 = "ab3f913a0c94f802b50cfea83514deed7e5da3c83de877647eb06dd28ead99dd"
PREVIEW_VERSION = 'mapping-preview-1.0.0'
PROTOCOLS = {'TCP': 6, 'UDP': 17, 'ICMP': 1, 'ICMPV6': 58, 'IPV6-ICMP': 58, 'SCTP': 132}
ARRAY_PROPERTIES = {'IPAddress': 'observed_ips', 'Account': 'observed_account_labels',
                    'Device': 'observed_device_labels', 'Domain': 'observed_domains', 'URL': 'observed_urls'}
INTEGRITY_FAILURES = {'INVALID_HANDOFF', 'RAW_REFERENCE_NOT_FOUND', 'INVALID_RAW_REFERENCE',
                      'RAW_REFERENCE_INTEGRITY_MISMATCH'}
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MISSING = object()


class GraphMappingError(ValueError):
    """Unsafe, unsupported or inconsistent mapping input."""


def require(condition, message):
    if not condition:
        raise GraphMappingError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def hash_bytes(value):
    return sha256(value).hexdigest()


def strict_json(value):
    def pairs(items):
        result = {}
        for k, v in items:
            require(k not in result, 'duplicate JSON key')
            result[k] = v
        return result

    def invalid(value):
        raise GraphMappingError(f'invalid JSON constant: {value}')

    return json.loads(value, object_pairs_hook=pairs, parse_constant=invalid)


def get(data, path):
    for key in path[1:].split('/'):
        key = key.replace('~1', '/').replace('~0', '~')
        if isinstance(data, dict) and key in data:
            data = data[key]
        elif isinstance(data, list) and key.isascii() and key.isdecimal() and int(key) < len(data):
            data = data[int(key)]
        else:
            return MISSING
    return data


def normalize(value, kind):
    if kind in {'int', 'positive', 'port', 'protocol'}:
        return s.integer(value, lo=1 if kind in {'positive', 'protocol'} else 0,
                         hi=65535 if kind == 'port' else 255 if kind == 'protocol' else 2**63-1)
    if kind == 'flow_id':
        return s.flow_id(value)
    if kind == 'native_protocol':
        require(isinstance(value, str) and value.upper() in PROTOCOLS, 'unknown native protocol')
        return PROTOCOLS[value.upper()]
    if kind == 'string':
        require(isinstance(value, str), 'expected string')
        return value
    if kind == 'serial':
        return str(s.integer(value)) if type(value) is int else s.text(value)
    if kind == 'ip':
        s.text(value)
        require('%' not in value, 'zone IP has no shared candidate key')
        address = ip_address(value)
        mapped = getattr(address, 'ipv4_mapped', None)
        return f'::ffff:{int(mapped) >> 16:x}:{int(mapped) & 65535:x}' if mapped is not None else str(address)
    if kind in {'domain', 'hostname'}:
        s.component(value)
        if kind == 'hostname':
            return value  # no host alias or case inference here
        name = value.removesuffix('.').lower()
        require(name.isascii() and len(name) <= 253 and all(
            re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part)
            for part in name.split('.')), 'invalid DNS name for candidate')
        return name
    if kind in {'label', 'uid'}:
        s.component(value)
        require(value not in {'?', '(unknown)', '-'}, 'sentinel identity')
        return value
    if kind == 'url':
        # Retain exact complete URL candidate; C decides resource namespace and normalization.
        s.text(value)
        parts = urlsplit(value)
        require(parts.scheme.lower() in {'http', 'https'} and bool(parts.hostname)
                and not parts.username and not parts.password, 'incomplete or unsafe URL')
        return value
    require(kind == 'text', 'unknown transform')
    return s.text(value)


@dataclass(frozen=True)
class EntityCandidate:
    entity_type: str
    relationship_type: str
    field_path: str
    observed_value: str
    canonical_value: str | None
    identity_kind: str
    qualifiers: dict
    identity_status: str
    reason: str


@dataclass(frozen=True)
class MappingPreview:
    labels: frozenset[str]
    event_properties: dict
    candidates: tuple[EntityCandidate, ...]
    diagnostics: tuple[dict, ...]
    graph_mapping_version: str
    graph_mapping_sha256: str
    # Never hand this to a writer; C and D must construct a resolved projection.
    writable: bool = False


# Exact approved configuration content (LF or byte-equivalent CRLF).
CONFIG_PINS = {
    'authentication.yaml': '0a7fa455a9cee8d97f1914e8f9cb54c5b8b682ff45148429104331f7f0b1a990',
    'detection_finding.yaml': 'd553d6732613833606e44f115a4b4809ebfb2b7c09de2ec024ed8f6394fbbd6e',
    'dns_activity.yaml': 'd055e57e1cbc501f475e83e3e01073fe3beb66e5b93dbc877fed85c9e4ea09fd',
    'http_activity.yaml': '306c841c8eea261f66c379bee786a43a47bdbe4668a8a323c6ec0b4cd5643ca6',
    'network_activity.yaml': '378e15431a0e326322ff3555fbeaa821cf9cbf05acc3025b5c2daf31b2eb3421',
}


def schema_path(schema, cls, path):
    """Check against compiled OCSF objects, including array traversal."""
    attrs = cls['attributes']
    previous = None
    for part in path.strip('/').split('/'):
        if part == '*':
            require(previous is not None and previous.get('is_array'), f'not an array: {path}')
            continue
        require(part in attrs, f'unknown OCSF path: {path}')
        previous = attrs[part]
        attrs = schema['objects'].get(previous.get('object_type'), {}).get('attributes', {})
    return previous


class GraphMappingEngine:
    def __init__(self, config_dir: Path, compiled_schema: Path):
        require({p.name for p in config_dir.glob('*.yaml')} == set(CONFIG_PINS), 'unexpected graph mapping set')
        schema_bytes = compiled_schema.read_bytes()
        schema = strict_json(schema_bytes)
        require(schema['version'] == '1.7.0' and schema['compile_version'] == 1, 'unsupported compiled schema')
        self.schema_sha256 = hash_bytes(schema_bytes)
        require(self.schema_sha256 == SCHEMA_SHA256, "compiled OCSF schema digest mismatch")
        self.configs = {}
        classes = {v['uid']: v for v in schema['classes'].values()}
        for filename, pin in CONFIG_PINS.items():
            raw = (config_dir / filename).read_bytes()
            require(hash_bytes(raw.replace(b'\r\n', b'\n')) == pin, f'graph config digest mismatch: {filename}')
            cfg = strict_json(raw)
            cid = cfg['class_uid']
            require(cid not in self.configs and cfg['event_label'] == s.EVENT_LABELS[cid]
                    and cfg['format_version'] == 1 and cfg['mapping_version'] == VERSION,
                    'invalid graph mapping identity')
            require(set(cfg['source_mappings']) == {k for k, v in s.SOURCE_TYPES.items() if v[0] == cid},
                    'source mapping coverage mismatch')
            paths = ['/class_uid', '/activity_id', '/type_uid', '/time']
            paths += [r['path'] for r in cfg['properties'] + cfg['entities']]
            paths += [p for r in cfg['entities'] for p in r['qualifiers'].values()]
            if cid == 4003:
                paths += ['/answers/*/rdata', '/answers/*/type', '/answers/*/ttl']
            if cid == 2004:
                paths += ['/evidences/*/src_endpoint/ip', '/evidences/*/dst_endpoint/ip',
                          '/evidences/*/src_endpoint/port', '/evidences/*/dst_endpoint/port',
                          '/evidences/*/http_request/url/hostname', '/evidences/*/http_request/url/url_string']
            for path in paths:
                if not path.startswith('/unmapped/'):
                    schema_path(schema, classes[cid], path)
            for rule in cfg['properties']:
                require(rule['property'] in s.EVENT_OPTIONAL, 'unknown target property')
            for rule in cfg['entities']:
                require(rule['entity'] in s.RELATIONSHIP_TARGETS[rule['relationship']], 'invalid entity rule')
            self.configs[cid] = cfg, hash_bytes(raw)

    def map(self, item):
        """Accept only a trusted R.3 handoff; no database access or shared ID creation."""
        e, scope = item.handoff.event, item.scope
        require(e.graph_eligible is True, 'ineligible event')
        require((scope.event_id, scope.environment_id, scope.source_id) ==
                (e.event_id, e.environment_id, e.source_id), 'scope/handoff identity mismatch')
        require(scope.status in s.SCOPE_STATUSES and scope.reason not in INTEGRITY_FAILURES,
                'invalid handoff/scope integrity')
        require(hash_bytes(e.payload_json.encode('utf-8')) == e.payload_sha256, 'payload digest mismatch')
        require(hash_bytes(e.validation_report) == e.validation_report_sha256, 'validation report digest mismatch')
        require(e.validation_status in {'VALID', 'VALID_WITH_WARNINGS'}, 'invalid event validation status')
        payload = strict_json(e.payload_json)
        require(isinstance(payload, dict), 'payload must be object')
        require(type(e.class_uid) is int and e.class_uid in self.configs, 'unsupported class')
        cfg, cfg_digest = self.configs[e.class_uid]
        ref = e.mapping_ref
        pin = cfg['source_mappings'].get(ref.mapping_id)
        require(pin is not None and ref.mapping_version == pin['version']
                and ref.config_sha256 in pin['digests'] and ref.config_format_version == 1,
                'unsupported normalized mapping reference')
        require(e.schema_version == ref.schema_version == '1.7.0'
                and e.schema_compile_version == 1 and e.schema_sha256 == self.schema_sha256,
                'normalized schema reference mismatch')
        require(type(payload.get('activity_id')) is int and payload['activity_id'] in pin['activities'],
                'unexpected activity for mapping')
        for key, expected in [('class_uid', e.class_uid), ('activity_id', ref.activity_id), ('type_uid', ref.type_uid)]:
            require(type(payload.get(key)) is int and payload[key] == expected, f'{key} mismatch')
        require(ref.class_uid == e.class_uid, 'mapping class mismatch')
        require((e.event_time is None and 'time' not in payload) or
                (type(e.event_time) is int and type(payload.get('time')) is int and payload['time'] == e.event_time),
                'normalized time mismatch')
        event = {'record_id': str(e.event_id), 'environment_id': str(e.environment_id),
                 'source_id': str(e.source_id), 'class_uid': e.class_uid,
                 'activity_id': ref.activity_id, 'type_uid': ref.type_uid,
                 'source_event_type': s.SOURCE_TYPES[ref.mapping_id][1],
                 'time_kind': 'unknown' if e.event_time is None else 'activity_reported',
                 'mapping_id': ref.mapping_id, 'mapping_version': ref.mapping_version,
                 'mapping_sha256': ref.config_sha256, 'payload_sha256': e.payload_sha256,
                 'ocsf_schema_version': e.schema_version, 'ocsf_schema_sha256': e.schema_sha256,
                 'ocsf_schema_compile_version': e.schema_compile_version, 'graph_schema_version': s.GRAPH_SCHEMA_VERSION,
                 'projection_version': PREVIEW_VERSION, 'scope_status': scope.status, 'scope_reason': scope.reason}
        if e.event_time is not None:
            event.update(record_time=EPOCH + timedelta(milliseconds=e.event_time), record_time_ms=e.event_time)
        refs = item.handoff.raw_references
        require(bool(refs), 'missing raw references')
        pins = []
        for i, raw in enumerate(refs):
            p = strict_json(raw.reference_json)
            require(isinstance(p, dict) and raw.ordinal == i and p.get('kind') == 'cdm.raw.record.v1'
                    and p.get('raw_record_id') == str(raw.raw_record_id)
                    and p.get('environment_id') == event['environment_id']
                    and p.get('source_id') == event['source_id'], 'raw reference mismatch')
            s.digest(p.get('sha256'))
            pins.append(canonical([str(raw.raw_record_id), p['sha256']]))
        event['raw_reference_pins'] = pins
        if scope.status == 'VERIFIED_REPLAY_SCOPE':
            require(len(scope.evidence) == len(refs), 'missing verified raw scope evidence')
            for raw, proof in zip(refs, scope.evidence, strict=True):
                require(str(raw.raw_record_id) == str(proof.raw_record_id)
                        and strict_json(raw.reference_json)['sha256'] == proof.payload_sha256
                        and bool(proof.dataset_record_ids), 'scope evidence mismatch')
                s.digest(proof.source_snapshot_sha256)
            event.update(scope_kind='development_replay', scope_provenance_sha256=scope.provenance_sha256)
            for key in s.REPLAY_FIELDS:
                value = getattr(scope, key)
                if value is not None:
                    event[key] = value
        else:
            require(all(getattr(scope, k) is None for k in s.REPLAY_FIELDS)
                    and scope.provenance_sha256 is None, 'unverified scope carries token')
        candidates, diagnostics, observations = [], [], []
        observed = {k: set() for k in ARRAY_PROPERTIES.values()}

        def issue(path, reason, value=MISSING):
            d = {'field_path': path, 'reason': reason}
            if value is not MISSING:
                d['observed_value'] = value
            diagnostics.append(d)

        def scalar(prop, path, kind):
            value = get(payload, path)
            if value is MISSING:
                return
            try:
                event[prop] = normalize(value, kind)
            except (ValueError, TypeError) as exc:
                issue(path, str(exc), value)

        def candidate(path, entity, rel, kind, qualifiers):
            value = get(payload, path)
            if value is MISSING:
                return
            require(entity in s.RELATIONSHIP_TARGETS[rel], 'invalid candidate role')
            normalized = None
            reason = 'IDENTITY_POLICY_PENDING'
            status = 'PENDING_RESOLUTION'
            try:
                normalized = normalize(value, kind)
                if kind == 'ip':
                    addr = ip_address(normalized)
                    kind = f'ipv{addr.version}'
                    mapped = getattr(addr, 'ipv4_mapped', None)
                    if any(a.is_loopback or a.is_link_local or a.is_multicast or a.is_unspecified
                           for a in ((addr, mapped) if mapped is not None else (addr,))):
                        status, reason = 'FALLBACK_ONLY', 'SPECIAL_IP_SCOPE_REQUIRED'
                if scope.status != 'VERIFIED_REPLAY_SCOPE':
                    status, reason = 'FALLBACK_ONLY', 'NO_VERIFIED_SCOPE'
                elif entity == 'URL' or kind == 'uid':
                    status, reason = 'FALLBACK_ONLY', 'NO_AUTHORITATIVE_NAMESPACE'
            except (ValueError, TypeError) as exc:
                status, reason = 'FALLBACK_ONLY', str(exc)
            if isinstance(value, str) and value:
                observed[ARRAY_PROPERTIES[entity]].add(value)
                candidates.append(EntityCandidate(entity, rel, path, value, normalized, kind, qualifiers, status, reason))
            observations.append({'field_path': path, 'role': rel, 'observed_value': value,
                                 'qualifiers': qualifiers, 'identity_status': status, 'reason': reason})
            if status == 'FALLBACK_ONLY':
                issue(path, reason, value)

        def qualifier(path, kind):
            value = get(payload, path)
            if value is MISSING:
                return None
            try:
                return normalize(value, kind)
            except (ValueError, TypeError) as exc:
                issue(path, str(exc), value)
                return None

        def endpoint(prefix, role, rel, occurrence=None):
            path = f'{prefix}/{role}_endpoint'
            q = {}
            port = qualifier(path + '/port', 'port')
            if port is not None:
                q['port'] = port
            if 'protocol_num' in event:
                q['protocol_num'] = event['protocol_num']
            if occurrence is not None:
                q['occurrence_index'] = occurrence
            candidate(path + '/ip', 'IPAddress', rel, 'ip', q)

        for rule in cfg['properties']:
            if ref.mapping_id in rule.get('mappings', [ref.mapping_id]):
                scalar(rule['property'], rule['path'], rule['kind'])
        for rule in cfg['entities']:
            if ref.mapping_id not in rule.get('mappings', [ref.mapping_id]):
                continue
            q = {k: v for k, path in rule['qualifiers'].items()
                 if (v := qualifier(path, 'port')) is not None}
            if rule['entity'] == 'IPAddress' and 'protocol_num' in event:
                q['protocol_num'] = event['protocol_num']
            candidate(rule['path'], rule['entity'], rule['relationship'], rule['kind'], q)
        for array in cfg['arrays']:
            values = get(payload, array['path'])
            if values is MISSING:
                continue
            require(isinstance(values, list), 'mapped array must be list')
            for i, value in enumerate(values):
                prefix = f"{array['path']}/{i}"
                require(isinstance(value, dict), 'mapped array occurrence must be object')
                if array['mode'] == 'finding_evidences':
                    for role, rel in [('src', 'SOURCE_IP'), ('dst', 'DESTINATION_IP')]:
                        endpoint(prefix, role, rel, i)
                        if len(values) == 1:
                            scalar(role + '_ip', f'{prefix}/{role}_endpoint/ip', 'ip')
                            scalar(role + '_port', f'{prefix}/{role}_endpoint/port', 'port')
                    candidate(prefix + '/http_request/url/hostname', 'Domain', 'TARGET_DOMAIN', 'domain', {'occurrence_index': i})
                    candidate(prefix + '/http_request/url/url_string', 'URL', 'REQUESTS_URL', 'url', {'occurrence_index': i})
                    # Preserve the occurrence itself, including unprojected HTTP context.
                    observations.append({'field_path': prefix, 'role': 'EVIDENCE_OCCURRENCE', 'observed_value': value,
                                         'qualifiers': {'occurrence_index': i}, 'identity_status': 'CONTEXT_ONLY'})
                else:
                    rrtype = value.get('type')
                    q = {'occurrence_index': i}
                    if isinstance(rrtype, str) and rrtype:
                        q['record_type'] = rrtype
                    ttl = qualifier(prefix + '/ttl', 'int')
                    if ttl is not None:
                        q['ttl'] = ttl
                    rdata = value.get('rdata')
                    if rrtype in ('A', 'AAAA'):
                        try:
                            valid = ip_address(normalize(rdata, 'ip')).version == (4 if rrtype == 'A' else 6)
                        except (ValueError, TypeError):
                            valid = False
                        if valid:
                            candidate(prefix + '/rdata', 'IPAddress', 'DNS_ANSWER_IP', 'ip', q)
                        else:
                            issue(prefix + '/rdata', 'DNS_RDATA_FAMILY_MISMATCH', rdata)
                    elif rrtype == 'CNAME':
                        candidate(prefix + '/rdata', 'Domain', 'DNS_ANSWER_DOMAIN', 'domain', q)
                    else:
                        issue(prefix + '/rdata', 'UNPROJECTED_DNS_RECORD_TYPE', rdata)
                    observations.append({'field_path': prefix, 'role': 'DNS_ANSWER_OCCURRENCE', 'observed_value': value,
                                         'qualifiers': q, 'identity_status': 'CONTEXT_ONLY'})
        for key, values in observed.items():
            if values:
                event[key] = sorted(values)
        event['observations_json'] = canonical(observations + [dict(d, role='FIELD_DIAGNOSTIC', identity_status='FALLBACK_ONLY') for d in diagnostics])
        labels = s.event_labels(e.class_uid)
        s.validate_event(labels, event)
        return MappingPreview(labels, event, tuple(candidates), tuple(diagnostics), VERSION, cfg_digest)
