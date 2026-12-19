"""Read-only evidence retrieval on an acknowledged, exclusive v2.1 replay graph.

No arbitrary Cypher, no cross-scope identity promotion, no LLM. The operator
must finish synchronization and keep the target stable across paginated calls.
"""

from types import SimpleNamespace

from . import mapping_v21 as m
from . import projection_v21 as p
from . import retrieval_rules_v21 as rules
from . import schema_v21 as s

VERSION = "replay-retrieval-2.1.0"
MAX_PAGE = 50
MAX_EVENTS = 266
MAX_OCCURRENCES = 461
BLOCKED = {
    "EC.03": "NO_AUTHORITATIVE_ACCOUNT_NAMESPACE",
    "EC.04": "NO_VERIFIED_NETWORK_SCOPE_OR_SSH_SERVER_ENDPOINT",
    "EC.05": "NO_VERIFIED_NETWORK_SCOPE_OR_HTTP_SERVER_ENDPOINT",
}
# Values only as parameters. The label, property and relationship selectors below
# are static, not caller-supplied query syntax.
EVENT_SCOPE = ("e.environment_id=$env AND e.scope_provenance_sha256=$provenance "
               "AND e.scope_status='VERIFIED_REPLAY_SCOPE' "
               "AND e.projection_version=$projection")
EVENT_RETURN = " RETURN labels(e) AS labels, properties(e) AS props"
EVENT_ORDER = " ORDER BY coalesce(e.record_time_ms,9223372036854775807), e.record_id"
ENTITY_SCOPE = "n.environment_id=$env AND n.identity_semantics='OBSERVED_LABEL' AND n.identity_scope STARTS WITH $prefix"


def _page_args(limit, offset):
    s.integer(limit, lo=1, hi=MAX_PAGE)
    s.integer(offset, hi=MAX_EVENTS + MAX_OCCURRENCES)


def _page(rows, limit, offset):
    return {"items": rows[:limit], "truncated": len(rows) > limit,
            "next_offset": offset + limit if len(rows) > limit else None,
            "order_requires_stable_target": True}


def _event_view(row):
    value = row["props"]
    return rules.Event(value["record_id"], value["record_id"], value["environment_id"],
                       rules.MAPPINGS[value["mapping_id"]][0],
                       rules.correlation_view(SimpleNamespace(event_properties=value)),
                       value["scope_status"], value.get("sensor_scope"), value.get("host_scope"),
                       value.get("account_observation_scope"))


class EvidenceReader:
    """Read-only, parameterized graph access. Not a public untrusted query endpoint."""

    event_scope = EVENT_SCOPE
    entity_scope = ENTITY_SCOPE
    max_occurrences = MAX_OCCURRENCES
    max_candidates = MAX_EVENTS

    @staticmethod
    def _page_args(limit, offset):
        _page_args(limit, offset)

    def _check_observed_filter(self, scope, source_id):
        s.require(scope is not None, "observed-value search requires explicit scope")

    def _check_scope(self, scope):
        s._replay_token(scope, self.target.environment_id, self.target.provenance_sha256)

    def __init__(self, driver, target):
        s.require(isinstance(target, p.IsolatedReplayTarget), "explicit replay target required")
        self.driver, self.target = driver, target
        self.params = {"env": target.environment_id, "provenance": target.provenance_sha256,
                       "projection": p.PROJECTION_VERSION,
                       "prefix": f"ds02:{target.environment_id}:{target.provenance_sha256}:"}

    def _read(self, fn):
        def query(tx):
            p._target_check(tx, self.target)
            return fn(tx)
        with self.driver.session(database=self.target.database) as session:
            return session.execute_read(query)

    def _rows(self, tx, query, **params):
        return [p._native(dict(row)) for row in tx.run(query, **(self.params | params))]

    def _event(self, row):
        row["labels"] = sorted(row["labels"])
        v = row["props"]
        s.validate_event(row["labels"], v)
        s.require(v["environment_id"] == self.target.environment_id and
                  v["scope_status"] == "VERIFIED_REPLAY_SCOPE" and
                  v["scope_provenance_sha256"] == self.target.provenance_sha256 and
                  v["projection_version"] == p.PROJECTION_VERSION, "event outside accepted target")
        s.digest(v["normalized_lineage_sha256"])
        s.digest(v["projection_fingerprint"])
        return row

    def _entity(self, row):
        row["labels"] = sorted(row["labels"])
        v = row["props"]
        s.validate_entity(row["labels"], v)
        s.require(v["environment_id"] == self.target.environment_id and
                  v["identity_semantics"] == "OBSERVED_LABEL", "entity outside replay target")
        s._replay_token(v["identity_scope"], self.target.environment_id, self.target.provenance_sha256)
        return row

    def events(self, *, class_uid=None, source_event_type=None, source_id=None,
               scope=None, start_ms=None, end_ms=None, status_id=None,
               observed_ip=None, observed_account=None, limit=50, offset=0):
        """Inclusive time range; exact observed values, not identity equality."""
        self._page_args(limit, offset)
        if class_uid is not None:
            s.require(type(class_uid) is int and class_uid in s.EVENT_LABELS, "unknown class")
        if source_event_type is not None:
            s.require(source_event_type in {x[1] for x in s.SOURCE_TYPES.values()}, "unknown source event type")
        if source_id is not None:
            s.canonical_uuid(source_id, 4)
        if scope is not None:
            self._check_scope(scope)
        for value in (start_ms, end_ms):
            if value is not None:
                s.integer(value, -(2**63))
        s.require(start_ms is None or end_ms is None or start_ms <= end_ms, "reversed time range")
        if status_id is not None:
            s.integer(status_id)
        for value in (observed_ip, observed_account):
            if value is not None:
                s.text(value)
                self._check_observed_filter(scope, source_id)
        params = {"class_uid": class_uid, "source_event_type": source_event_type,
                  "source_id": source_id, "scope": scope, "start_ms": start_ms,
                  "end_ms": end_ms, "status_id": status_id, "ip": observed_ip,
                  "account": observed_account, "skip": offset, "take": limit + 1}
        query = ("MATCH (e:Event) WHERE " + self.event_scope +
                 " AND ($class_uid IS NULL OR e.class_uid=$class_uid)"
                 " AND ($source_event_type IS NULL OR e.source_event_type=$source_event_type)"
                 " AND ($source_id IS NULL OR e.source_id=$source_id)"
                 " AND ($scope IS NULL OR $scope IN [e.sensor_scope,e.host_scope,e.account_observation_scope])"
                 " AND ($start_ms IS NULL OR e.record_time_ms >= $start_ms)"
                 " AND ($end_ms IS NULL OR e.record_time_ms <= $end_ms)"
                 " AND ($status_id IS NULL OR e.status_id=$status_id)"
                 " AND ($ip IS NULL OR $ip IN coalesce(e.observed_ips,[]))"
                 " AND ($account IS NULL OR $account IN coalesce(e.observed_account_labels,[]))" +
                 EVENT_RETURN + EVENT_ORDER + " SKIP $skip LIMIT $take")
        return self._read(lambda tx: _page([self._event(x) for x in self._rows(tx, query, **params)], limit, offset))

    def entities(self, *, entity_type, value=None, scope=None, limit=50, offset=0):
        """Return separate scoped entities even when their text values match."""
        self._page_args(limit, offset)
        s.require(entity_type in s.ENTITY_LABELS, "unknown entity type")
        if value is not None:
            s.text(value)
        if scope is not None:
            self._check_scope(scope)
        query = ("MATCH (n:Entity) WHERE " + self.entity_scope +
                 " AND n.entity_type=$kind AND ($value IS NULL OR n.identity_value=$value)"
                 " AND ($scope IS NULL OR n.identity_scope=$scope)"
                 " RETURN labels(n) AS labels,properties(n) AS props ORDER BY n.entity_id SKIP $skip LIMIT $take")
        return self._read(lambda tx: _page([self._entity(x) for x in self._rows(
            tx, query, kind=entity_type, value=value, scope=scope, skip=offset, take=limit + 1)], limit, offset))

    def entity_events(self, entity_id, *, role=None, limit=50, offset=0):
        """One-hop traversal, deduplicated events; occurrences available in event()."""
        s.digest(entity_id)
        self._page_args(limit, offset)
        s.require(role is None or role in s.RELATIONSHIP_TARGETS, "unknown relationship role")
        query = ("MATCH (e:Event)-[r]->(n:Entity {entity_id:$id}) WHERE " + self.event_scope + " AND " + self.entity_scope +
                 " AND ($role IS NULL OR type(r)=$role) WITH DISTINCT e" + EVENT_RETURN + EVENT_ORDER +
                 " SKIP $skip LIMIT $take")
        return self._read(lambda tx: _page([self._event(x) for x in self._rows(
            tx, query, id=entity_id, role=role, skip=offset, take=limit + 1)], limit, offset))

    def _get_event(self, tx, record_id):
        s.canonical_uuid(record_id, 5)
        rows = self._rows(tx, "MATCH (e:Event {record_id:$id}) WHERE " + self.event_scope + EVENT_RETURN + " LIMIT 2", id=record_id)
        s.require(len(rows) <= 1, "duplicate event")
        return self._event(rows[0]) if rows else None

    def event(self, record_id):
        """Event properties, all direct edge occurrences and raw reference pins."""
        def query(tx):
            event = self._get_event(tx, record_id)
            if event is None:
                return None
            rows = self._rows(tx, "MATCH (e:Event {record_id:$id})-[r]->(n:Entity) WHERE " + self.event_scope +
                              " RETURN type(r) AS type, properties(r) AS props, labels(n) AS entity_labels, "
                              "properties(n) AS entity_props ORDER BY r.rel_id LIMIT $take",
                              id=record_id, take=self.max_occurrences + 1)
            s.require(len(rows) <= self.max_occurrences, "occurrence budget exceeded")
            seen = set()
            for row in rows:
                self._entity({"labels": row["entity_labels"], "props": row["entity_props"]})
                s.validate_relationship(row["type"], event["props"], row["entity_props"], row["props"])
                s.require(row["props"]["rel_id"] not in seen, "duplicate relationship")
                seen.add(row["props"]["rel_id"])
            obs = m.strict_json(event["props"]["observations_json"])
            resolved = [o for o in obs if o["identity_status"] == "RESOLVED_OBSERVED_LABEL"]
            expected = {o["rel_id"]: o for o in resolved}
            s.require(seen == expected.keys() and len(expected) == len(resolved),
                      "event edge/observation coverage mismatch")
            for row in rows:
                rp = row["props"]
                o = expected[rp["rel_id"]]
                s.require(o["role"] == row["type"] and o["entity_id"] == row["entity_props"]["entity_id"]
                          and o["field_path"] == rp["field_path"] and o["observed_value"] == rp["observed_value"]
                          and o["qualifiers"] == {k: v for k, v in rp.items() if k not in
                                                   {"rel_id", "field_path", "observed_value", "identity_semantics"}},
                          "event edge/observation detail mismatch")
            return {"event": event, "relationships": rows, "observations": obs,
                    "raw_reference_pins": event["props"]["raw_reference_pins"],
                    "truncated": False}
        return self._read(query)

    def correlate(self, record_id, rule):
        """Forward seed: Alert/DNS -> Flow, SSH -> Audit. No all-pair production scan."""
        s.canonical_uuid(record_id, 5)
        if rule in BLOCKED:
            return {"rule": rule, "status": "BLOCKED", "reason": BLOCKED[rule], "matches": [], "truncated": False}
        seeds = {"EC.01": "alert", "EC.02": "dns", "EC.03-O": "ssh"}
        s.require(rule in seeds, "unknown correlation rule")

        def query(tx):
            seed = self._get_event(tx, record_id)
            if seed is None:
                return {"rule": rule, "status": "SEED_NOT_FOUND", "matches": [], "truncated": False}
            a = _event_view(seed)
            s.require(a.kind == seeds[rule], "unsupported seed class or direction")
            base = {"rule": rule, "rule_version": rules.RULE_VERSION, "seed": seed,
                    "matches": [], "truncated": False, "scope_semantics": "REPLAY_OBSERVATION_ONLY",
                    "time_resolution": "milliseconds",
                    "rule_fields": (["host_scope", "account_observation_scope", "sshd_pid", "audit_pid",
                                     "account_label", "src_ip", "record_time_ms"] if rule == "EC.03-O" else
                                    ["sensor_scope", "native_flow_id", "native_protocol", "protocol_num",
                                     "src_ip", "src_port", "dst_ip", "dst_port", "record_time_ms",
                                     "start_time_ms", "end_time_ms", "observations_json"])}
            if rule == "EC.03-O":
                time = rules.integer(a.payload.get("time"))
                if not a.host or not a.account_observation or time is None or any(x is None for x in (
                    rules.positive(rules.get(a.payload, "unmapped", "openssh_sshd_pid")),
                    rules.label(rules.get(a.payload, "user", "name")), rules.ip(rules.get(a.payload, "src_endpoint", "ip")),
                )):
                    return base | {"status": "INSUFFICIENT_SEED", "evaluated_candidates": 0}
                q = ("MATCH (e:Authentication:Event) WHERE " + self.event_scope +
                     " AND e.host_scope=$host AND e.account_observation_scope=$account_scope"
                     " AND e.record_time_ms >= $lo AND e.record_time_ms <= $hi AND e.mapping_id IN $kinds")
                args = {"host": a.host, "account_scope": a.account_observation, "lo": time-2000, "hi": time+2000,
                        "kinds": sorted(k for k, v in rules.MAPPINGS.items() if v[0] in rules.AUDIT_TYPES)}
                compare = rules.compare_ssh_audit
                wanted = "OBSERVATION_CANDIDATE"
            else:
                fid = rules.flow_id(a.payload)
                proto = rules.protocol(a.payload, a.kind == "alert")
                evidence = a.payload.get("evidences") if a.kind == "alert" else [a.payload]
                if (not a.sensor or fid is None or proto is None or rules.integer(a.payload.get("time")) is None
                        or not isinstance(evidence, list) or len(evidence) != 1 or rules.endpoints(evidence[0], proto) is None):
                    return base | {"status": "INSUFFICIENT_SEED", "evaluated_candidates": 0}
                q = ("MATCH (e:Event) WHERE " + self.event_scope +
                     " AND e.sensor_scope=$sensor AND e.native_flow_id=$flow AND e.class_uid=4001")
                args = {"sensor": a.sensor, "flow": fid}
                compare = rules.compare_flow
                wanted = "IDENTIFIER_MATCH_MS"
            rows = self._rows(tx, q + EVENT_RETURN + EVENT_ORDER + " LIMIT $take", **args, take=self.max_candidates + 1)
            s.require(len(rows) <= self.max_candidates, "candidate budget exceeded; no complete result")
            counts = {"NO_MATCH": 0, "INSUFFICIENT": 0, wanted: 0}
            matches = []
            for row in rows:
                b = self._event(row)
                outcome = compare(a, _event_view(b))
                counts[outcome] += 1
                if outcome == wanted:
                    matches.append({"event": b, "outcome": outcome, "reason": (
                        "same replay host/account-label scope, positive PID, username, IP and <=2000ms"
                        if rule == "EC.03-O" else "same replay sensor, exact flow ID, protocol, bidirectional tuple and interval"
                    )})
            return base | {"status": "MATCHES" if matches else "NO_MATCH_IN_RETRIEVED_CANDIDATES",
                           "matches": matches, "evaluated_candidates": len(rows), "candidate_outcomes": counts,
                           "limits": "Not causal or authoritative identity proof; candidate query excludes outside scope/time/key."}
        return self._read(query)
