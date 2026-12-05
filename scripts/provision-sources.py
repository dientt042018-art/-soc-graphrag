import argparse
import sqlite3
from pathlib import Path

from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.infrastructure.sqlite_backup import backup_database
from soc_graphrag.modules.source_registry.errors import Conflict, SourcePersistenceError
from soc_graphrag.modules.source_registry.provisioning import (
    load_config,
    provision_sources,
)
from soc_graphrag.modules.source_registry.repository import SourceRepository


def main() -> int:
    parser = argparse.ArgumentParser(description="Provision the development Source Registry explicitly")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "resources/source_registry/development.json")
    parser.add_argument("--expect-database", type=Path, required=True)
    parser.add_argument("--backup", type=Path, help="New SQLite backup file, required when applying")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    try:
        config = load_config(args.config)
    except (OSError, ValueError):
        parser.error("Invalid or unreadable provisioning configuration")
    path = Settings().sqlite_database
    if path != args.expect_database.resolve() or not path.is_file():
        parser.error("Expected an existing migrated database at the confirmed Settings path")
    if args.dry_run and args.backup is not None:
        parser.error("Dry run does not create a backup")
    if not args.dry_run and (args.backup is None or args.backup.resolve() == path):
        parser.error("Applying requires a new backup file distinct from the SOC database")

    database = SQLiteDatabase(path)
    try:
        if args.dry_run:
            with database.read_only() as connection:
                result = provision_sources(SourceRepository(connection), config, dry_run=True)
        else:
            with database.connect(immediate=True) as connection:
                repository = SourceRepository(connection)
                plan = provision_sources(repository, config, dry_run=True)
                if plan.created:
                    backup_path = args.backup.resolve()
                    backup_database(path, backup_path)
                    print(f"SQLite backup verified: {backup_path}")
                    result = provision_sources(repository, config)
                    if connection.execute("PRAGMA foreign_key_check").fetchall():
                        raise RuntimeError("SQLite foreign key check failed")
                    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                        raise RuntimeError("SQLite integrity check failed")
                else:
                    result = plan
    except Conflict as exc:
        parser.exit(1, f"Provisioning conflict: {exc}; created=0\n")
    except (SourcePersistenceError, sqlite3.Error, OSError, RuntimeError, ValueError):
        parser.exit(1, "Provisioning failed. Verify the migrated database and backup path. No changes committed.\n")

    print(f"SQLite: {path}")
    label = "would_create" if args.dry_run else "created"
    print(f"{label}={result.created} unchanged={result.unchanged} conflicts=0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
