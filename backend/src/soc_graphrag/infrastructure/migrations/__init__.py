import hashlib
import re
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent
_FILENAME = re.compile(r"([0-9]+)_([a-z][a-z0-9_]*)\.sql")
_PROTECTED = {sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT, sqlite3.SQLITE_ATTACH,
              sqlite3.SQLITE_DETACH, sqlite3.SQLITE_PRAGMA}


class MigrationError(RuntimeError):
    pass


def _statements(script: str) -> Iterator[str]:
    start = 0
    for match in re.finditer(";", script):
        end = match.end()
        statement = script[start:end]
        if sqlite3.complete_statement(statement):
            yield statement
            start = end
    if re.sub(r"--[^\n]*|/\*.*?\*/", "", script[start:], flags=re.DOTALL).strip():
        raise MigrationError("Migration has an incomplete SQL statement")


def _authorize(action, arg1, arg2, db_name, trigger) -> int:
    # SQLite runs this read-only check internally when adding a column to a STRICT table.
    if action == sqlite3.SQLITE_PRAGMA and arg1 == "quick_check":
        return sqlite3.SQLITE_OK
    if action in _PROTECTED or "schema_migrations" in (arg1, arg2):
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def apply_migrations(
    connection: sqlite3.Connection, directory: Path = MIGRATIONS_DIR
) -> tuple[int, ...]:
    """Apply the pending catalog inside the caller's BEGIN IMMEDIATE transaction."""
    if connection.autocommit is not True or not connection.in_transaction:
        raise MigrationError("Use SQLiteDatabase.connect(immediate=True) to run migrations")

    connection.execute("SAVEPOINT soc_migration_batch")
    try:
        applied = _apply(connection, directory)
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK TO soc_migration_batch")
            connection.execute("RELEASE soc_migration_batch")
        raise
    connection.execute("RELEASE soc_migration_batch")
    return applied


def _apply(connection: sqlite3.Connection, directory: Path) -> tuple[int, ...]:
    catalog: dict[int, tuple[str, str, str]] = {}
    for path in sorted(directory.glob("*.sql")):
        match = _FILENAME.fullmatch(path.name)
        if match is None or int(match[1]) < 1 or int(match[1]) in catalog:
            raise MigrationError(f"Invalid or duplicate migration filename: {path.name}")
        raw = path.read_bytes()
        catalog[int(match[1])] = (match[2], hashlib.sha256(raw).hexdigest(), raw.decode("utf-8"))
    versions = sorted(catalog)
    if not versions or versions != list(range(1, len(versions) + 1)):
        raise MigrationError("Migration catalog must start at version 1 and contain no gaps")

    connection.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY NOT NULL CHECK(version > 0),
            name TEXT NOT NULL,
            checksum TEXT NOT NULL CHECK(length(checksum) = 64 AND checksum NOT GLOB '*[^0-9a-f]*'),
            applied_at TEXT NOT NULL
        )
    """)
    history = connection.execute(
        "SELECT version, name, checksum FROM schema_migrations ORDER BY version"
    ).fetchall()
    if [row[0] for row in history] != versions[:len(history)]:
        raise MigrationError("Applied migration history does not match the local catalog")
    for version, name, checksum in history:
        if catalog[version][:2] != (name, checksum):
            raise MigrationError(f"Applied migration {version} has a different name or checksum")

    pending = versions[len(history):]
    for version in pending:
        name, checksum, script = catalog[version]
        # execute() keeps the explicit transaction intact. The authorizer blocks
        # transaction-control statements and catalog mutations inside SQL files.
        connection.set_authorizer(_authorize)
        try:
            for statement in _statements(script):
                connection.execute(statement)
        except sqlite3.Error as exc:
            raise MigrationError(f"Migration {version} ({name}) failed: {exc}") from exc
        finally:
            connection.set_authorizer(None)
        connection.execute(
            "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
            (version, name, checksum, datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")),
        )
    return tuple(pending)
