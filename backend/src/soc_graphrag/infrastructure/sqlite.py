import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

BUSY_TIMEOUT_MS = 2_000


class SQLiteDatabase:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Configure connection-local settings before opening a transaction.
        with closing(sqlite3.connect(self.path, autocommit=True)) as connection:
            connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            connection.execute("PRAGMA foreign_keys = ON")
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
            if mode != "wal":
                mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if mode != "wal":
                raise sqlite3.OperationalError("Could not enable SQLite WAL mode")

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
