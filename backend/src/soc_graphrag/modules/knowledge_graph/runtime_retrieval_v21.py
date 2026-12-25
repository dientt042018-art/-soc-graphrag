"""Read ACKed v2.1 runtime data through the existing EvidenceReader API.

Queries are bounded per call, not by the total number of stored events. A source
filter on an unscoped observed value is a text search, not identity resolution.
The target must have a matching SQLite binding. Callers must use a stable graph
across offset pages. Only trusted in-process callers (not a public API).
"""

from . import projection_v21 as p
from . import retrieval_v21 as base
from . import schema_v21 as s
from .runtime_sync_v21 import VERSION, RuntimeSyncService, _read_record
from .synchronization.models import SyncBlocked, TargetMismatch
from .synchronization.target import sqlite_owner_pin, target_writer_lock


class RuntimeEvidenceReader(base.EvidenceReader):
    event_scope = ("e.environment_id=$env AND e.projection_version=$projection "
                   "AND e.scope_status IN ['VERIFIED_REPLAY_SCOPE','MISSING_SCOPE']")
    entity_scope = "n.environment_id=$env AND n.identity_semantics='OBSERVED_LABEL'"
    # Request budgets, not graph capacity. Explicit failure on correlation/detail overflow.
    max_candidates = 1000
    max_occurrences = 1000

    def __init__(self, service: RuntimeSyncService, target_id, environment_id):
        s.canonical_uuid(str(target_id), 4)
        s.canonical_uuid(str(environment_id), 4)
        self.service, self.driver, self.target = service, service.target.driver, service.target
        self.target_id = str(target_id)
        self.environment_id = str(environment_id)
        self.params = {"env": self.environment_id, "projection": VERSION}
        self._ack_connection = None
        self._tx = None

    @staticmethod
    def _page_args(limit, offset):
        s.integer(limit, lo=1, hi=base.MAX_PAGE)
        s.integer(offset)

    def _check_scope(self, scope):
        plan = self.service.replay_plan
        s.require(plan is not None and str(plan.environment_id) == self.environment_id, "No verified replay plan in this environment")
        s._replay_token(scope, self.environment_id, plan.provenance_sha256)

    def _check_observed_filter(self, scope, source_id):
        s.require(scope is not None or source_id is not None,
                  "observed-value search requires explicit scope or source")

    def _read(self, fn):
        # Reuse the same writer lock so no managed commit/ACK can interleave.
        # No SQLite write transaction spans the Neo4j read.
        with target_writer_lock(self.target.database_id):
            binding = self.service.state.binding(self.target_id, self.target.database_id)
            if binding is None or (binding.target_id, binding.database_id, binding.database_name,
                                   binding.owner_path_sha256) != (
                self.target_id, self.target.database_id, self.target.database,
                sqlite_owner_pin(self.service.state.database.path),
            ):
                raise TargetMismatch("No matching runtime SQLite binding")
            with self.service.state.database.read_only() as db:
                pending = db.execute("SELECT 1 FROM graph_sync_job_items i JOIN graph_sync_jobs j "
                                     "ON j.job_id=i.job_id WHERE j.target_id=? AND "
                                     "i.status IN ('PROJECTING','COMMIT_UNKNOWN','RETRY_WAIT') LIMIT 1",
                                     (self.target_id,)).fetchone()
                init = db.execute("SELECT 1 FROM graph_sync_jobs WHERE target_id=? AND initialization_pending=1 LIMIT 1",
                                  (self.target_id,)).fetchone()
                if pending or init:
                    raise SyncBlocked("Resolve synchronization intent before retrieval")
                self._ack_connection = db
                try:
                    def query(tx):
                        self.target.assert_in_transaction(tx, binding)
                        self._tx = tx
                        try:
                            return fn(tx)
                        finally:
                            self._tx = None
                    with self.driver.session(database=self.target.database) as session:
                        return session.execute_read(query)
                finally:
                    self._ack_connection = None

    def _event(self, row):
        self._verified_record(row)
        return row

    def _verified_record(self, row):
        row["labels"] = sorted(row["labels"])
        v = row["props"]
        s.validate_event(row["labels"], v)
        s.require(v["environment_id"] == self.environment_id and v["projection_version"] == VERSION
                  and v["scope_status"] in {"VERIFIED_REPLAY_SCOPE", "MISSING_SCOPE"}, "event outside runtime scope")
        s.digest(v["normalized_lineage_sha256"])
        s.digest(v["projection_fingerprint"])
        ack = self._ack_connection.execute(
            "SELECT fingerprint,policy_sha256,compatibility FROM graph_projection_state WHERE target_id=? AND event_id=?",
            (self.target_id, v["record_id"]),
        ).fetchone()
        s.require(ack is not None and tuple(ack) == (
            v["projection_fingerprint"], self.service.artifacts.reference.sha256,
            self.service.artifacts.compatibility), "Event has no matching runtime ACK")
        actual = _read_record(self._tx, v["record_id"])
        s.require(actual is not None and p._canonical(actual.events[0]) == p._canonical(row),
                  "Event differs from verified runtime projection")
        return actual

    def _entity(self, row):
        row["labels"] = sorted(row["labels"])
        v = row["props"]
        s.validate_entity(row["labels"], v)
        s.require(v["environment_id"] == self.environment_id and v["identity_semantics"] == "OBSERVED_LABEL",
                  "entity outside runtime environment")
        self._check_scope(v["identity_scope"])
        return row

    def event(self, record_id):
        result = super().event(record_id)
        # Base verifies occurrence coverage; _event also verifies full per-record fingerprint.
        if result is not None and result["event"]["props"]["scope_status"] == "MISSING_SCOPE":
            s.require(not result["relationships"], "unscoped Event has relationships")
        return result
