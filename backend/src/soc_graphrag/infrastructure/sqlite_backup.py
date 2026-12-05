import sqlite3
from contextlib import closing
from pathlib import Path


def backup_database(path: Path, destination: Path) -> None:
    """Take a checked snapshot. The caller holds the source writer lock."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb"):
        pass
    try:
        with (
            closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(destination)) as backup,
        ):
            source.backup(backup)
            if backup.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("SQLite backup failed integrity_check")
    except BaseException:
        destination.unlink()
        raise
