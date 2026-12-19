"""Bounded, single-owner DS.02 replay sync; separate from the v1 job tables.

SQLite durable before/after intent; exact Neo4j readback before ACK. The target
must be exclusive to this journal/operator. No automatic production activation.
"""

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from soc_graphrag.infrastructure.file_lock import exclusive_file_lock

from . import mapping_v21 as m
from . import projection_v21 as p
from . import resolution_v21 as r
from . import schema_v21 as s

SYNC_VERSION = "replay-sync-2.1.0"
MAX_EVENTS = 266
MAX_BATCH = 50
MAX_ATTEMPTS = 5


class SyncConflict(RuntimeError):
    """Target differs from both durable states; requires operator review."""


class RetryExhausted(RuntimeError):
    """No further write attempts; readback-only ACK still permitted."""


def _json(value):
    return json.dumps(p._canonical(value), sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False)


def _snapshot(events=(), entities=(), edges=()):
    rows = (tuple(sorted(events, key=lambda x: x["props"]["record_id"])),
            tuple(sorted(entities, key=lambda x: x["props"]["entity_id"])),
            tuple(sorted(edges, key=lambda x: x["props"]["rel_id"])))
    return p.ProjectionSnapshot(*rows, p._hash(rows))


def _encode(snapshot):
    return _json((snapshot.events, snapshot.entities, snapshot.relationships))


def _decode(blob, digest):
    rows = json.loads(blob)
    s.require(p._hash(rows) == digest and _json(rows) == blob, "journal snapshot integrity mismatch")
    events, entities, edges = rows
    for row in events:
        if "record_time" in row["props"]:
            row["props"]["record_time"] = datetime.fromisoformat(row["props"]["record_time"])
        s.validate_event(row["labels"], row["props"])
    for row in entities:
        s.validate_entity(row["labels"], row["props"])
    ev = {x["props"]["record_id"]: x["props"] for x in events}
    en = {x["props"]["entity_id"]: x["props"] for x in entities}
    s.require(len(ev) == len(events) and len(en) == len(entities)
              and len({x["props"]["rel_id"] for x in edges}) == len(edges), "duplicate journal IDs")
    for row in edges:
        s.validate_relationship(row["type"], ev[row["record_id"]], en[row["entity_id"]], row["props"])
    result = _snapshot(events, entities, edges)
    s.require(result.fingerprint == digest and len(events) <= MAX_EVENTS, "invalid snapshot order or size")
    return result


def _merge(before, batch, *, replace_existing=False):
    events = {x["props"]["record_id"]: x for x in before.events}
    entities = {x["props"]["entity_id"]: x for x in before.entities}
    edges = {x["props"]["rel_id"]: x for x in before.relationships}
    changed = set()
    for row in batch.events:
        key = row["props"]["record_id"]
        if key in events and p._canonical(events[key]) != p._canonical(row):
            old, new = events[key]["props"], row["props"]
            # Reprojection is explicit, not a way to rewrite raw provenance or payload.
            if not replace_existing or any(old[k] != new[k] for k in (
                "environment_id", "source_id", "payload_sha256", "raw_reference_pins",
                "scope_provenance_sha256", "normalized_lineage_sha256",
            )):
                raise SyncConflict("existing Event differs; immutable input or explicit reprojection required")
            changed.add(key)
        elif key not in events:
            changed.add(key)
        events[key] = row
    edges = {k: v for k, v in edges.items() if v["record_id"] not in changed}
    for row in batch.entities:
        key = row["props"]["entity_id"]
        if key in entities and p._canonical(entities[key]) != p._canonical(row):
            raise SyncConflict("shared Entity properties differ")
        entities[key] = row
    for row in batch.relationships:
        key = row["props"]["rel_id"]
        if key in edges and p._canonical(edges[key]) != p._canonical(row):
            raise SyncConflict("Relationship ID collision")
        edges[key] = row
    # Only orphaned entities belonging to the previous exact managed snapshot.
    used = {x["entity_id"] for x in edges.values()}
    result = _snapshot(events.values(), (v for k, v in entities.items() if k in used), edges.values())
    s.require(len(result.events) <= MAX_EVENTS, "DS.02 event bound exceeded")
    return result


def _delta(tx, before, after):
    old = {x["props"]["record_id"]: x for x in before.events}
    changed = {x["props"]["record_id"] for x in after.events
               if p._canonical(old.get(x["props"]["record_id"])) != p._canonical(x)}
    replaced = sorted(changed & old.keys())
    if replaced:
        tx.run("MATCH (a:Event)-[r]->() WHERE a.record_id IN $ids DELETE r", ids=replaced).consume()
    old_entities = {x["props"]["entity_id"] for x in before.entities}
    new_entities = {x["props"]["entity_id"] for x in after.entities}
    p._write(tx, _snapshot((x for x in after.events if x["props"]["record_id"] in changed),
                           (x for x in after.entities if x["props"]["entity_id"] not in old_entities),
                           (x for x in after.relationships if x["record_id"] in changed)))
    orphan = sorted(old_entities - new_entities)
    if orphan:
        # Not DETACH DELETE; unexpected references prevent commit.
        tx.run("MATCH (n:Entity) WHERE n.entity_id IN $ids AND NOT (n)--() DELETE n", ids=orphan).consume()


class ReplaySynchronization:
    """Explicit DS.02 batch driver; resume pending work before submitting more.

    Owns a dedicated journal, not the normalized SQLite DB. Reuses D's exact
    snapshot, catalog, schema validators and parameterized writer. One exclusive
    operator/target is mandatory; the journal lock serializes its local callers.
    """

    def __init__(self, journal, driver, engine, target, *, initialize=False):
        s.require(isinstance(target, p.IsolatedReplayTarget), "isolated target required")
        self.path = Path(journal).resolve()
        self.lock = self.path.with_name(self.path.name + ".lock")
        self.driver, self.engine, self.target = driver, engine, target
        self.pin = self._pin()
        with exclusive_file_lock(self.lock):
            if not self.path.exists():
                s.require(initialize is True, "explicit new journal initialization required")
                s.require(p._same(self._read(), _snapshot()), "new journal requires empty target")
                # exclusive create prevents opening or modifying an unrelated SQLite file.
                with self.path.open("xb"):
                    pass
                with self._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("CREATE TABLE state (id INTEGER PRIMARY KEY CHECK(id=1), pin TEXT NOT NULL, body TEXT NOT NULL, digest TEXT NOT NULL)")
                    db.execute("CREATE TABLE intents (id TEXT PRIMARY KEY, before_body TEXT NOT NULL, before_digest TEXT NOT NULL, after_body TEXT NOT NULL, after_digest TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 5), status TEXT NOT NULL CHECK(status IN ('PENDING','ACKED')), last_error TEXT)")
                    db.execute("CREATE UNIQUE INDEX one_pending ON intents(status) WHERE status='PENDING'")
                    db.execute("INSERT INTO state VALUES(1,?,?,?)", (self.pin, _encode(_snapshot()), _snapshot().fingerprint))
            with self._db() as db:
                self._state(db)

    def _pin(self):
        return _json({"target": asdict(self.target), "journal_path": str(self.path),
                      "sync": SYNC_VERSION, "projection": p.PROJECTION_VERSION,
                      "schema": s.GRAPH_SCHEMA_VERSION, "identity": s.IDENTITY_VERSION,
                      "relationship": s.RELATIONSHIP_ID_VERSION, "policy": r.POLICY_VERSION,
                      "policy_mode": r.ObservationPolicy.DS02_OBSERVED_LABEL.value,
                      "ocsf": self.engine.schema_sha256,
                      "graph_mappings": self.engine.configs,
                      "sync_module_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
                      "modules": {mod.__name__: sha256(Path(mod.__file__).read_bytes()).hexdigest()
                                  for mod in (s, m, r, p)}})

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            with db:
                yield db

    def _state(self, db):
        row = db.execute("SELECT pin,body,digest FROM state WHERE id=1").fetchone()
        s.require(row is not None and row["pin"] == self.pin == self._pin(), "journal compatibility/target pin mismatch")
        return _decode(row["body"], row["digest"])

    def _read(self):
        def query(tx):
            p._target_check(tx, self.target)
            return p.read_snapshot(tx)
        with self.driver.session(database=self.target.database) as session:
            return session.execute_read(query)

    def status(self):
        with exclusive_file_lock(self.lock), self._db() as db:
            state = self._state(db)
            pending = db.execute("SELECT id,attempts,last_error FROM intents WHERE status='PENDING'").fetchone()
            return {"acknowledged_events": len(state.events), "acknowledged_fingerprint": state.fingerprint,
                    "pending": dict(pending) if pending else None}

    def submit(self, items, *, replace_existing=False):
        """Persist intent before any graph mutation. Returns ID; call resume()."""
        items = tuple(items)
        s.require(0 < len(items) <= MAX_BATCH, "batch must contain 1..50 checked handoffs")
        with exclusive_file_lock(self.lock), self._db() as db:
            before = self._state(db)
            s.require(not db.execute("SELECT 1 FROM intents WHERE status='PENDING'").fetchone(), "resume pending intent first")
            batch = p.build_snapshot(items, self.engine, self.target)
            after = _merge(before, batch, replace_existing=replace_existing is True)
            # Validate serialized durable state before committing the intent.
            _decode(_encode(after), after.fingerprint)
            key = str(uuid4())
            db.execute("INSERT INTO intents(id,before_body,before_digest,after_body,after_digest,status) VALUES(?,?,?,?,?,'PENDING')",
                       (key, _encode(before), before.fingerprint, _encode(after), after.fingerprint))
            return key

    def resume(self, *, before_ack=None):
        """Attempt one durable batch; call again on temporary errors. Test hook only.

        At most five write attempts; if the desired graph is already committed,
        ACK can still be recovered even after the budget. Never ACK an unknown graph.
        """
        with exclusive_file_lock(self.lock):
            with self._db() as db:
                state = self._state(db)
                job = db.execute("SELECT * FROM intents WHERE status='PENDING'").fetchone()
                if job is None:
                    if not p._same(self._read(), state):
                        raise SyncConflict("acknowledged graph drift")
                    return "IDLE"
                before = _decode(job["before_body"], job["before_digest"])
                after = _decode(job["after_body"], job["after_digest"])
                s.require(p._same(state, before), "intent before state does not match ACK")
                allowed = job["attempts"] < MAX_ATTEMPTS
                if allowed:
                    db.execute("UPDATE intents SET attempts=attempts+1 WHERE id=?", (job["id"],))
            # Commit attempt count before any remote write. No SQLite transaction across Bolt.
            def apply(tx):
                p._target_check(tx, self.target)
                actual = p.read_snapshot(tx)
                if p._same(actual, after):
                    return "ACK_RECOVERED"
                if not p._same(actual, before):
                    raise SyncConflict("graph differs from both durable states")
                if not allowed:
                    raise RetryExhausted("write attempts exhausted; operator review required")
                _delta(tx, before, after)
                s.require(p._same(p.read_snapshot(tx), after), "post-write snapshot mismatch")
                return "PROJECTED"
            try:
                with self.driver.session(database=self.target.database) as session:
                    outcome = session.execute_write(apply)
                s.require(p._same(self._read(), after), "committed graph readback mismatch")
                if before_ack is not None:
                    before_ack()
                with self._db() as db:
                    s.require(p._same(self._state(db), before), "ACK state changed")
                    db.execute("UPDATE state SET body=?,digest=? WHERE id=1", (_encode(after), after.fingerprint))
                    db.execute("UPDATE intents SET status='ACKED',last_error=NULL WHERE id=? AND status='PENDING'", (job["id"],))
                return outcome
            except Exception as exc:
                # Preserve intent and classify only the exception type, not credentials/message.
                try:
                    with self._db() as db:
                        db.execute("UPDATE intents SET last_error=? WHERE id=? AND status='PENDING'", (type(exc).__name__, job["id"]))
                except sqlite3.Error:
                    # The durable intent is already committed; preserve the original failure.
                    pass
                raise


def synchronize_reader(reader, service):
    """One bounded on-demand sweep of a trusted ReplayScopeReader.

    Recover pending work first; restart scans from the beginning so a late UUID
    sorting before the previous cursor is not lost. This is not a scheduler.
    Reader storage must remain available; new records after a sweep are seen
    on the next sweep. No v1 state or normalized rows are modified.
    """
    recovered = service.resume()
    cursor, seen, cursors, outcomes = None, set(), set(), []
    while True:
        page = reader.read_graph_events(UUID(service.target.environment_id), limit=MAX_BATCH,
                                        after_event_id=cursor)
        items = tuple(page.items)
        ids = {str(item.handoff.event.event_id) for item in items}
        s.require(len(ids) == len(items) and not seen.intersection(ids) and len(seen | ids) <= MAX_EVENTS,
                  "duplicate or out-of-bound reader membership")
        seen.update(ids)
        if items:
            service.submit(items)
            outcomes.append(service.resume())
        cursor = page.next_after_event_id
        if cursor is None:
            break
        s.require(bool(items) and cursor not in cursors, "invalid reader cursor")
        cursors.add(cursor)
    return {"recovered": recovered, "scanned_events": len(seen), "batch_outcomes": outcomes}
