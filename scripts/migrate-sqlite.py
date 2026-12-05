import argparse
from pathlib import Path

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.infrastructure.sqlite_backup import backup_database


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply pending SOC SQLite migrations explicitly")
    parser.add_argument("--expect-database", type=Path, required=True, help="Expected effective Settings path")
    parser.add_argument("--backup", type=Path, help="New backup file path (required if the database exists)")
    args = parser.parse_args()
    path = Settings().sqlite_database
    if path != args.expect_database.resolve():
        parser.error("Effective SQLite path differs from --expect-database")
    if path.exists() and args.backup is None:
        parser.error("--backup is required for an existing SQLite database")
    if args.backup is not None and args.backup.resolve() == path:
        parser.error("The backup must have a different path than the SOC database")

    with SQLiteDatabase(path).connect(immediate=True) as connection:
        if args.backup is not None:
            backup_path = args.backup.resolve()
            backup_database(path, backup_path)
            print(f"SQLite backup verified: {backup_path}")
        applied = apply_migrations(connection)
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("SQLite foreign_key_check reported violations")
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError("SQLite integrity_check reported violations")
    print(f"SQLite: {path}")
    print(f"Applied versions: {', '.join(map(str, applied)) or 'none'}")


if __name__ == "__main__":
    main()
