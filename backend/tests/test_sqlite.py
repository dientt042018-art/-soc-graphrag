import sqlite3
from pathlib import Path

import pytest

from soc_graphrag.infrastructure.sqlite import BUSY_TIMEOUT_MS, SQLiteDatabase


def test_wal_reads_across_connections_and_rolls_back(tmp_path: Path) -> None:
    database = SQLiteDatabase(tmp_path / "metadata" / "test.sqlite3")
    with database.connect() as writer:
        assert writer.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert writer.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert writer.execute("PRAGMA busy_timeout").fetchone() == (BUSY_TIMEOUT_MS,)
        writer.execute("CREATE TABLE smoke_test (value TEXT NOT NULL)")
        writer.execute("INSERT INTO smoke_test VALUES ('committed')")

    with database.connect() as writer:
        writer.execute("INSERT INTO smoke_test VALUES ('pending')")
        with database.connect() as reader:
            assert reader.execute("SELECT value FROM smoke_test").fetchall() == [("committed",)]

    with pytest.raises(RuntimeError, match="rollback check"):
        with database.connect() as writer:
            writer.execute("INSERT INTO smoke_test VALUES ('rolled back')")
            raise RuntimeError("rollback check")

    with database.connect() as reader:
        assert reader.execute("SELECT value FROM smoke_test ORDER BY rowid").fetchall() == [
            ("committed",),
            ("pending",),
        ]
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        reader.execute("SELECT 1")


def test_rejects_a_file_that_is_not_a_sqlite_database(tmp_path: Path) -> None:
    broken_database = tmp_path / "broken.sqlite3"
    broken_database.write_text("invalid database contents", encoding="utf-8")
    assert not SQLiteDatabase(broken_database).is_available()
