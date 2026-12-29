"""SQLite documents scoped to the configured local workspace and graph target."""

import hashlib
import json
from time import time_ns

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.auth.models import current
from soc_graphrag.modules.auth.repository import require_current


def now():
    return time_ns() // 1_000_000


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False, sort_keys=True)


class Missing(Exception):
    pass


class Conflict(Exception):
    pass


class Invalid(Exception):
    pass


class Repository:
    def __init__(self, database: SQLiteDatabase, target_id, environment_id):
        self.database = database
        self.context = ("local", str(target_id), str(environment_id))

    def _row(self, db, graph_id):
        result = db.execute(
            "SELECT id,title,revision,created_ms,updated_ms,document FROM investigation_graph "
            "WHERE id=? AND owner=? AND target_id=? AND environment_id=? AND owner_user_id=?",
            (graph_id, *self.context, current().user_id))
        row = result.fetchone()
        if row is None:
            raise Missing()
        return dict(zip((column[0] for column in result.description), row, strict=True))

    def create(self, graph_id, title):
        with self.database.connect(immediate=True) as db:
            require_current(db, current())
            stamp = now()
            db.execute("INSERT INTO investigation_graph (id,owner,target_id,environment_id,title,revision,created_ms,updated_ms,"
                       "document,owner_user_id) VALUES (?,?,?,?,?,1,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                       (graph_id, *self.context, title, stamp, stamp, '{"nodes":{},"links":{},"notes":{},"view":{}}',
                        current().user_id))
            return self._row(db, graph_id)["revision"]

    def list(self, offset):
        with self.database.read_only() as db:
            return [dict(id=k, title=t, revision=r, updated_ms=u) for k,t,r,u in db.execute(
                "SELECT id,title,revision,updated_ms FROM investigation_graph "
                "WHERE owner=? AND target_id=? AND environment_id=? AND owner_user_id=? ORDER BY updated_ms DESC,id LIMIT 50 OFFSET ?",
                (*self.context, current().user_id, offset))]

    def get(self, graph_id):
        with self.database.read_only() as db:
            row = self._row(db, graph_id)
        row["document"] = json.loads(row["document"])
        return row

    @staticmethod
    def operation(save):
        return str(save.mutation_id), hashlib.sha256(encode(save.model_dump(mode="json")).encode()).hexdigest()

    def _receipt(self, db, graph_id, operation):
        token, digest = operation
        row = db.execute("SELECT fingerprint,revision FROM investigation_mutation WHERE graph_id=? AND id=?",
                         (graph_id, token)).fetchone()
        if row and row[0] != digest:
            raise Conflict()
        return row[1] if row else None

    def receipt(self, graph_id, operation):
        with self.database.read_only() as db:
            self._row(db, graph_id)
            return self._receipt(db, graph_id, operation)

    def update(self, graph_id, save, operation, title, document):
        payload = encode(document)
        if len(payload.encode()) > 1_048_576:
            raise Invalid()
        with self.database.connect(immediate=True) as db:
            require_current(db, current())
            row = self._row(db, graph_id)
            previous = self._receipt(db, graph_id, operation)
            if previous is not None:
                return previous
            if row["revision"] != save.expected_revision:
                raise Conflict()
            revision = row["revision"] + 1
            db.execute("UPDATE investigation_graph SET title=?,revision=?,updated_ms=?,document=? WHERE id=?",
                       (title, revision, now(), payload, graph_id))
            db.execute("INSERT INTO investigation_mutation VALUES (?,?,?,?)", (graph_id, *operation, revision))
            db.execute("DELETE FROM investigation_mutation WHERE graph_id=? AND revision<=?",
                       (graph_id, revision-100))
            return revision

    def delete(self, graph_id, revision):
        with self.database.connect(immediate=True) as db:
            require_current(db, current())
            if self._row(db, graph_id)["revision"] != revision:
                raise Conflict()
            db.execute("DELETE FROM investigation_graph WHERE id=?", (graph_id,))

    def stage_import(self, graph_id, import_id, claim, expires):
        with self.database.connect(immediate=True) as db:
            require_current(db, current())
            self._row(db, graph_id)
            serialized = encode(claim)
            existing = db.execute("SELECT id,expires_ms FROM investigation_import WHERE graph_id=? AND document=? AND user_id=? AND session_id=?",
                                  (graph_id, serialized, current().user_id, current().session_id)).fetchone()
            if existing:
                if existing[1] <= now():
                    raise Invalid()
                return existing[0]
            count = db.execute("SELECT count(*) FROM investigation_import WHERE graph_id=?", (graph_id,)).fetchone()[0]
            if count >= 24:
                raise Invalid()
            db.execute("INSERT INTO investigation_import VALUES (?,?,?,?,?,?)",
                       (graph_id, import_id, expires, serialized, current().user_id, current().session_id))
            return import_id

    def staged(self, graph_id):
        with self.database.read_only() as db:
            self._row(db, graph_id)
            principal = current()
            return {key: (json.loads(payload), expires, (user, session) == (principal.user_id, principal.session_id))
                    for key, payload, expires, user, session in db.execute(
                        "SELECT id,document,expires_ms,user_id,session_id FROM investigation_import WHERE graph_id=?",
                        (graph_id,))}
