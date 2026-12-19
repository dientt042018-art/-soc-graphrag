"""Read-only graph operations for trusted callers on the existing v2.1 target.

No planner, arbitrary Cypher, identity inference, or new storage. The runtime
reader retains its ownership/lock/ACK/fingerprint checks for every operation.
"""

from collections import Counter
from dataclasses import dataclass
from uuid import UUID

from soc_graphrag.modules.knowledge_graph import mapping_v21 as mapping
from soc_graphrag.modules.knowledge_graph import retrieval_v21 as base
from soc_graphrag.modules.knowledge_graph import schema_v21 as s
from soc_graphrag.modules.knowledge_graph.runtime_retrieval_v21 import (
    RuntimeEvidenceReader,
)

# Exact aggregation is deliberately bounded per request, not per graph.
MAX_AGGREGATE_EVENTS = 1000
GROUP_FIELDS = frozenset({"class_uid", "source_event_type", "source_id", "status_id", "scope_status"})


class GraphQueryLimit(ValueError):
    """The requested exact result cannot be returned within the read budget."""


@dataclass(frozen=True, slots=True)
class EventFilter:
    class_uid: int | None = None
    source_event_type: str | None = None
    source_id: str | None = None
    scope: str | None = None
    start_ms: int | None = None
    end_ms: int | None = None
    status_id: int | None = None
    observed_ip: str | None = None
    observed_account: str | None = None


# The same inclusive predicates as EvidenceReader.events; all values are bound.
_FILTER = (
    " AND ($class_uid IS NULL OR e.class_uid=$class_uid)"
    " AND ($source_event_type IS NULL OR e.source_event_type=$source_event_type)"
    " AND ($source_id IS NULL OR e.source_id=$source_id)"
    " AND ($scope IS NULL OR $scope IN [e.sensor_scope,e.host_scope,e.account_observation_scope])"
    " AND ($start_ms IS NULL OR e.record_time_ms >= $start_ms)"
    " AND ($end_ms IS NULL OR e.record_time_ms <= $end_ms)"
    " AND ($status_id IS NULL OR e.status_id=$status_id)"
    " AND ($ip IS NULL OR $ip IN coalesce(e.observed_ips,[]))"
    " AND ($account IS NULL OR $account IN coalesce(e.observed_account_labels,[]))"
)


class GraphQueryService(RuntimeEvidenceReader):
    """Keep the five accepted reader methods; add filtered expansion and counts.

    Like RuntimeEvidenceReader, use one instance per trusted caller/session and
    keep the graph stable across pages. Calls do not create a session-wide
    snapshot. No new authorization boundary is implied by this subclass.
    """

    def scoped_observations(
        self, record_id, *, scope, source_id, projection_fingerprint
    ):
        """Read only resolved observations in one verified scope of an ACKed Event."""
        s.canonical_uuid(record_id, 5)
        s.canonical_uuid(source_id, 4)
        self._check_scope(scope)
        s.digest(projection_fingerprint)
        selection = (
            "MATCH (e:Event {record_id:$id}) WHERE "
            + self.event_scope
            + " AND e.scope_status='VERIFIED_REPLAY_SCOPE' AND e.source_id=$source_id"
            " AND $scope IN [e.host_scope,e.sensor_scope,e.account_observation_scope]"
        )
        params = {"id": record_id, "scope": scope, "source_id": source_id}

        def read(tx):
            rows = self._rows(
                tx,
                selection + " RETURN e.projection_fingerprint AS fingerprint LIMIT 2",
                **params,
            )
            if not rows:
                return None
            s.require(
                len(rows) == 1 and rows[0]["fingerprint"] == projection_fingerprint,
                "scoped observation seed changed",
            )
            ack = self._ack_connection.execute(
                "SELECT fingerprint,policy_sha256,compatibility FROM graph_projection_state"
                " WHERE target_id=? AND event_id=?",
                (self.target_id, record_id),
            ).fetchone()
            s.require(
                ack is not None
                and tuple(ack)
                == (
                    projection_fingerprint,
                    self.service.artifacts.reference.sha256,
                    self.service.artifacts.compatibility,
                ),
                "scoped observation has no matching runtime ACK",
            )
            item = self.service.scope_reader.read_graph_event(
                UUID(record_id), UUID(self.environment_id), UUID(source_id)
            )
            s.require(item is not None, "missing scoped observation archive")
            prepared = self.service.projection.prepare_item(item)
            s.require(
                prepared.fingerprint == projection_fingerprint,
                "scoped observation archive differs from ACK",
            )
            snapshot = prepared.snapshot
            event = snapshot.events[0]
            entity_ids = {
                n["props"]["entity_id"]
                for n in snapshot.entities
                if n["props"]["identity_scope"] == scope
            }
            expected = {
                edge["props"]["rel_id"]: {
                    k: edge[k] for k in ("type", "entity_id", "props")
                }
                for edge in snapshot.relationships
                if edge["entity_id"] in entity_ids
            }
            links = self._rows(
                tx,
                selection
                + " AND properties(e)=$props AND size(labels(e))=size($labels)"
                " AND all(label IN labels(e) WHERE label IN $labels)"
                " OPTIONAL MATCH (e)-[r]->(n:Entity) WHERE n.environment_id=$env"
                " AND n.identity_scope=$scope AND n.identity_semantics='OBSERVED_LABEL'"
                " RETURN type(r) AS type, n.entity_id AS entity_id, properties(r) AS props LIMIT $take",
                **params,
                props=event["props"],
                labels=event["labels"],
                take=self.max_occurrences + 1,
            )
            s.require(bool(links), "scoped observation Event differs from archive")
            if len(links) > self.max_occurrences:
                raise GraphQueryLimit("SCOPED_OBSERVATION_BUDGET_EXCEEDED")
            actual = [link for link in links if link["props"] is not None]
            s.require(
                len(actual) == len(expected)
                and {link["props"]["rel_id"]: link for link in actual} == expected,
                "scoped observation relationships differ from archive",
            )
            obs = mapping.strict_json(event["props"]["observations_json"])
            return {
                "event": event,
                "observations": [o for o in obs if o.get("rel_id") in expected],
            }

        return self._read(read)

    def _filter_params(self, filters):
        f = EventFilter() if filters is None else filters
        s.require(isinstance(f, EventFilter), "expected EventFilter")
        if f.class_uid is not None:
            s.require(type(f.class_uid) is int and f.class_uid in s.EVENT_LABELS, "unknown class")
        if f.source_event_type is not None:
            s.require(isinstance(f.source_event_type, str) and f.source_event_type in
                      {x[1] for x in s.SOURCE_TYPES.values()}, "unknown source event type")
        if f.source_id is not None:
            s.canonical_uuid(f.source_id, 4)
        if f.scope is not None:
            self._check_scope(f.scope)
        for value in (f.start_ms, f.end_ms):
            if value is not None:
                s.integer(value, -(2**63))
        s.require(f.start_ms is None or f.end_ms is None or f.start_ms <= f.end_ms, "reversed time range")
        if f.status_id is not None:
            s.integer(f.status_id)
        for value in (f.observed_ip, f.observed_account):
            if value is not None:
                s.text(value)
                self._check_observed_filter(f.scope, f.source_id)
        return {"class_uid": f.class_uid, "source_event_type": f.source_event_type,
                "source_id": f.source_id, "scope": f.scope, "start_ms": f.start_ms,
                "end_ms": f.end_ms, "status_id": f.status_id,
                "ip": f.observed_ip, "account": f.observed_account}

    def _selection(self, filters, entity_id, role):
        params = self._filter_params(filters)
        s.require(role is None or (isinstance(role, str) and role in s.RELATIONSHIP_TARGETS),
                  "unknown relationship role")
        if entity_id is None:
            s.require(role is None, "role requires an entity_id")
            return "MATCH (e:Event) WHERE " + self.event_scope + _FILTER, params
        s.digest(entity_id)
        query = ("MATCH (e:Event)-[r]->(n:Entity {entity_id:$id}) WHERE " + self.event_scope +
                 " AND " + self.entity_scope + " AND ($role IS NULL OR type(r)=$role)" +
                 _FILTER + " WITH DISTINCT e")
        return query, params | {"id": entity_id, "role": role}

    def _seed(self, tx, entity_id):
        rows = self._rows(tx, "MATCH (n:Entity {entity_id:$id}) WHERE " + self.entity_scope +
                          " RETURN labels(n) AS labels,properties(n) AS props LIMIT 2", id=entity_id)
        s.require(len(rows) <= 1, "duplicate entity")
        return self._entity(rows[0]) if rows else None

    def expand_entity(self, entity_id: str, *, role=None, filters: EventFilter | None = None,
                      limit=50, offset=0):
        """One incoming hop, with distinct events and filters BEFORE pagination.

        seed=None means no visible seed. A known seed with no matching events
        has a non-null seed and an empty page. Edge occurrences are available
        via event(record_id); a shared entity alone is not proof of causality.
        """
        s.digest(entity_id)
        self._page_args(limit, offset)
        query, params = self._selection(filters, entity_id, role)

        def read(tx):
            seed = self._seed(tx, entity_id)
            rows = [] if seed is None else self._rows(
                tx, query + base.EVENT_RETURN + base.EVENT_ORDER + " SKIP $skip LIMIT $take",
                **params, skip=offset, take=limit + 1,
            )
            return base._page([self._event(row) for row in rows], limit, offset) | {"seed": seed}

        return self._read(read)

    def aggregate_events(self, *, filters: EventFilter | None = None, group_by: str | None = None,
                         entity_id: str | None = None, role=None, max_events=MAX_AGGREGATE_EVENTS):
        """Exact count/group-by of selected visible, ACK-verified graph events.

        A single locked read verifies every selected Event before counting.
        No unchecked Cypher count, no counting of relationship occurrences,
        no partial number on overflow. Missing group values stay null. This
        counts matching projected evidence, NOT all logs or unobserved events.
        It is not a replacement for verify-target's whole-graph audit.
        """
        s.integer(max_events, lo=1, hi=MAX_AGGREGATE_EVENTS)
        s.require(group_by is None or (isinstance(group_by, str) and group_by in GROUP_FIELDS),
                  "unsupported group field")
        query, params = self._selection(filters, entity_id, role)

        def read(tx):
            seed = self._seed(tx, entity_id) if entity_id is not None else None
            rows = [] if entity_id is not None and seed is None else self._rows(
                tx, query + base.EVENT_RETURN + base.EVENT_ORDER + " LIMIT $take",
                **params, take=max_events + 1,
            )
            if len(rows) > max_events:
                raise GraphQueryLimit("AGGREGATE_EVENT_BUDGET_EXCEEDED")
            checked = [self._event(row) for row in rows]
            groups = []
            if group_by is not None:
                counts = Counter(row["props"].get(group_by) for row in checked)
                groups = [{"value": value, "count": count} for value, count in
                          sorted(counts.items(), key=lambda pair: (pair[0] is None, pair[0]))]
            return {"count": len(checked), "group_by": group_by, "groups": groups,
                    "seed": seed, "complete": True, "coverage": "MATCHING_PROJECTED_EVENTS"}

        return self._read(read)
