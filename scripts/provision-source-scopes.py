"""Provision the reviewed DS.02 scope plan into an existing registry (dry-run default)."""

import argparse
import sqlite3
from pathlib import Path

from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.infrastructure.sqlite_backup import backup_database
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.scope import apply_scopes, load_scope_plan, verify_dataset


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument(
        "--plan", type=Path, default=PROJECT_ROOT / "resources/source_registry/development-ds02-scopes.json"
    )
    parser.add_argument("--expect-database", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    try:
        path = Settings().sqlite_database
        if path != args.expect_database.resolve() or not path.is_file():
            raise ValueError("Confirm an existing Settings database")
        if args.apply != (args.backup is not None) or (args.backup and args.backup.resolve() == path):
            raise ValueError("Apply requires a distinct new backup; dry-run does not take a backup")
        plan = load_scope_plan(args.plan)
        verify_dataset(plan, args.dataset)
        db = SQLiteDatabase(path)
        manager = db.connect(immediate=True) if args.apply else db.read_only()
        with manager as connection:
            repository = SourceRepository(connection)
            count = apply_scopes(repository, plan)
            if args.apply and count:
                backup_database(path, args.backup.resolve())
                apply_scopes(repository, plan, dry_run=False)
                if (
                    connection.execute("PRAGMA foreign_key_check").fetchall()
                    or connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                ):
                    raise RuntimeError("SQLite integrity failure")
        print(f"{'updated' if args.apply else 'would_update'}={count} unchanged={len(plan.assignments)-count}")
        return 0
    except (OSError, ValueError, RuntimeError, sqlite3.Error, KeyError, TypeError) as exc:
        parser.exit(1, f"Scope provisioning failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
