"""Read-only R1 experiment. The context is supplied by a trusted host."""
from contextlib import contextmanager
from dataclasses import dataclass
from time import monotonic
from types import SimpleNamespace
from typing import Literal

from neo4j import unit_of_work
from neo4j.exceptions import DriverError, Neo4jError

from soc_graphrag.modules.graphrag.graph_retrieval.graph import EventFilter, GraphQueryService
from soc_graphrag.modules.knowledge_graph import schema_v21 as schema
from soc_graphrag.modules.knowledge_graph.synchronization.models import SyncError


@dataclass(frozen=True)
class Authority:
    target: str
    environment: str
    sources: tuple[str, ...]
    scopes: tuple[str, ...]
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class Search:
    filters: EventFilter
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True)
class EntitySearch:
    kind: str
    value: str | None = None
    limit: int = 50


@dataclass(frozen=True)
class Traverse:
    seed: str
    direction: Literal["out", "in"]
    role: str
    second_role: str | None = None
    limit: int = 50
    event_filter: EventFilter | None = None


@dataclass(frozen=True)
class Aggregate:
    filters: EventFilter
    group_by: str | None = None
    exists: bool = False
    upstream: int | None = None
    distinct: Literal["entity", "pair"] | None = None


@dataclass(frozen=True)
class Correlate:
    seed: str
    rule: str


@dataclass(frozen=True)
class Inspect:
    seed: str
    target: Literal["event", "entity"] = "event"


@dataclass(frozen=True)
class Result:
    operation: Search | EntitySearch | Traverse | Aggregate | Correlate | Inspect
    status: Literal["COMPLETE", "EMPTY", "PARTIAL", "UNSUPPORTED", "DENIED", "ERROR"]
    data: dict
    authority: Authority
    limitation: str | None = None

    @property
    def complete(self):
        return self.status in ("COMPLETE", "EMPTY")


class BudgetExceeded(Exception):
    pass


class CountedReads:
    def __init__(self, connection, charge):
        self.connection = connection
        self.charge = charge

    def run(self, *args, **kwargs):
        self.charge("neo4j")
        return self.connection.run(*args, **kwargs)

    def execute(self, *args, **kwargs):
        self.charge("sqlite")
        return self.connection.execute(*args, **kwargs)


class DeadlineDriver:
    def __init__(self, driver, deadline, *, retry=True):
        self.driver = driver
        self.deadline = deadline
        self.retry = retry

    @contextmanager
    def session(self, **kwargs):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise BudgetExceeded("DEADLINE")
        with self.driver.session(default_access_mode="READ", **kwargs) as session:
            def read(fn):
                remaining = self.deadline - monotonic()
                if remaining <= 0:
                    raise BudgetExceeded("DEADLINE")
                if self.retry:
                    return session.execute_read(unit_of_work(timeout=remaining)(fn))
                with session.begin_transaction(timeout=remaining) as tx:
                    return fn(tx)

            yield SimpleNamespace(execute_read=read)


class Retrieval(GraphQueryService):
    def __init__(self, sync, authority: Authority, calls: int = 128, *, max_reads: int = 4000, seconds: float = 30):
        super().__init__(sync, authority.target, authority.environment)
        if not authority.sources or not authority.scopes or authority.start_ms > authority.end_ms:
            raise ValueError("Empty or invalid authority")
        for source in authority.sources:
            schema.canonical_uuid(source, 4)
        for scope in authority.scopes:
            self._check_scope(scope)
        self.authority = authority
        self.results = []
        self.calls = calls
        self.max_reads = max_reads
        self.deadline = monotonic() + seconds
        self.driver = DeadlineDriver(self.driver, self.deadline)
        self.reads = {"neo4j": 0, "sqlite": 0}
        self.params.update(
            permitted_sources=list(authority.sources), permitted_scopes=list(authority.scopes),
            trusted_start=authority.start_ms, trusted_end=authority.end_ms,
        )
        self.event_scope += (
            " AND e.source_id IN $permitted_sources"
            " AND any(scope IN $permitted_scopes WHERE scope IN"
            " [e.host_scope,e.sensor_scope,e.account_observation_scope])"
            " AND e.record_time_ms >= $trusted_start AND e.record_time_ms <= $trusted_end"
        )
        self.entity_scope += " AND n.identity_scope IN $permitted_scopes"

    def _charge(self, backend):
        if monotonic() >= self.deadline:
            raise BudgetExceeded("DEADLINE")
        if sum(self.reads.values()) >= self.max_reads:
            raise BudgetExceeded("READ_BUDGET")
        self.reads[backend] += 1

    def _read(self, fn):
        def counted(tx):
            prior_tx, prior_ack = self._tx, self._ack_connection
            self._tx = CountedReads(tx, self._charge)
            self._ack_connection = CountedReads(prior_ack, self._charge)
            try:
                return fn(self._tx)
            finally:
                self._tx, self._ack_connection = prior_tx, prior_ack
        return super()._read(counted)

    def remaining_seconds(self):
        return self.deadline - monotonic()

    def run(self, op):
        result = self._run(op)
        self.results.append(result)
        return result

    def _run(self, op):
        if self.calls <= 0:
            return Result(op, "PARTIAL", {}, self.authority, "OPERATION_BUDGET")
        self.calls -= 1
        try:
            data, status, reason = self._execute(op)
        except BudgetExceeded as exc:
            data, status, reason = {}, "PARTIAL", str(exc)
        except Neo4jError as exc:
            timed_out = "TransactionTimedOut" in (exc.code or "")
            data, status, reason = {}, "PARTIAL" if timed_out else "ERROR", (
                "QUERY_TIMEOUT" if timed_out else type(exc).__name__
            )
        except (DriverError, SyncError, ValueError) as exc:
            data, status, reason = {}, "ERROR", type(exc).__name__
        return Result(op, status, self._publish(data), self.authority, reason)

    def _publish(self, value):
        if isinstance(value, list):
            return [self._publish(item) for item in value]
        if not isinstance(value, dict):
            return value
        if "props" in value and "record_id" in value["props"]:
            public_fields = {
                "record_id", "source_id", "environment_id", "class_uid",
                "source_event_type", "record_time_ms", "time_kind", "status_id",
                "mapping_id", "mapping_version", "projection_fingerprint", "scope_status",
                "payload_sha256", "src_ip", "dst_ip", "http_method", "request_path",
                "response_code", "account_label", "audit_type",
            }
            fields = {key: item for key, item in value["props"].items() if key in public_fields}
            fields.update({key: value["props"][key] for key in (
                "host_scope", "sensor_scope", "account_observation_scope"
            ) if value["props"].get(key) in self.authority.scopes})
            return {"labels": value["labels"], "props": fields}
        return {key: self._publish(item) for key, item in value.items()}

    def _execute(self, op):
        match op:
            case Search(filters, limit, offset):
                page = self.find_events(filters, limit=limit, offset=offset)
                return self._page(page, offset)
            case EntitySearch(kind, value, limit):
                # An identity needs an authorized occurrence, even if its scope is allowed.
                self._page_args(limit, 0)
                page = self._read(lambda tx: self._rows(
                    tx, "MATCH (n:Entity) WHERE " + self.entity_scope +
                    " AND n.entity_type=$kind AND ($value IS NULL OR n.identity_value=$value)"
                    " AND EXISTS { MATCH (e:Event)-->(n) WHERE " + self.event_scope + " }"
                    " RETURN labels(n) AS labels,properties(n) AS props"
                    " ORDER BY n.entity_id LIMIT $take",
                    kind=kind, value=value, take=limit + 1,
                ))
                # Verify the occurrence used to publish each identity through traversal.
                items = []
                for row in page[:limit]:
                    entity = self._entity(row)
                    witness = self._path(Traverse(entity["props"]["entity_id"], "in", "*", limit=1))
                    if witness:
                        items.append({**entity, "witness": witness[0]})
                return self._page({"items": items, "truncated": len(page) > limit})
            case Traverse(seed, "in", role, None, limit, filters) if filters is not None:
                page = self.expand_entity(seed, role=role, filters=filters, limit=limit, offset=0)
                if page["seed"] is None:
                    return {}, "DENIED", "SEED_UNAVAILABLE"
                return self._page(page)
            case Traverse() if op.event_filter is not None:
                return {}, "UNSUPPORTED", "FILTERED_TRAVERSE_DIRECTION"
            case Traverse():
                items = self._path(op)
                return self._page({"items": items[:op.limit], "truncated": len(items) > op.limit})
            case Aggregate(filters, group_by, exists):
                if op.upstream is not None:
                    return {}, "UNSUPPORTED", "UPSTREAM_AGGREGATE_REQUIRES_VERIFIED_RESULTS"
                if exists and group_by:
                    return {}, "UNSUPPORTED", "GROUPED_EXISTS"
                data = self.aggregate_events(filters=filters, group_by=group_by)
                if not data.get("complete"):
                    return data, "PARTIAL", "AGGREGATE_COVERAGE"
                if exists:
                    data = {**data, "exists": bool(data["count"])}
                return data, "COMPLETE" if data["count"] else "EMPTY", None
            case Correlate(seed, rule):
                if rule not in ("EC.01", "EC.02", "EC.03-O"):
                    return {}, "UNSUPPORTED", "RULE"
                seed_row = self._read(lambda tx: self._get_event(tx, seed))
                if seed_row is None:
                    return {}, "DENIED", "SEED_UNAVAILABLE"
                expected = {"EC.01": "alert", "EC.02": "dns", "EC.03-O": "ssh_login_accepted"}
                if seed_row["props"]["source_event_type"] != expected[rule]:
                    return {}, "UNSUPPORTED", "SEED_TYPE"
                try:
                    data = self.correlate(seed, rule)
                except schema.SchemaV21Error as exc:
                    if str(exc) != "candidate budget exceeded; no complete result":
                        raise
                    return {"seed_coverage": "UNCHECKED"}, "PARTIAL", "CANDIDATE_BUDGET"
                status = data["status"]
                if status == "SEED_NOT_FOUND":
                    return {}, "DENIED", "SEED_UNAVAILABLE"
                incomplete = data["truncated"] or status == "INSUFFICIENT_SEED" or (
                    data.get("candidate_outcomes", {}).get("INSUFFICIENT", 0) > 0
                )
                data["seed_coverage"] = "UNCHECKED" if incomplete else (
                    "MATCHED" if data["matches"] else "UNMATCHED"
                )
                return data, "PARTIAL" if incomplete else (
                    "COMPLETE" if data["matches"] else "EMPTY"
                ), "RULE_COVERAGE" if incomplete else None
            case Inspect(seed, "entity"):
                witness = self._path(Traverse(seed, "in", "*", limit=1))
                if not witness:
                    return {}, "DENIED", "SEED_UNAVAILABLE"
                entity = self._read(lambda tx: self._seed(tx, seed))
                if entity is None:
                    return {}, "DENIED", "SEED_UNAVAILABLE"
                return {"entity": entity, "witness": witness[0]}, "COMPLETE", None
            case Inspect(seed, "event"):
                row = self._read(lambda tx: self._get_event(tx, seed))
                return ({"event": row}, "COMPLETE", None) if row else (
                    {}, "DENIED", "SEED_UNAVAILABLE"
                )
            case _:
                return {}, "UNSUPPORTED", "OPERATION"

    @staticmethod
    def _page(page, offset=0):
        partial = bool(page["truncated"] or offset)
        return page, "PARTIAL" if partial else (
            "COMPLETE" if page["items"] else "EMPTY"
        ), "PAGE_COVERAGE" if partial else None

    def _path(self, op):
        self._page_args(op.limit, 0)
        if op.direction == "out":
            schema.canonical_uuid(op.seed, 5)
            seed_filter = "e.record_id=$seed"
        elif op.direction == "in":
            schema.digest(op.seed)
            seed_filter = "n.entity_id=$seed"
        else:
            raise ValueError("Unsupported direction")
        for role in (op.role, op.second_role):
            if role is not None and role != "*" and role not in schema.RELATIONSHIP_TARGETS:
                raise ValueError("Unsupported role")
        query = (
            "MATCH (e:Event)-[r]->(n:Entity) WHERE " + self.event_scope +
            " AND " + self.entity_scope.split(" AND n.identity_scope")[0] +
            " AND (n.identity_scope IN $permitted_scopes OR "
            "(type(r)='HAS_ACCOUNT' AND n:Account AND e.host_scope IN $permitted_scopes"
            " AND n.identity_scope=e.account_observation_scope)) AND " + seed_filter +
            " AND ($role='*' OR type(r)=$role)"
        )
        columns = ("e.record_id AS event_id,n.entity_id AS entity_id,"
                   "r.rel_id AS edge_id,type(r) AS role")
        if op.second_role is not None:
            if op.direction != "out":
                raise ValueError("Two-hop traversal requires an Event seed")
            query += (
                " MATCH (other:Event)-[s]->(n) WHERE " +
                self.event_scope.replace("e.", "other.") +
                " AND n.identity_scope IN $permitted_scopes AND other<>e AND ($second='*' OR type(s)=$second)"
            )
            columns += ",other.record_id AS other_id,s.rel_id AS second_edge_id,type(s) AS second_role"
        query += " RETURN " + columns + " ORDER BY edge_id"
        if op.second_role is not None:
            query += ",second_edge_id"
        query += " LIMIT $take"

        def read(tx):
            rows = self._rows(tx, query, seed=op.seed, role=op.role,
                              second=op.second_role, take=op.limit + 1)
            verified, snapshots = {}, {}
            for row in rows:
                for key in ("event_id", "other_id"):
                    if key in row and row[key] not in verified:
                        event = self._get_event(tx, row[key])
                        verified[row[key]] = event
                        snapshots[row[key]] = self._verified_record(event)
                snapshot = snapshots[row["event_id"]]
                row["entity"] = next(node for node in snapshot.entities
                                     if node["props"]["entity_id"] == row["entity_id"])
                row["edges"] = [
                    edge for record, edge_id in (
                        (row["event_id"], row["edge_id"]),
                        (row.get("other_id"), row.get("second_edge_id")),
                    ) if record is not None
                    for edge in snapshots[record].relationships if edge["props"]["rel_id"] == edge_id
                ]
                schema.require(len(row["edges"]) == (2 if "other_id" in row else 1),
                               "Missing verified path edge")
                row["evidence"] = [verified[row[key]] for key in ("event_id", "other_id") if key in row]
            return rows

        return self._read(read)
