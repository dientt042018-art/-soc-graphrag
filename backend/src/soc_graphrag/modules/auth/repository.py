"""Authoritative session and account writes on shared SQLite."""

import sqlite3
from uuid import uuid4

from .models import AuthError, Principal, now_ms

_SESSION = """
SELECT u.id,u.username,u.role,s.id,s.csrf,s.idle_until_ms
FROM auth_session s JOIN auth_user u ON s.user_id=u.id
WHERE s.id=? AND s.revoked_ms IS NULL AND s.expires_ms>? AND s.idle_until_ms>? AND u.active=1
"""


def session_row(db, session_id):
    stamp = now_ms()
    return db.execute(_SESSION, (session_id, stamp, stamp)).fetchone()


def require_current(db, principal: Principal, *, admin=False):
    row = session_row(db, principal.session_id)
    if row is None or row[0] != principal.user_id or row[2] != principal.role:
        raise AuthError(401, "SESSION_REQUIRED")
    if admin and row[2] != "admin":
        raise AuthError(403, "ADMIN_REQUIRED")


class AuthRepository:
    def __init__(self, database):
        self.database = database

    def session(self, session_id, idle_ms, *, touch=True):
        with self.database.read_only() as db:
            row = session_row(db, session_id)
        if not row:
            raise AuthError(401, "SESSION_REQUIRED")
        principal = Principal(*row[:5])
        # Coalesce concurrent touches while keeping the sliding timeout bounded.
        if touch and row[5] < now_ms() + idle_ms - min(30_000, idle_ms // 10):
            with self.database.connect(immediate=True) as db:
                require_current(db, principal)
                db.execute(
                    "UPDATE auth_session SET idle_until_ms=min(expires_ms,?) WHERE id=?",
                    (now_ms() + idle_ms, session_id),
                )
        return principal

    def credentials(self, username):
        with self.database.read_only() as db:
            return db.execute(
                "SELECT id,password_hash,active FROM auth_user WHERE username=?",
                (username,),
            ).fetchone()

    def start_session(self, user, session_id, csrf, old_id, absolute_ms, idle_ms):
        with self.database.connect(immediate=True) as db:
            stamp = now_ms()
            current = db.execute(
                "SELECT id,username,role FROM auth_user WHERE id=? AND password_hash=? AND active=1",
                (user[0], user[1]),
            ).fetchone()
            if current is None:
                raise AuthError(401, "INVALID_CREDENTIALS")
            if old_id:
                db.execute(
                    "UPDATE auth_session SET revoked_ms=? WHERE id=? AND revoked_ms IS NULL",
                    (stamp, old_id),
                )
            db.execute(
                "INSERT INTO auth_session VALUES (?,?,?,?,?,?,NULL)",
                (
                    session_id,
                    current[0],
                    csrf,
                    stamp,
                    stamp + absolute_ms,
                    stamp + min(idle_ms, absolute_ms),
                ),
            )
            return Principal(*current, session_id, csrf)

    def logout(self, principal):
        with self.database.connect(immediate=True) as db:
            db.execute(
                "UPDATE auth_session SET revoked_ms=? WHERE id=? AND user_id=? AND revoked_ms IS NULL",
                (now_ms(), principal.session_id, principal.user_id),
            )

    def list(self, principal, offset):
        with self.database.read_only() as db:
            require_current(db, principal, admin=True)
            return [
                self._public(row)
                for row in db.execute(
                    "SELECT id,username,role,active FROM auth_user ORDER BY username LIMIT 50 OFFSET ?",
                    (offset,),
                )
            ]

    @staticmethod
    def _public(row):
        return dict(id=row[0], username=row[1], role=row[2], active=bool(row[3]))

    def create(self, username, hash_value, role, principal=None):
        with self.database.connect(immediate=True) as db:
            if principal is not None:
                require_current(db, principal, admin=True)
            elif (
                db.execute("SELECT 1 FROM auth_user LIMIT 1").fetchone() is not None
                or role != "admin"
            ):
                raise AuthError(409, "ALREADY_BOOTSTRAPPED")
            user_id, stamp = str(uuid4()), now_ms()
            try:
                db.execute(
                    "INSERT INTO auth_user VALUES (?,?,?,?,1,?,?)",
                    (user_id, username, hash_value, role, stamp, stamp),
                )
            except sqlite3.IntegrityError:
                raise AuthError(409, "USERNAME_IN_USE") from None
            return self._public((user_id, username, role, 1))

    def update(self, principal, user_id, role, active):
        with self.database.connect(immediate=True) as db:
            require_current(db, principal, admin=True)
            row = db.execute(
                "SELECT id,username,role,active FROM auth_user WHERE id=?", (user_id,)
            ).fetchone()
            if not row:
                raise AuthError(404, "USER_UNAVAILABLE")
            next_role = role if role is not None else row[2]
            next_active = int(active) if active is not None else row[3]
            if (row[2], row[3]) == (next_role, next_active):
                return self._public(row)
            if (
                row[2] == "admin"
                and row[3]
                and (next_role != "admin" or not next_active)
            ):
                if not db.execute(
                    "SELECT 1 FROM auth_user WHERE active=1 AND role='admin' AND id<>?",
                    (user_id,),
                ).fetchone():
                    raise AuthError(409, "LAST_ACTIVE_ADMIN")
            stamp = now_ms()
            db.execute(
                "UPDATE auth_user SET role=?,active=?,updated_ms=? WHERE id=?",
                (next_role, next_active, stamp, user_id),
            )
            db.execute(
                "UPDATE auth_session SET revoked_ms=? WHERE user_id=? AND revoked_ms IS NULL",
                (stamp, user_id),
            )
            return self._public((user_id, row[1], next_role, next_active))

    def list_legacy(self, username, owner, target, environment, *, apply=False):
        with (
            self.database.connect(immediate=True)
            if apply
            else self.database.read_only() as db
        ):
            user = db.execute(
                "SELECT id FROM auth_user WHERE username=? AND active=1", (username,)
            ).fetchone()
            if not user:
                raise AuthError(404, "USER_UNAVAILABLE")
            rows = db.execute(
                "SELECT id FROM investigation_graph WHERE owner=? AND target_id=? AND environment_id=? "
                "AND owner_user_id IS NULL ORDER BY id",
                (owner, target, environment),
            ).fetchall()
            if apply:
                db.execute(
                    "UPDATE investigation_graph SET owner_user_id=? WHERE owner=? AND target_id=? "
                    "AND environment_id=? AND owner_user_id IS NULL",
                    (user[0], owner, target, environment),
                )
            return [row[0] for row in rows]
