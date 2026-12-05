import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

BUSY_TIMEOUT_MS = 2_000


class SQLiteDatabase:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def read_only(self) -> Iterator[sqlite3.Connection]:
        """Take a read snapshot without creating a database or changing its journal mode."""
        uri = self.path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, autocommit=True)) as connection:
            connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.autocommit = False
            with connection:
                yield connection

    @contextmanager
    def connect(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Configure connection-local settings before opening a transaction.
        with closing(sqlite3.connect(self.path, autocommit=True)) as connection:
            connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA synchronous = FULL")
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
            if mode != "wal":
                mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if mode != "wal":
                raise sqlite3.OperationalError("Could not enable SQLite WAL mode")

            if immediate:
                # In autocommit=True, commit()/rollback() and the connection context are no-ops.
                connection.execute("BEGIN IMMEDIATE")
                try:
                    yield connection
                    connection.execute("COMMIT")
                finally:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
            else:
                connection.autocommit = False
                with connection:
                    yield connection

    def is_available(self) -> bool:
        try:
            with self.connect() as connection:
                connection.execute("SELECT count(*) FROM main.sqlite_schema").fetchone()
            return True
        except (OSError, sqlite3.Error):
            return False
