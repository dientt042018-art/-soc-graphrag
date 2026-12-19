"""Incremental, append-only v2.1 synchronization using INT.08 job tables.

No new archive, graph database or migration. A v2 marker is control metadata,
not an evidence node. Scope authority remains RuntimeScopeReader. A prepared
record is immutable; replacement/reprojection is intentionally unsupported.
"""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

from neo4j.exceptions import DriverError, Neo4jError

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase

from ..normalized_storage import repository as normalized_repository
from ..normalized_storage import runtime_scope, scope_handoff
from ..raw_ingestion import repository as raw_repository
from ..raw_ingestion.errors import RawIntegrityError
from ..source_registry import scope as source_scope
from . import mapping_v21 as m
from . import projection_v21 as p
from . import resolution_v21 as r
from . import schema_v21 as s
from .projection import (
    CommitOutcomeUnknown,
    ProjectionConflict,
    ProjectionContractError,
    ProjectionIntegrityError,
    ProjectionResult,
    ProjectionStatus,
    ProjectionStorageError,
)
from .resolution.models import PolicySnapshotReference
from .synchronization import repository as sync_repository
from .synchronization import service as sync_service
from .synchronization import target as sync_target
from .synchronization.models import JobType, SyncBlocked, TargetIdentity, TargetMismatch

VERSION = "runtime-projection-2.1.0"
MARKER_VERSION = 2
# Fixed policy revision, not an assertion about the time of an event or approval.
POLICY_REVISION_TIME = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class PreparedRecord:
    record_id: str
    fingerprint: str
    policy_snapshot_ref: PolicySnapshotReference
    snapshot: p.ProjectionSnapshot


def _pin(module):
    return sha256(Path(module.__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


class RuntimePolicy:
    """Use existing policy columns for an explicit implementation/scope pin.

    No v1 authority artifacts. Policy and replay plan must stay identical for
    this target generation, including during resume. Plan proof checked by B.
    """

    def __init__(self, engine, replay_plan=None):
        import sys

        self.compatibility = m.canonical({
            "graph_schema": s.GRAPH_SCHEMA_VERSION,
            "projection": VERSION,
            "identity": s.IDENTITY_VERSION,
            "relationship": s.RELATIONSHIP_ID_VERSION,
            "scope": runtime_scope.RUNTIME_SCOPE_VERSION,
            "policy": r.POLICY_VERSION,
            "ocsf": engine.schema_sha256,
            "graph_mappings": {str(k): v[1] for k, v in engine.configs.items()},
            "modules": {module.__name__: _pin(module) for module in (
                s, m, r, p, runtime_scope, scope_handoff, source_scope,
                normalized_repository, raw_repository, sync_repository,
                sync_service, sync_target, sys.modules[__name__],
            )},
            "replay_plan": p._hash(replay_plan.model_dump(mode="json")) if replay_plan else None,
        })
        self.reference = PolicySnapshotReference(
            sha256(self.compatibility.encode()).hexdigest(), POLICY_REVISION_TIME,
        )

    def load_snapshot(self, digest):
        if digest != self.reference.sha256:
            raise ProjectionIntegrityError("Runtime implementation or scope pin differs")
        return SimpleNamespace(reference=self.reference)

    def verify_unit(self, unit):
        self.load_snapshot(unit.policy_snapshot_ref.sha256)
        if unit.policy_snapshot_ref != self.reference:
            raise ProjectionIntegrityError("Runtime policy reference differs")


def prepare_record(item, engine, policy):
    """Caller is the trusted runtime scope reader, not a public JSON endpoint."""
    if item.scope.status not in {"VERIFIED_REPLAY_SCOPE", "MISSING_SCOPE"}:
        raise ProjectionIntegrityError("Unaccepted scope")
    try:
        preview = r.ScopedIdentityResolver(
            engine, policy=r.ObservationPolicy.DS02_OBSERVED_LABEL,
        ).resolve(item)
        event, entities, edges = p._final_event(item, preview)
        props = event["props"]
        if props["scope_status"] == "MISSING_SCOPE":
            s.require(not entities and not edges, "unscoped record has shared identity")
        props.pop("projection_fingerprint")
        props["projection_version"] = VERSION
        props["normalized_lineage_sha256"] = p._hash({
            "lineage": props["normalized_lineage_sha256"],
            "runtime_policy": policy.reference.sha256,
        })
        props["projection_fingerprint"] = p._hash({
            "event": props, "labels": event["labels"],
            "entities": entities, "relationships": edges,
        })
        s.validate_event(event["labels"], props)
        rows = ((event,), tuple(entities), tuple(edges))
        return PreparedRecord(props["record_id"], props["projection_fingerprint"],
                              policy.reference, p.ProjectionSnapshot(*rows, p._hash(rows)))
    except (m.GraphMappingError, s.SchemaV21Error, ValueError, TypeError, KeyError, OverflowError) as exc:
        raise ProjectionContractError("Runtime event mapping or resolution rejected") from exc


class RuntimeTarget(sync_target.Neo4jSyncTarget):
    """Same database ownership/lock protocol as v1, distinct marker version."""

    def __init__(self, driver, database, expected_database_id, policy_sha256):
        super().__init__(driver, database)
        s.text(expected_database_id)
        s.digest(policy_sha256)
        s.require(database != "system", "system database prohibited")
        self.database_id = expected_database_id
        self.policy_sha256 = policy_sha256

    def _identity_checked(self, tx):
        try:
            p._target_check(tx, self)
        except s.SchemaV21Error as exc:
            raise TargetMismatch("Database ID, version or v2.1 catalog differs") from exc
        return sync_target.DatabaseIdentity(self.database_id, self.database)

    def identity(self):
        return self._query(self._identity_checked)

    def _marker(self, tx):
        rows = tx.run("MATCH (n:GraphSyncTarget) RETURN labels(n) AS labels, "
                      "properties(n) AS binding LIMIT 2").data()
        if not rows:
            return None
        try:
            if len(rows) != 1 or rows[0]["labels"] != ["GraphSyncTarget"]:
                raise ValueError("duplicate or malformed marker")
            fields = dict(rows[0]["binding"])
            if (type(fields.pop("marker_version")) is not int or
                    rows[0]["binding"]["marker_version"] != MARKER_VERSION or
                    fields.pop("policy_sha256") != self.policy_sha256):
                raise ValueError("legacy or incompatible marker")
            marker = TargetIdentity(**fields)
            for field in (marker.target_id, marker.generation, marker.owner_id):
                s.canonical_uuid(field, 4)
            s.digest(marker.owner_path_sha256)
            if (marker.database_id, marker.database_name) != (self.database_id, self.database):
                raise ValueError("marker database differs")
            if tx.run("MATCH (n:GraphSyncTarget)-[r]-() RETURN 1 AS present LIMIT 1").single() is not None:
                raise ValueError("marker has graph edges")
            return marker
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise TargetMismatch("v2.1 ownership or policy marker is invalid") from exc

    def inspect(self):
        def read(tx):
            identity = self._identity_checked(tx)
            marker = self._marker(tx)
            return identity, marker, marker is None and sync_target._empty(tx)
        return self._query(read)

    def initialize(self, expected):
        def write(tx):
            self._identity_checked(tx)
            if (expected.database_id, expected.database_name) != (self.database_id, self.database):
                raise TargetMismatch("Initialization target differs")
            marker = self._marker(tx)
            if marker == expected:
                if tx.run("MATCH (n) WHERE NOT n:GraphSyncTarget RETURN 1 AS present LIMIT 1").single() is None:
                    return
                raise TargetMismatch("Initialization cannot claim an active graph")
            if marker is not None or not sync_target._empty(tx):
                raise TargetMismatch("Initialization requires an empty v2.1 graph")
            tx.run("CREATE (n:GraphSyncTarget) SET n = $marker", marker={
                **asdict(expected), "marker_version": MARKER_VERSION,
                "policy_sha256": self.policy_sha256,
            }).consume()
        self._query(write, write=True)

    def assert_in_transaction(self, tx, expected):
        self._identity_checked(tx)
        if self._marker(tx) != expected:
            raise TargetMismatch("Runtime graph ownership changed")


def _row(value):
    row = p._native(dict(value))
    row["labels"] = sorted(row["labels"])
    return row


def _read_entity(tx, entity_id):
    rows = tx.run("MATCH (n:Entity {entity_id:$id}) RETURN labels(n) AS labels, "
                  "properties(n) AS props LIMIT 2", id=entity_id).data()
    if len(rows) > 1:
        raise ProjectionIntegrityError("Duplicate Entity ID")
    if not rows:
        return None
    result = _row(rows[0])
    s.validate_entity(result["labels"], result["props"])
    return result


def _read_record(tx, record_id):
    """Read exactly one Event and ALL incident edges, including illegal directions."""
    rows = tx.run("MATCH (n:Event {record_id:$id}) RETURN labels(n) AS labels, "
                  "properties(n) AS props LIMIT 2", id=record_id).data()
    if not rows:
        return None
    s.require(len(rows) == 1, "duplicate event")
    event = _row(rows[0])
    ep = event["props"]
    s.validate_event(event["labels"], ep)
    s.require(ep["projection_version"] == VERSION and ep["scope_status"] in {
        "MISSING_SCOPE", "VERIFIED_REPLAY_SCOPE",
    }, "event is not a runtime projection")
    links = tx.run("MATCH (a:Event {record_id:$id})-[r]-(b) RETURN type(r) AS type, "
                   "startNode(r)=a AS outgoing, labels(b) AS labels, properties(b) AS entity, "
                   "properties(r) AS props", id=record_id)
    entities, edges = {}, {}
    for raw in links:
        link = p._native(dict(raw))
        s.require(link["outgoing"] is True, "unexpected incoming Event edge")
        node = {"labels": sorted(link["labels"]), "props": link["entity"]}
        s.validate_entity(node["labels"], node["props"])
        s.validate_relationship(link["type"], ep, node["props"], link["props"])
        eid, rid = node["props"]["entity_id"], link["props"]["rel_id"]
        s.require(rid not in edges and (eid not in entities or entities[eid] == node), "duplicate edge or entity conflict")
        entities[eid] = node
        edges[rid] = {"type": link["type"], "record_id": record_id, "entity_id": eid, "props": link["props"]}
    es, rs = [entities[k] for k in sorted(entities)], [edges[k] for k in sorted(edges)]
    if ep["scope_status"] == "MISSING_SCOPE":
        s.require(not rs, "unscoped record has graph edges")
    props = dict(ep)
    fingerprint = s.digest(props.pop("projection_fingerprint"))
    s.digest(props["normalized_lineage_sha256"])
    s.require(fingerprint == p._hash({"event": props, "labels": event["labels"],
                                     "entities": es, "relationships": rs}), "record fingerprint mismatch")
    rows = ((event,), tuple(es), tuple(rs))
    return p.ProjectionSnapshot(*rows, p._hash(rows))


class RuntimeProjection:
    """Projection port used by the existing durable GraphSyncService."""

    def __init__(self, driver, database, engine, policy):
        self.driver, self.database = driver, database
        self.engine, self.artifacts = engine, policy
        self.repository = self

    def prepare_item(self, item):
        return prepare_record(item, self.engine, self.artifacts)

    def verify_applied(self, prepared, *, check_target):
        self.artifacts.verify_unit(prepared)

        def read(tx):
            check_target(tx)
            actual = _read_record(tx, prepared.record_id)
            if actual is None or not p._same(actual, prepared.snapshot):
                raise ProjectionConflict("Runtime readback differs from intent")
        try:
            with self.driver.session(database=self.database) as session:
                session.execute_read(read)
        except s.SchemaV21Error as exc:
            raise ProjectionIntegrityError("Runtime graph readback invalid") from exc
        except (DriverError, Neo4jError, OSError) as exc:
            raise ProjectionStorageError("Runtime readback unavailable", retryable=True) from exc

    def apply(self, prepared, snapshot, *, expected_current_fingerprint, check_target):
        self.artifacts.verify_unit(prepared)
        if snapshot.reference != prepared.policy_snapshot_ref or expected_current_fingerprint is not None:
            raise ProjectionContractError("Only immutable incremental runtime projection supported")

        def write(tx):
            check_target(tx)
            actual = _read_record(tx, prepared.record_id)
            if actual is not None:
                if not p._same(actual, prepared.snapshot):
                    raise ProjectionIntegrityError("Existing Event differs from durable intent")
                return ProjectionStatus.UNCHANGED
            for entity in prepared.snapshot.entities:
                old = _read_entity(tx, entity["props"]["entity_id"])
                if old is not None and p._canonical(old) != p._canonical(entity):
                    raise ProjectionIntegrityError("Existing shared Entity differs")
            p._write(tx, prepared.snapshot)
            actual = _read_record(tx, prepared.record_id)
            if actual is None or not p._same(actual, prepared.snapshot):
                raise ProjectionIntegrityError("Transaction readback differs from intent")
            return ProjectionStatus.CREATED
        try:
            with self.driver.session(database=self.database) as session:
                outcome = session.execute_write(write)
            # After the commit, verify again before SQLite acknowledges it.
            try:
                self.verify_applied(prepared, check_target=check_target)
            except ProjectionConflict as exc:
                raise ProjectionIntegrityError("Post-commit readback differs from intent") from exc
        except s.SchemaV21Error as exc:
            raise ProjectionIntegrityError("Invalid runtime graph shape") from exc
        except (DriverError, Neo4jError, OSError, ProjectionStorageError) as exc:
            # May be a lost reply AFTER commit. Never ACK without exact readback.
            raise CommitOutcomeUnknown("Runtime commit outcome requires reconciliation", retryable=True) from exc
        return ProjectionResult(prepared.record_id, outcome, prepared.fingerprint)

    def audit_records(self, *, check_target):
        """Explicit full audit, never part of every Event write."""
        def read(tx):
            check_target(tx)
            records, invalid = {}, []
            ids = tx.run("MATCH (e:Event) RETURN e.record_id AS id ORDER BY e.record_id").data()
            for row in ids:
                rid = row["id"]
                try:
                    s.canonical_uuid(rid, 5)
                    actual = _read_record(tx, rid)
                    s.require(actual is not None and rid not in records, "invalid Event")
                    records[rid] = (actual.events[0]["props"]["projection_fingerprint"],
                                    self.artifacts.reference.sha256)
                except (s.SchemaV21Error, ProjectionIntegrityError, KeyError, TypeError, ValueError):
                    invalid.append(str(rid))
            for row in tx.run("MATCH (n) WHERE NOT n:Event AND NOT n:GraphSyncTarget "
                              "RETURN labels(n) AS labels,properties(n) AS props,elementId(n) AS eid, "
                              "EXISTS { MATCH (:Event)-->(n) } AS linked"):
                try:
                    s.validate_entity(row["labels"], p._native(row["props"]))
                    s.require(row["linked"], "orphan Entity")
                except (s.SchemaV21Error, KeyError, TypeError, ValueError):
                    invalid.append(row["eid"])
            for row in tx.run("MATCH (a)-[r]->(b) WHERE NOT a:Event OR NOT b:Entity "
                              "RETURN elementId(r) AS id"):
                invalid.append(row["id"])
            return records, tuple(invalid)
        try:
            with self.driver.session(database=self.database) as session:
                return session.execute_read(read)
        except (DriverError, Neo4jError, OSError) as exc:
            raise ProjectionStorageError("Runtime graph audit unavailable", retryable=True) from exc


class RuntimeSyncService(sync_service.GraphSyncService):
    """Reuse job membership, intents, retries, ownership and ACK logic from INT.08."""

    def __init__(self, database: SQLiteDatabase, driver, database_name: str,
                 expected_database_id: str, engine, *, replay_plan=None, replay_dataset=None):
        self.replay_plan = replay_plan
        self.scope_reader = runtime_scope.RuntimeScopeReader(
            database, replay_plan=replay_plan, replay_dataset=replay_dataset,
        )
        policy = RuntimePolicy(engine, replay_plan)
        target = RuntimeTarget(driver, database_name, expected_database_id, policy.reference.sha256)
        super().__init__(sync_repository.GraphSyncRepository(database),
                         RuntimeProjection(driver, database_name, engine, policy), target)

    def _compatibility_pin(self):
        return self.artifacts.compatibility

    def create_job(self, target_id: UUID, environment_id: UUID, *, source_id=None,
                   initialize_target=False, job_type=JobType.INCREMENTAL):
        if job_type is not JobType.INCREMENTAL:
            raise SyncBlocked("Runtime v2.1 is incremental only; no reprojection")
        return super().create_job(target_id, environment_id, source_id=source_id,
                                  initialize_target=initialize_target,
                                  approved_sha256=self.artifacts.reference.sha256)

    def _prepare(self, job, item, snapshot):
        if job.job_type is not JobType.INCREMENTAL:
            raise ProjectionContractError("Legacy reprojection is prohibited")
        try:
            scoped = self.scope_reader.read_graph_event(item.event_id, job.environment_id, job.source_id)
        except RawIntegrityError as exc:
            raise ProjectionIntegrityError("Invalid archived raw evidence") from exc
        if scoped is None:
            raise ProjectionIntegrityError("Selected committed Event is missing")
        return self.projection.prepare_item(scoped)

    def run_job(self, job_id, stop, *, resume=False, retry_failed=False):
        job = self.state.summary(job_id).job
        if (job.job_type is not JobType.INCREMENTAL or job.compatibility != self._compatibility_pin()
                or job.policy_sha256 != self.artifacts.reference.sha256
                or (job.target.database_id, job.target.database_name) != (self.target.database_id, self.target.database)):
            raise SyncBlocked("Job belongs to another graph version, policy or database")
        return super().run_job(job_id, stop, resume=resume, retry_failed=retry_failed)
