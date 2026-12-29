"""Read-only graph operations for trusted callers on the existing v2.1 target.

No planner, arbitrary Cypher, identity inference, or new storage. The runtime
reader retains its ownership/lock/ACK/fingerprint checks for every operation.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from json import dumps
from operator import eq, ge, gt, le, lt, ne
from uuid import UUID

from soc_graphrag.modules.knowledge_graph import mapping_v21 as mapping
from soc_graphrag.modules.knowledge_graph import projection_v21 as projection
from soc_graphrag.modules.knowledge_graph import retrieval_v21 as base
from soc_graphrag.modules.knowledge_graph import schema_v21 as s
from soc_graphrag.modules.knowledge_graph.runtime_retrieval_v21 import (
    RuntimeEvidenceReader,
)

from .exploration import TEMPLATES, related_groups

# Exact aggregation is deliberately bounded per request, not per graph.
MAX_AGGREGATE_EVENTS = 1000
AGGREGATE_SCAN_LIMIT = 10_000
AGGREGATE_BATCH_SIZE = 250
AGGREGATE_VALUE_LIMIT = 100_000
SUBGRAPH_NODE_LIMIT = 1000
SUBGRAPH_EDGE_LIMIT = 3000
GROUP_FIELDS = frozenset({"class_uid", "source_event_type", "source_id", "status_id", "scope_status"})


class StaleProjection(ValueError):
    """Verified projection differs from the supplied pin."""


class GraphQueryLimit(ValueError):
    """The requested exact result cannot be returned within the read budget."""


@dataclass(frozen=True, slots=True)
class EventPropertyFilter:
    property: str
    operator: str
    value: int | str


@dataclass(frozen=True, slots=True)
class EventEntityFilter:
    entity_type: str
    value: str
    role: str | None = None


_NUMERIC_PROPERTIES = {
    "severity_id": 2**63 - 1, "src_port": 65535, "dst_port": 65535,
    "protocol_num": 255, "response_code": 2**63 - 1,
}
_TEXT_PROPERTIES = frozenset({"native_protocol", "http_method", "auth_method"})
_COMPARISONS = {"=": eq, "<>": ne, "<": lt, "<=": le, ">": gt, ">=": ge}
_AGGREGATE_NUMERIC_FIELDS = _NUMERIC_PROPERTIES.keys() | {
    "total_bytes", "total_packets", "response_bytes",
}
_AGGREGATE_FIELDS = GROUP_FIELDS | _AGGREGATE_NUMERIC_FIELDS | _TEXT_PROPERTIES
_ENTITY_FIELDS = {"entity_id", "entity_value"}
_NUMERIC_AGGREGATES = {"SUM": sum, "AVG": lambda values: sum(values) / len(values),
                       "MIN": min, "MAX": max}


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
    # Separate dimensions are intersected; values within a dimension are alternatives.
    source_ids: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ()
    property_filters: tuple[EventPropertyFilter, ...] = ()
    entity_filters: tuple[EventEntityFilter, ...] = ()


def matches_event_properties(props: dict, filters: EventFilter) -> bool:
    return all(
        type(value := props.get(item.property)) is type(item.value)
        and _COMPARISONS[item.operator](value, item.value)
        for item in filters.property_filters
    )


# The same inclusive predicates as EvidenceReader.events; all values are bound.
_FILTER = (
    " AND ($class_uid IS NULL OR e.class_uid=$class_uid)"
    " AND ($source_event_type IS NULL OR e.source_event_type=$source_event_type)"
    " AND ($source_id IS NULL OR e.source_id=$source_id)"
    " AND (size($source_ids)=0 OR e.source_id IN $source_ids)"
    " AND ($scope IS NULL OR $scope IN [e.sensor_scope,e.host_scope,e.account_observation_scope])"
    " AND (size($scopes)=0 OR any(scope IN $scopes WHERE"
    " scope IN [e.sensor_scope,e.host_scope,e.account_observation_scope]))"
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

    def _filter_params(self, filters, *, extended=False):
        f = EventFilter() if filters is None else filters
        s.require(isinstance(f, EventFilter), "expected EventFilter")
        s.require(extended or not (f.property_filters or f.entity_filters),
                  "extended filters require FindEvents, ExpandEntity or AggregateEvents")
        if f.class_uid is not None:
            s.require(type(f.class_uid) is int and f.class_uid in s.EVENT_LABELS, "unknown class")
        if f.source_event_type is not None:
            s.require(isinstance(f.source_event_type, str) and f.source_event_type in
                      {x[1] for x in s.SOURCE_TYPES.values()}, "unknown source event type")
        if f.source_id is not None:
            s.canonical_uuid(f.source_id, 4)
        if f.scope is not None:
            self._check_scope(f.scope)
        s.require(len(f.source_ids) <= 128 and len(f.scopes) <= 128, "filter set too large")
        for source_id in f.source_ids:
            s.canonical_uuid(source_id, 4)
        for scope in f.scopes:
            self._check_scope(scope)
        for value in (f.start_ms, f.end_ms):
            if value is not None:
                s.integer(value, -(2**63))
        s.require(f.start_ms is None or f.end_ms is None or f.start_ms <= f.end_ms, "reversed time range")
        if f.status_id is not None:
            s.integer(f.status_id)
        for value in (f.observed_ip, f.observed_account):
            if value is not None:
                s.text(value)
        return {"class_uid": f.class_uid, "source_event_type": f.source_event_type,
                "source_id": f.source_id, "scope": f.scope, "start_ms": f.start_ms,
                "end_ms": f.end_ms, "status_id": f.status_id,
                "source_ids": list(f.source_ids), "scopes": list(f.scopes),
                "ip": f.observed_ip, "account": f.observed_account}

    def _selection(self, filters, entity_id, role, *, extended=False, seed_scope=None):
        params = self._filter_params(filters, extended=extended)
        s.require(role is None or (isinstance(role, str) and role in s.RELATIONSHIP_TARGETS),
                  "unknown relationship role")
        if entity_id is None:
            s.require(role is None, "role requires an entity_id")
            query = "MATCH (e:Event) WHERE " + self.event_scope
        else:
            s.digest(entity_id)
            query = ("MATCH (e:Event)-[r]->(n:Entity {entity_id:$id}) WHERE " + self.event_scope +
                     " AND " + self.entity_scope + " AND ($role IS NULL OR type(r)=$role)")
            params.update(id=entity_id, role=role)
            if seed_scope is not None:
                query += (" AND n.identity_scope=$seed_scope"
                          " AND $seed_scope IN [e.sensor_scope,e.host_scope,e.account_observation_scope]")
                params["seed_scope"] = seed_scope
        query += _FILTER
        if extended:
            query, params = self._extended_selection(query, params, filters)
        if entity_id is not None:
            query += " WITH DISTINCT e"
        return query, params

    def _seed(self, tx, entity_id, *, scope=None, scopes=()):
        rows = self._rows(
            tx, "MATCH (n:Entity {entity_id:$id}) WHERE " + self.entity_scope +
            " AND ($scope IS NULL OR n.identity_scope=$scope)"
            " AND (size($scopes)=0 OR n.identity_scope IN $scopes)"
            " RETURN labels(n) AS labels,properties(n) AS props LIMIT 2",
            id=entity_id, scope=scope, scopes=list(scopes),
        )
        s.require(len(rows) <= 1, "duplicate entity")
        return self._entity(rows[0]) if rows else None

    def _extended_selection(self, query, params, filters):
        s.require(isinstance(filters.property_filters, tuple) and isinstance(filters.entity_filters, tuple)
                  and len(filters.property_filters) <= 16 and len(filters.entity_filters) <= 16,
                  "invalid extended filter set")
        for index, item in enumerate(filters.property_filters):
            s.require(isinstance(item, EventPropertyFilter) and isinstance(item.property, str)
                      and isinstance(item.operator, str) and item.operator in _COMPARISONS,
                      "invalid Event property filter")
            if item.property in _NUMERIC_PROPERTIES:
                s.integer(item.value, hi=_NUMERIC_PROPERTIES[item.property])
            else:
                s.require(item.property in _TEXT_PROPERTIES and item.operator in {"=", "<>"},
                          "unsupported Event property or operator")
                s.text(item.value)
            # Operator comes from the closed allowlist. Property name and value are parameters.
            query += f" AND e[$property_{index}] {item.operator} $value_{index}"
            params.update({f"property_{index}": item.property, f"value_{index}": item.value})
        for index, item in enumerate(filters.entity_filters):
            s.require(isinstance(item, EventEntityFilter) and isinstance(item.entity_type, str)
                      and item.entity_type in s.ENTITY_LABELS, "unknown entity type")
            s.text(item.value)
            s.require(item.role is None or (isinstance(item.role, str)
                      and item.entity_type in s.RELATIONSHIP_TARGETS.get(item.role, ())),
                      "relationship role does not match entity type")
            # Event authorization is already applied by _FILTER. Account identity
            # belongs to the Event's account observation scope, not its host scope.
            identity_scope = (
                " AND n.identity_scope=e.account_observation_scope"
                if item.entity_type == "Account"
                else " AND ($scope IS NULL OR n.identity_scope=$scope)"
                     " AND (size($scopes)=0 OR n.identity_scope IN $scopes)"
            )
            query += (
                " AND EXISTS { MATCH (e)-[link]->(n:Entity) WHERE " + self.entity_scope
                + f" AND n.entity_type=$entity_type_{index} AND n.identity_value=$entity_value_{index}"
                + f" AND ($entity_role_{index} IS NULL OR type(link)=$entity_role_{index})"
                + identity_scope + " }"
            )
            params.update({f"entity_type_{index}": item.entity_type,
                           f"entity_value_{index}": item.value, f"entity_role_{index}": item.role})
        return query, params

    def find_events(self, filters: EventFilter, *, limit: int, offset: int):
        """Search observed values in the trusted caller's Event selection."""
        self._page_args(limit, offset)
        filters = EventFilter() if filters is None else filters
        query, params = self._selection(filters, None, None, extended=True)

        def read(tx):
            rows = self._rows(
                tx, query + base.EVENT_RETURN + base.EVENT_ORDER + " SKIP $skip LIMIT $take",
                **params, skip=offset, take=limit + 1,
            )
            checked = [self._event(row) for row in rows]
            s.require(not filters.property_filters
                      or all(matches_event_properties(row["props"], filters) for row in checked),
                      "Event does not satisfy property filters")
            return base._page(checked, limit, offset)

        return self._read(read)

    def expand_entity(self, entity_id: str, *, role=None, filters: EventFilter | None = None,
                      limit=50, offset=0, seed_scope=None):
        """One incoming hop, with distinct events and filters BEFORE pagination.

        seed=None means no visible seed. A known seed with no matching events
        has a non-null seed and an empty page. Edge occurrences are available
        via event(record_id); a shared entity alone is not proof of causality.
        """
        s.digest(entity_id)
        self._page_args(limit, offset)
        filters = EventFilter() if filters is None else filters
        if seed_scope is not None:
            self._check_scope(seed_scope)
        query, params = self._selection(filters, entity_id, role, extended=True, seed_scope=seed_scope)

        def read(tx):
            seed = self._seed(tx, entity_id, scope=seed_scope)
            rows = [] if seed is None else self._rows(
                tx, query + base.EVENT_RETURN + base.EVENT_ORDER + " SKIP $skip LIMIT $take",
                **params, skip=offset, take=limit + 1,
            )
            checked = [self._event(row) for row in rows]
            s.require(not filters.property_filters
                      or all(matches_event_properties(row["props"], filters) for row in checked),
                      "Event does not satisfy property filters")
            return base._page(checked, limit, offset) | {"seed": seed}

        return self._read(read)

    def aggregate_events(self, *, filters: EventFilter | None = None, group_by: str | None = None,
                         entity_id: str | None = None, role=None, max_events=MAX_AGGREGATE_EVENTS,
                         operation="COUNT", field=None, metric_role=None, group_role=None,
                         group_order="KEY_ASC", group_limit=None,
                         metric_entity_type=None, group_entity_type=None, include_entity_seeds=False):
        """Aggregate ACK-verified records in bounded batches in one locked read."""
        s.integer(max_events, lo=1, hi=AGGREGATE_SCAN_LIMIT)
        s.require(isinstance(operation, str)
                  and operation in {"COUNT", "COUNT_DISTINCT", *_NUMERIC_AGGREGATES},
                  "unsupported aggregate operation")
        for selected, selected_role in ((field, metric_role), (group_by, group_role)):
            s.require(selected is None or (isinstance(selected, str)
                      and selected in _AGGREGATE_FIELDS | _ENTITY_FIELDS),
                      "unsupported aggregate field")
            s.require(
                isinstance(selected_role, str) and selected_role in s.RELATIONSHIP_TARGETS
                if selected in _ENTITY_FIELDS else selected_role is None,
                "entity aggregate fields require a supported relationship role",
            )
        for entity_type, entity_role in ((metric_entity_type, metric_role), (group_entity_type, group_role)):
            s.require(entity_type is None or (isinstance(entity_type, str)
                      and entity_type in s.RELATIONSHIP_TARGETS.get(entity_role, ())),
                      "aggregate entity type does not match relationship role")
        s.require(operation not in _NUMERIC_AGGREGATES or field in _AGGREGATE_NUMERIC_FIELDS,
                  "numeric aggregate requires a projected integer field")
        s.require(group_order in ("KEY_ASC", "KEY_DESC", "VALUE_ASC", "VALUE_DESC"),
                  "unsupported group order")
        if group_limit is not None:
            s.integer(group_limit, lo=1, hi=AGGREGATE_SCAN_LIMIT)
        s.require(group_by is not None or (group_limit is None and group_order == "KEY_ASC"),
                  "group sorting and limits require group_by")
        filters = EventFilter() if filters is None else filters
        query, params = self._selection(filters, entity_id, role, extended=True)
        extended = (operation != "COUNT" or field is not None
                    or group_by is not None and group_by not in GROUP_FIELDS
                    or group_limit is not None or group_order != "KEY_ASC")

        def calculate(values):
            if operation == "COUNT":
                return len(values)
            if operation == "COUNT_DISTINCT":
                return len(set(values))
            return _NUMERIC_AGGREGATES[operation](values) if values else None

        def entity_values(entities, field):
            key = "entity_id" if field == "entity_id" else "identity_value"
            return {entity[key] for entity in entities}

        def read(tx):
            seed = (self._seed(tx, entity_id, scope=filters.scope, scopes=filters.scopes)
                    if entity_id is not None else None)
            seen = set()
            values = []
            group_values = defaultdict(list)
            group_counts = defaultdict(int)
            group_seeds = defaultdict(dict)
            seed_count = 0
            contributions = 0
            if entity_id is None or seed is not None:
                for offset in range(0, max_events + 1, AGGREGATE_BATCH_SIZE):
                    take = min(AGGREGATE_BATCH_SIZE, max_events + 1 - offset)
                    rows = self._rows(tx, query + base.EVENT_RETURN + base.EVENT_ORDER
                                      + " SKIP $skip LIMIT $take", **params, skip=offset, take=take)
                    if offset + len(rows) > max_events:
                        raise GraphQueryLimit("AGGREGATE_EVENT_BUDGET_EXCEEDED")
                    for row in rows:
                        props = row["props"]
                        record_id = props["record_id"]
                        s.require(record_id not in seen, "duplicate Event in aggregate scan")
                        seen.add(record_id)
                        s.require(matches_event_properties(props, filters),
                                  "Event does not satisfy property filters")
                        if metric_role is not None or group_role is not None:
                            snapshot = self._verified_record(row)
                            entities = {
                                entity["entity_id"]: entity
                                for entity in (node["props"] for node in snapshot.entities)
                                if (
                                    entity["identity_scope"] == props.get("account_observation_scope")
                                    if entity["entity_type"] == "Account"
                                    else
                                    (filters.scope is None or entity["identity_scope"] == filters.scope)
                                    and (not filters.scopes or entity["identity_scope"] in filters.scopes)
                                )
                            }
                            links = defaultdict(list)
                            for edge in snapshot.relationships:
                                if edge["entity_id"] in entities:
                                    links[edge["type"]].append(entities[edge["entity_id"]])
                        else:
                            self._event(row)
                            links = {}
                        metric_entities = [entity for entity in links.get(metric_role, ())
                                           if metric_entity_type is None or entity["entity_type"] == metric_entity_type]
                        group_entities = [entity for entity in links.get(group_role, ())
                                          if group_entity_type is None or entity["entity_type"] == group_entity_type]
                        metrics = (
                            entity_values(metric_entities, field)
                            if metric_role is not None
                            else {record_id if field is None else props.get(field)} - {None}
                        )
                        keys = (
                            entity_values(group_entities, group_by)
                            if group_role is not None
                            else {props.get(group_by)} if group_by is not None else set()
                        )
                        contributions += (1 + len(keys)) * (1 + len(metrics))
                        if contributions > AGGREGATE_VALUE_LIMIT:
                            raise GraphQueryLimit("AGGREGATE_VALUE_BUDGET_EXCEEDED")
                        values.extend(metrics)
                        per_key = defaultdict(set)
                        if (group_role is not None and group_role == metric_role
                            and (metric_entity_type is None or group_entity_type is None
                                 or metric_entity_type == group_entity_type)):
                            group_field = "entity_id" if group_by == "entity_id" else "identity_value"
                            metric_field = "entity_id" if field == "entity_id" else "identity_value"
                            metric_ids = {entity["entity_id"] for entity in metric_entities}
                            for entity in group_entities:
                                bucket = per_key[entity[group_field]]
                                if entity["entity_id"] in metric_ids:
                                    bucket.add(entity[metric_field])
                        if include_entity_seeds and group_role is not None:
                            group_field = "entity_id" if group_by == "entity_id" else "identity_value"
                            for entity in group_entities:
                                key = entity[group_field]
                                if key is None:
                                    continue
                                eid = entity["entity_id"]
                                if eid not in group_seeds[key]:
                                    seed_count += 1
                                    if seed_count > AGGREGATE_VALUE_LIMIT:
                                        raise GraphQueryLimit("AGGREGATE_SEED_BUDGET_EXCEEDED")
                                group_seeds[key][eid] = {k: entity[k] for k in (
                                    "entity_id", "entity_type", "identity_scope", "environment_id", "identity_value"
                                )}
                        for key in keys:
                            group_counts[key] += 1
                            group_values[key].extend(per_key.get(key, metrics))
                    if len(rows) < take:
                        break
            groups = [{"value": key, "count": group_counts[key]} for key in
                      sorted(group_counts, key=lambda key: (key is None, key))]
            if extended:
                for group in groups:
                    group["metric_value"] = calculate(group_values[group["value"]])
            if group_order == "KEY_DESC":
                groups.reverse()
            elif group_order.startswith("VALUE"):
                groups.sort(key=lambda g: (g["metric_value"] is None,
                                            (g["metric_value"] or 0) *
                                            (-1 if group_order == "VALUE_DESC" else 1)))
            result = {"count": len(seen), "group_by": group_by, "groups": groups[:group_limit],
                      "seed": seed, "complete": True, "coverage": "MATCHING_PROJECTED_EVENTS"}
            if include_entity_seeds:
                for group in result["groups"]:
                    seeds = group_seeds.get(group["value"], {})
                    group["entity_seeds"] = [seeds[k] for k in sorted(seeds)]
            if extended:
                result.update(operation=operation, field=field, metric_role=metric_role,
                              group_role=group_role, metric_value=calculate(values),
                              group_count=len(groups), groups_truncated=len(groups) > len(result["groups"]))
                if metric_entity_type is not None:
                    result["metric_entity_type"] = metric_entity_type
                if group_entity_type is not None:
                    result["group_entity_type"] = group_entity_type
            return result

        return self._read(read)

    def overview(self):
        def read(tx):
            return {
                "events": self._rows(tx, "MATCH (e:Event) WHERE " + self.event_scope +
                    " RETURN e.source_event_type AS kind, count(*) AS count ORDER BY kind"),
                "entities": self._rows(tx, "MATCH (n:Entity) WHERE " + self.entity_scope +
                    " RETURN n.entity_type AS kind, count(*) AS count ORDER BY kind"),
                "relationships": self._rows(tx, "MATCH (e:Event)-[r]->(n:Entity) WHERE " +
                    self.event_scope + " AND " + self.entity_scope +
                    " RETURN e.source_event_type AS source, n.entity_type AS target,"
                    " type(r) AS kind, count(*) AS count ORDER BY source,target,kind"),
            }

        return self._read(read)

    def visualization(self, *, filters, record_ids=(), entity_ids=()):
        """Bounded display projection from one locked Neo4j transaction."""
        for record_id in record_ids:
            s.canonical_uuid(record_id, 5)
        for entity_id in entity_ids:
            s.digest(entity_id)
        selection, params = self._selection(filters, None, None)
        selection += (
            " AND (size($ids)=0 OR e.record_id IN $ids)"
            " AND (size($seeds)=0 OR EXISTS { MATCH (e)-->(seed:Entity)"
            " WHERE seed.entity_id IN $seeds AND seed.environment_id=$env })"
        )
        params.update(ids=list(record_ids), seeds=list(entity_ids))

        def read(tx):
            seeds = self._rows(
                tx, "MATCH (n:Entity) WHERE " + self.entity_scope +
                " AND n.entity_id IN $seeds RETURN labels(n) AS labels, properties(n) AS props",
                **params,
            ) if entity_ids else []
            entities = {row["props"]["entity_id"]: self._entity(row) for row in seeds}
            s.require(len(entities) == len(entity_ids), "entity seed is outside runtime scope")
            counts = self._rows(
                tx, selection + " OPTIONAL MATCH (e)-[r]-(n) "
                " RETURN count(DISTINCT e) AS events, count(r) AS edges, count(DISTINCT n) AS entities, "
                " size([id IN collect(DISTINCT CASE WHEN n.entity_id IN $seeds THEN n.entity_id END) | id]) AS seeds",
                **params,
            )[0]
            events = self._rows(
                tx, selection + base.EVENT_RETURN + base.EVENT_ORDER + " LIMIT $take",
                **params, take=SUBGRAPH_NODE_LIMIT,
            )
            out_events, edges = self._project(tx, events, entities)
            total = {"nodes": counts["events"] + counts["entities"] + len(seeds) - counts["seeds"],
                     "relationships": counts["edges"]}
            complete = len(out_events) + len(entities) == total["nodes"] and len(edges) == total["relationships"]
            return {"events": out_events, "entities": list(entities.values()), "relationships": edges,
                    "total": total, "complete": complete}

        return self._read(read)

    def _project(self, tx, events, entities, *, exact=False, grouping=False, statuses=None):
        """Verify full occurrences before limiting publication to selected endpoints."""
        edge_budget = AGGREGATE_SCAN_LIMIT if exact else SUBGRAPH_EDGE_LIMIT
        ids = [row["props"]["record_id"] for row in events]
        if exact and ids:
            degree = self._rows(tx, "MATCH (e:Event) WHERE e.record_id IN $ids "
                                "RETURN sum(COUNT { (e)--() }) AS work", ids=ids)[0]["work"]
            if degree > edge_budget:
                raise GraphQueryLimit()
        ack = {}
        links = []
        if ids:
            ack = {row[0]: tuple(row)[1:] for row in self._ack_connection.execute(
                "SELECT event_id,fingerprint,policy_sha256,compatibility FROM graph_projection_state "
                "WHERE target_id=? AND event_id IN (SELECT value FROM json_each(?))",
                (self.target_id, dumps(ids)),
            )}
            links = self._rows(
                tx,
                "UNWIND range(0,size($records)-1) AS i "
                "MATCH (a:Event {record_id:$records[i]})-[r]-(b) "
                "RETURN i, type(r) AS type, startNode(r)=a AS outgoing, labels(b) AS labels, "
                "properties(b) AS entity, properties(r) AS props ORDER BY i, r.rel_id LIMIT $take",
                records=ids, take=edge_budget + 1,
            )
        by_event = {}
        for link in links:
            by_event.setdefault(link["i"], []).append(link)
        if exact and len(links) > edge_budget:
            raise GraphQueryLimit()
        cutoff = links[-1]["i"] if len(links) > edge_budget else len(events)
        out_events, edges = [], []
        for i, event in enumerate(events[:cutoff]):
            try:
                event["labels"] = sorted(event["labels"])
                props = event["props"]
                record_id = props["record_id"]
                s.validate_event(event["labels"], props)
                fingerprint = s.digest(props["projection_fingerprint"])
                s.require(ack.get(record_id) == (
                    fingerprint, self.service.artifacts.reference.sha256, self.service.artifacts.compatibility,
                ), "Event has no matching runtime ACK")
                neighborhood, occurrences = {}, {}
                for link in by_event.get(i, ()):
                    s.require(link["outgoing"] is True, "unexpected incoming Event edge")
                    entity = self._entity({"labels": link["labels"], "props": link["entity"]})
                    eid, rid = entity["props"]["entity_id"], link["props"]["rel_id"]
                    s.validate_relationship(link["type"], props, entity["props"], link["props"])
                    s.require(rid not in occurrences and neighborhood.get(eid, entity) == entity,
                              "duplicate edge or entity conflict")
                    neighborhood[eid] = entity
                    occurrences[rid] = {"record_id": record_id, "entity_id": eid,
                                        "type": link["type"], "props": link["props"]}
                # Same canonical runtime fingerprint contract as _read_record.
                record_props = {key: value for key, value in props.items() if key != "projection_fingerprint"}
                s.require(fingerprint == projection._hash({
                    "event": record_props, "labels": event["labels"],
                    "entities": [neighborhood[key] for key in sorted(neighborhood)],
                    "relationships": [occurrences[key] for key in sorted(occurrences)],
                }), "record fingerprint mismatch")
                s.require(props["scope_status"] != "MISSING_SCOPE" or not occurrences, "unscoped Event has edges")
                if exact and not grouping:
                    for key in neighborhood.keys() & entities.keys():
                        s.require(entities[key] == neighborhood[key], "entity conflict")
                    occurrences = {key: edge for key, edge in occurrences.items() if edge["entity_id"] in entities}
                    neighborhood = {}
                if not grouping and len(out_events) + 1 + len(entities.keys() | neighborhood.keys()) > SUBGRAPH_NODE_LIMIT:
                    break
                entities.update(neighborhood)
                if statuses is not None:
                    if statuses[record_id] != fingerprint:
                        statuses[record_id] = "stale"
                        continue
                    statuses[record_id] = "resolved"
                edges.extend(occurrences.values())
                out_events.append({"labels": event["labels"], "props": {
                    key: value for key, value in props.items()
                    if key not in {"observations_json", "raw_reference_pins", "record_time"}
                }})
            except s.SchemaV21Error:
                if statuses is None:
                    raise
        return out_events, edges

    def _event_rows(self, tx, pins):
        rows = self._rows(tx, "MATCH (e:Event) WHERE " + self.event_scope +
                          " AND e.record_id IN $ids" + base.EVENT_RETURN, ids=list(pins)) if pins else []
        by_id = {row["props"]["record_id"]: row for row in rows}
        s.require(len(rows) == len(pins) and by_id.keys() == pins.keys(), "unavailable")
        return [by_id[key] for key in pins]

    def _resolve(self, tx, pins, entity_ids):
        events = self._event_rows(tx, pins)
        seeds = self._rows(tx, "MATCH (n:Entity) WHERE " + self.entity_scope +
                           " AND n.entity_id IN $ids RETURN labels(n) AS labels, properties(n) AS props",
                           ids=list(entity_ids)) if entity_ids else []
        entities = {row["props"]["entity_id"]: self._entity(row) for row in seeds}
        s.require(len(seeds) == len(entities) == len(entity_ids) and entities.keys() == set(entity_ids),
                  "unavailable")
        verified, edges = self._project(tx, events, entities, exact=True)
        if len(verified) != len(events) or len(edges) > SUBGRAPH_EDGE_LIMIT:
            raise GraphQueryLimit()
        for row in verified:
            props = row["props"]
            pin = pins.get(props["record_id"])
            if pin is not None and pin != props["projection_fingerprint"]:
                raise StaleProjection()
        return {"events": verified, "entities": list(entities.values()), "relationships": edges,
                "complete": True, "next_offset": None, "coverage": "INDUCED", "reason": "RESOLVED"}

    def resolve_evidence(self, records, entity_ids):
        """records maps canonical Event IDs to optional expected fingerprints."""
        s.require(0 < len(records) + len(entity_ids) <= SUBGRAPH_NODE_LIMIT, "invalid batch")
        for key, pin in records.items():
            s.canonical_uuid(key, 5)
            if pin is not None:
                s.digest(pin)
        for key in entity_ids:
            s.digest(key)

        return self._read(lambda tx: self._resolve(tx, records, entity_ids))

    def _activity_ids(self, tx, key, role, filters):
        query, params = self._selection(filters, key, role)
        degree = None if key is None else self._rows(tx, "MATCH (n:Entity {entity_id:$id}) RETURN COUNT { (n)--() } AS degree",
                            id=key)[0]["degree"]
        if degree is None or degree > AGGREGATE_SCAN_LIMIT:
            # Bound the index slice *before* adjacency expansion or post-filtering.
            if filters is None or filters.class_uid is None or None in (filters.start_ms, filters.end_ms):
                raise GraphQueryLimit()
            candidates = self._rows(
                tx, "MATCH (e:Event) USING INDEX e:Event(environment_id,class_uid,record_time_ms) "
                "WHERE e.environment_id=$env AND e.class_uid=$class_uid "
                "AND $start_ms <= e.record_time_ms <= $end_ms "
                "RETURN e.record_id AS id, COUNT { (e)--() } AS work LIMIT $cap",
                **params, cap=AGGREGATE_SCAN_LIMIT + 1,
            )
            if len(candidates) > AGGREGATE_SCAN_LIMIT or sum(r["work"] for r in candidates) > AGGREGATE_SCAN_LIMIT:
                raise GraphQueryLimit()
            params["slice"] = [r["id"] for r in candidates]
            query = ("UNWIND $slice AS rid MATCH (e:Event {record_id:rid}) WHERE " + self.event_scope +
                     _FILTER)
            if key is not None:
                query += (" AND EXISTS { MATCH (e)-[r]->(n:Entity) WHERE n.entity_id=$id AND "
                          + self.entity_scope + " AND type(r)=$role }")
            query += " WITH DISTINCT e"
        return [r["id"] for r in self._rows(tx, query + " RETURN e.record_id AS id" + base.EVENT_ORDER, **params)]

    def related_entities(self, seed_id, template_id, filters, limit, offset, related_id=None):
        self._page_args(limit, offset)
        s.digest(seed_id)
        template = TEMPLATES[template_id]
        s.require(filters.source_event_type is None or filters.source_event_type in template.event_types,
                  "unsupported Event type")
        filters = replace(filters, class_uid=template.class_uid)
        if related_id is not None:
            return self.shared_events(seed_id, related_id, template.seed_role, template.related_role,
                                      filters, limit, offset)

        def read(tx):
            seed = self._seed(tx, seed_id)
            s.require(seed and seed["props"]["entity_type"] == template.seed_type, "invalid seed")
            ids = self._activity_ids(tx, seed_id, template.seed_role, filters)
            if len(ids) > MAX_AGGREGATE_EVENTS:
                raise GraphQueryLimit()
            entities = {}
            events, edges = self._project(tx, self._event_rows(tx, dict.fromkeys(ids)), entities,
                                          exact=True, grouping=True)
            s.require({r["record_id"] for r in edges if r["entity_id"] == seed_id
                       and r["type"] == template.seed_role} == set(ids), "missing seed occurrence")
            groups = related_groups(template, seed_id, events, entities, edges)
            return {"groups": groups[offset:offset + limit], "group_count": len(groups), "event_count": len(ids),
                    "complete": True, "coverage": "EXACT_GROUPS", "offset": offset,
                    "next_offset": offset + limit if offset + limit < len(groups) else None,
                    "reason": "FOUND" if groups else "EMPTY"}

        return self._read(read)

    def shared_events(self, left, right, left_role, right_role, filters, limit, offset):
        self._page_args(limit, offset)
        s.digest(left)
        s.digest(right)
        s.require(left != right and left_role in s.RELATIONSHIP_TARGETS and right_role in s.RELATIONSHIP_TARGETS,
                  "invalid endpoints")
        s.require(offset <= AGGREGATE_SCAN_LIMIT, "invalid offset")
        if filters and (filters.observed_ip or filters.observed_account):
            self._check_observed_filter(filters.scope, filters.source_id)

        def read(tx):
            # Intersect two bounded lists, avoiding expansion from every intermediate Event.
            sides = []
            for key, role in ((left, left_role), (right, right_role)):
                seed = self._seed(tx, key)
                s.require(seed and seed["props"]["entity_type"] in s.RELATIONSHIP_TARGETS[role], "invalid seed")
                sides.append(self._activity_ids(tx, key, role, filters))
            right_ids = set(sides[1])
            shared = [key for key in sides[0] if key in right_ids]
            result = self._resolve(tx, dict.fromkeys(shared[offset:offset + limit]), [left, right])
            roles = {(left, left_role), (right, right_role)}
            result["relationships"] = [edge for edge in result["relationships"]
                                       if (edge["entity_id"], edge["type"]) in roles]
            witnessed = defaultdict(set)
            for edge in result["relationships"]:
                witnessed[edge["record_id"]].add((edge["entity_id"], edge["type"]))
            s.require(all(witnessed[row["props"]["record_id"]] == roles for row in result["events"]),
                      "missing witness")
            more = len(shared) > offset + limit
            result.update(coverage="DISTINCT_EVENT_PAGE", offset=offset, complete=not more and offset == 0,
                          next_offset=offset + limit if more else None,
                          reason="MORE" if more else "LAST_PAGE" if offset else "FOUND" if shared else "EMPTY")
            return result

        return self._read(read)

    def timeline(self, *, source_event_type, from_ms, to_exclusive_ms, bucket_ms, bucket=None,
                 source_id=None, scope=None, offset=0, limit=25):
        self._page_args(limit, offset)
        count = (to_exclusive_ms - from_ms + bucket_ms - 1) // bucket_ms
        s.require(from_ms < to_exclusive_ms and 0 < count <= 200 and
                  (bucket is None or 0 <= bucket < count), "invalid window")
        uid = next(c for c, name in s.SOURCE_TYPES.values() if name == source_event_type)
        start = from_ms if bucket is None else from_ms + bucket * bucket_ms
        end = to_exclusive_ms if bucket is None else min(start + bucket_ms, to_exclusive_ms)
        filters = EventFilter(class_uid=uid, source_event_type=source_event_type, source_id=source_id,
                              scope=scope, start_ms=start, end_ms=end - 1)

        def read(tx):
            ids = self._activity_ids(tx, None, None, filters)
            if len(ids) > MAX_AGGREGATE_EVENTS:
                raise GraphQueryLimit()
            events, _ = self._project(tx, self._event_rows(tx, dict.fromkeys(ids)), {}, exact=True)
            result = dict(from_ms=start, to_exclusive_ms=end, anchor_ms=from_ms, bucket_ms=bucket_ms,
                          unknown_time="NOT_CHECKED", total=len(events), complete=True, next_offset=None,
                          reason="FOUND" if events else "EMPTY")
            if bucket is None:
                bins = [0] * count
                for event in events:
                    bins[(event["props"]["record_time_ms"] - start) // bucket_ms] += 1
                return dict(result, coverage="EXACT_HISTOGRAM", counts=bins)
            more = offset + limit < len(events)
            result.update(coverage="EVENT_PAGE", events=events[offset:offset + limit],
                          complete=offset == 0 and not more, next_offset=offset + limit if more else None)
            return result

        return self._read(read)

    def hydrate_investigation(self, records, entity_ids):
        """Resolve a saved set in one bounded read, retaining per-reference failures."""
        s.require(len(records) + len(entity_ids) <= SUBGRAPH_NODE_LIMIT, "invalid batch")

        def read(tx):
            statuses = dict.fromkeys([*records, *entity_ids], "unavailable")
            entities = {}
            if entity_ids:
                rows = self._rows(tx, "MATCH (n:Entity) WHERE " + self.entity_scope +
                                  " AND n.entity_id IN $ids RETURN labels(n) AS labels, properties(n) AS props",
                                  ids=list(entity_ids))
                for row in rows:
                    try:
                        entity = self._entity(row)
                    except s.SchemaV21Error:
                        continue
                    key = entity["props"]["entity_id"]
                    entities[key] = entity
                    statuses[key] = "resolved"
            events = self._rows(tx, "MATCH (e:Event) WHERE " + self.event_scope +
                                " AND e.record_id IN $ids" + base.EVENT_RETURN, ids=list(records)) if records else []
            event_status = dict(records)
            try:
                verified, edges = self._project(tx, events, entities, exact=True, statuses=event_status)
            except GraphQueryLimit:
                verified, edges = [], []
                statuses.update(dict.fromkeys(records, "unchecked"))
            else:
                statuses.update({key: event_status[key] if event_status[key] in ("resolved", "stale")
                                 else "unavailable" for key in records})
            return dict(events=verified, entities=list(entities.values()), relationships=edges, statuses=statuses)

        return self._read(read)
