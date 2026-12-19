"""DS.02 replay correlation verification only; no production graph writes.

Call verify_correlations inside the existing FIX.05E scoped verification harness,
while its temporary SQLite database is still available. Rules read normalized
payload and verified archived scopes only. Reference pairs are loaded afterward.
"""

import json
from collections import Counter
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path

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
REFERENCE_RULES = {
    "alert_flow_same_sensor_id_interval_tuple": "EC.01",
    "dns_flow_same_sensor_id_interval_tuple": "EC.02",
    "ssh_audit_same_host_pid_account_ip_within_2s": "EC.03",
    "ssh_flow_tuple_time_candidate": "EC.04",
    "apache_flow_endpoint_time_candidate": "EC.05",
}
EXPECTED = {"EC.01": 9, "EC.02": 22, "EC.03": 6, "EC.04": 6, "EC.05": 3}
COUNTS = {"flow": 52, "alert": 9, "dns": 22, "ssh": 29, "user_auth": 7,
          "user_acct": 28, "user_start": 23, "http": 96}
AUDIT_TYPES = {"user_auth", "user_acct", "user_start"}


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


def predict(events):
    """All pairs, independent of the selected DS.02 reference pairs."""
    results = {r: {} for r in ("EC.01", "EC.02", "EC.03-O")}
    flows = [e for e in events if e.kind == "flow"]
    audits = [e for e in events if e.kind in AUDIT_TYPES]
    for event in events:
        if event.kind in {"alert", "dns"}:
            rule = "EC.01" if event.kind == "alert" else "EC.02"
            for flow in flows:
                results[rule][event.record_id, flow.record_id] = compare_flow(event, flow)
        elif event.kind == "ssh":
            for audit in audits:
                results["EC.03-O"][event.record_id, audit.record_id] = compare_ssh_audit(event, audit)
    return results


def evaluate(predictions, references):
    report = {}
    for rule, pairs in predictions.items():
        ref = references["EC.03" if rule == "EC.03-O" else rule]
        matches = {p for p, s in pairs.items() if s in {"IDENTIFIER_MATCH_MS", "OBSERVATION_CANDIDATE"}}
        recovered = ref & matches
        missed = {p for p in ref if pairs.get(p) == "NO_MATCH"}
        unknown = ref - recovered - missed
        additional = matches - ref
        # EC.03 reference pairs are selected examples, not exhaustive labels.
        complete = rule != "EC.03-O"
        report[rule] = {
            "reference_count": len(ref), "evaluated_pair_count": len(pairs),
            "outcomes": dict(Counter(pairs.values())),
            "recovered": sorted(recovered), "missed": sorted(missed),
            "unverifiable": sorted(unknown), "additional": sorted(additional),
            "additional_are_false_positives": None if not complete else bool(additional),
            "reference_recovery": len(recovered)/len(ref) if ref else None,
            "precision_against_reference": len(recovered)/len(matches) if complete and matches else None,
            "status": ("PASS_MS" if not (missed or unknown or additional) else "PARTIAL")
            if complete else "CANDIDATE_ONLY",
        }
    for rule, reason in {
        "EC.03": "NO_AUTHORITATIVE_ACCOUNT_NAMESPACE",
        "EC.04": "NO_VERIFIED_NETWORK_SCOPE_OR_SSH_SERVER_ENDPOINT",
        "EC.05": "NO_VERIFIED_NETWORK_SCOPE_OR_HTTP_SERVER_ENDPOINT",
    }.items():
        report[rule] = {"status": "BLOCKED", "reason": reason,
                        "reference_count": len(references[rule]),
                        "unverifiable": sorted(references[rule])}
    return report


def collect(reader, environment_id):
    events = []
    cursor = None
    seen_cursors = set()
    seen_records = set()
    seen_events = set()
    while True:
        page = reader.read_graph_events(environment_id, limit=50, after_event_id=cursor)
        for item in page.items:
            e, s = item.handoff.event, item.scope
            if (s.status != "VERIFIED_REPLAY_SCOPE" or s.event_id != e.event_id
                    or s.environment_id != e.environment_id or s.source_id != e.source_id
                    or e.environment_id != environment_id or len(s.evidence) != 1
                    or len(s.evidence[0].dataset_record_ids) != 1):
                raise ValueError("Cannot identify one verified DS.02 occurrence per event")
            record = s.evidence[0].dataset_record_ids[0]
            identity = str(e.event_id)
            if record in seen_records or identity in seen_events:
                raise ValueError("Duplicate handoff identity or ambiguous record occurrence")
            seen_records.add(record)
            seen_events.add(identity)
            mapping = MAPPINGS.get(e.mapping_ref.mapping_id)
            if mapping is None or e.class_uid != mapping[1]:
                raise ValueError("Unsupported mapping/class for DS.02 verification: " + e.mapping_ref.mapping_id)
            p = json.loads(e.payload_json)
            if (not isinstance(p, dict) or p.get("class_uid") != e.class_uid
                    or integer(p.get("time")) != e.event_time or e.event_time is None):
                raise ValueError("Invalid normalized class/time")
            events.append(Event(record, identity, str(e.environment_id), mapping[0], p,
                                s.status, s.sensor_scope, s.host_scope, s.account_observation_scope))
        cursor = page.next_after_event_id
        if cursor is None:
            break
        if cursor in seen_cursors or not page.items:
            raise ValueError("Invalid handoff pagination")
        seen_cursors.add(cursor)
    if Counter(e.kind for e in events) != COUNTS:
        raise ValueError("Unexpected DS.02 coverage")
    return events


def load_references(dataset, known_ids):
    refs = {r: set() for r in EXPECTED}
    for row in json.loads((Path(dataset)/"ground_truth"/"relationships.json").read_bytes()):
        rule = REFERENCE_RULES[row["kind"]]
        pair = tuple(row["records"])
        if len(pair) != 2 or not set(pair) <= known_ids or pair in refs[rule]:
            raise ValueError("Invalid or duplicate DS.02 reference pair")
        refs[rule].add(pair)
    if {r: len(v) for r, v in refs.items()} != EXPECTED:
        raise ValueError("Unexpected DS.02 reference counts")
    return refs


def verify_correlations(reader, environment_id, dataset, output):
    """Use the actual ReplayScopeReader on the live temporary FIX.05E DB.

    This function never creates or mutates normalized events or registry entries.
    """
    events = collect(reader, environment_id)
    predictions = predict(events)
    # Open references only AFTER prediction is complete.
    refs = load_references(dataset, {e.record_id for e in events})
    report = evaluate(predictions, refs)
    event_ids = {e.record_id: e.event_id for e in events}
    result = {"milestone": "KG.08R.4", "records": len(events), "group_counts": dict(Counter(e.kind for e in events)),
              "event_ids": event_ids, "rules": report, "time_resolution": "normalized_epoch_ms",
              "scope_kind": "DS02_REPLAY_ONLY", "strict_account_identity_verified": False,
              "graph_projection_performed": False,
              "status": "PARTIAL_SCOPE_LIMITATIONS" if all(report[r]["status"] == "PASS_MS" for r in ("EC.01", "EC.02")) else "PARTIAL_RULE_MISMATCH"}
    Path(output).write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    return result
