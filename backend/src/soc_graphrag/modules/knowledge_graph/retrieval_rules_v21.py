"""Runtime rule core promoted from KG.08R.4 and FIX.06B; no ground truth or I/O.
Compare with the original verification functions in FIX.06F tests.
"""

import json
from dataclasses import dataclass
from ipaddress import ip_address

PROTOCOL = {"TCP": 6, "UDP": 17, "ICMP": 1, "ICMPV6": 58, "IPV6-ICMP": 58, "SCTP": 132}
PORT_PROTOCOLS = {6, 17, 132}
MAPPINGS = {
    "suricata.flow": ("flow", 4001),
    "suricata.alert": ("alert", 2004),
    "suricata.dns": ("dns", 4003),
    "linux_auth.ssh_login_accepted": ("ssh", 3002),
    "linux_audit.user_auth": ("user_auth", 3002),
    "linux_audit.user_acct": ("user_acct", 3002),
    "linux_audit.user_start": ("user_start", 3002),
    "apache_access.http_request": ("http", 4002),
}
AUDIT_TYPES = {"user_auth", "user_acct", "user_start"}
RULE_VERSION = "kg08r4-1.0.0"


def get(obj, *path):
    for key in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def integer(v):
    return v if type(v) is int else None


def positive(v):
    return v if type(v) is int and v > 0 else None


def ip(v):
    if not isinstance(v, str) or "%" in v:
        return None
    try:
        return str(ip_address(v))
    except ValueError:
        return None


def label(v):
    return v if isinstance(v, str) and v and v not in {"?", "(unknown)"} else None


def protocol(p, alert=False):
    if alert:
        native = get(p, "unmapped", "suricata_proto")
        return PROTOCOL.get(native.upper()) if isinstance(native, str) else None
    num = integer(get(p, "connection_info", "protocol_num"))
    return num if num is not None and 0 < num <= 255 else None


def endpoints(p, proto):
    result = []
    for role in ("src_endpoint", "dst_endpoint"):
        address = ip(get(p, role, "ip"))
        port = get(p, role, "port")
        if address is None or (port is None and proto in PORT_PROTOCOLS):
            return None
        if port is not None and (type(port) is not int or not 0 <= port <= 65535):
            return None
        result.append((address, -1 if port is None else port))
    return tuple(sorted(result))  # bidirectional tuple, preserves multiplicity


def flow_id(p):
    value = get(p, "unmapped", "suricata_flow_id")
    if (
        isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
        and len(value) <= 20
        and str(int(value)) == value
        and int(value) < 2**64
    ):
        return value
    return None


@dataclass(frozen=True)
class Event:
    record_id: str
    event_id: str
    environment: str
    kind: str
    payload: dict
    scope_status: str = "VERIFIED_REPLAY_SCOPE"
    sensor: str | None = None
    host: str | None = None
    account_observation: str | None = None


def scoped(a, b, *fields):
    if a.environment != b.environment:
        return "NO_MATCH"
    if a.scope_status != "VERIFIED_REPLAY_SCOPE" or b.scope_status != "VERIFIED_REPLAY_SCOPE":
        return "INSUFFICIENT"
    for field in fields:
        x, y = getattr(a, field), getattr(b, field)
        if not x or not y:
            return "INSUFFICIENT"
        if x != y:
            return "NO_MATCH"
    return None


def compare_flow(a, b):
    """EC.01/02, at stored millisecond resolution, not causal inference."""
    if a.kind not in {"alert", "dns"} or b.kind != "flow":
        return "NO_MATCH"
    scope = scoped(a, b, "sensor")
    if scope:
        return scope
    aid, bid = flow_id(a.payload), flow_id(b.payload)
    if aid is None or bid is None:
        return "INSUFFICIENT"
    if aid != bid:
        return "NO_MATCH"
    pa, pb = protocol(a.payload, a.kind == "alert"), protocol(b.payload)
    if pa is None or pb is None:
        return "INSUFFICIENT"
    if pa != pb:
        return "NO_MATCH"
    payload = a.payload
    if a.kind == "alert":
        evidence = payload.get("evidences")
        # This mapping emits one singleton evidence object. Never mix endpoints
        # across distinct occurrences or silently select the first of several.
        if not isinstance(evidence, list) or len(evidence) != 1:
            return "INSUFFICIENT"
        payload = evidence[0]
    ea, eb = endpoints(payload, pa), endpoints(b.payload, pb)
    if ea is None or eb is None:
        return "INSUFFICIENT"
    if ea != eb:
        return "NO_MATCH"
    t, start, end = (integer(a.payload.get("time")), integer(b.payload.get("start_time")),
                     integer(b.payload.get("end_time")))
    if None in (t, start, end) or start > end:
        return "INSUFFICIENT"
    return "IDENTIFIER_MATCH_MS" if start <= t <= end else "NO_MATCH"


def compare_ssh_audit(a, b):
    """EC.03-O: observed account label only, never authoritative account identity."""
    if a.kind != "ssh" or b.kind not in AUDIT_TYPES:
        return "NO_MATCH"
    scope = scoped(a, b, "host", "account_observation")
    if scope:
        return scope
    fields = (
        (positive(get(a.payload, "unmapped", "openssh_sshd_pid")),
         positive(get(b.payload, "actor", "process", "pid"))),
        (label(get(a.payload, "user", "name")), label(get(b.payload, "user", "name"))),
        (ip(get(a.payload, "src_endpoint", "ip")), ip(get(b.payload, "src_endpoint", "ip"))),
    )
    if any(x is not None and y is not None and x != y for x, y in fields):
        return "NO_MATCH"
    t, u = integer(a.payload.get("time")), integer(b.payload.get("time"))
    if t is not None and u is not None and abs(t-u) > 2000:
        return "NO_MATCH"
    if any(x is None or y is None for x, y in fields) or t is None or u is None:
        return "INSUFFICIENT"
    return "OBSERVATION_CANDIDATE"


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


