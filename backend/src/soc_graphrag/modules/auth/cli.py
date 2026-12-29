"""Local workspace account bootstrap and legacy graph mapping."""

import argparse
import getpass
import sys
from uuid import UUID

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase

from .models import AuthError
from .repository import AuthRepository
from .service import (
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    normalize_username,
    password_hash,
)

PASSWORD_LENGTH_HINT = f"{PASSWORD_MIN_LENGTH}–{PASSWORD_MAX_LENGTH} characters"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    bootstrap = commands.add_parser("bootstrap-admin")
    bootstrap.add_argument("--username", required=True)
    mapping = commands.add_parser("assign-legacy")
    mapping.add_argument("--username", required=True)
    mapping.add_argument("--legacy-owner", required=True)
    mapping.add_argument("--target", required=True, type=UUID)
    mapping.add_argument("--environment", required=True, type=UUID)
    mapping.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    database = SQLiteDatabase(Settings().sqlite_database)
    if args.command == "migrate":
        with database.connect(immediate=True) as db:
            applied = apply_migrations(db)
        print("Migrations applied", applied)
        return
    repo = AuthRepository(database)
    try:
        name = normalize_username(args.username)
        if args.command == "bootstrap-admin":
            if not sys.stdin.isatty():
                parser.error("Use an interactive terminal for hidden password entry")
            password = getpass.getpass(
                f"Initial admin password ({PASSWORD_LENGTH_HINT}): "
            )
            if password != getpass.getpass("Repeat password: "):
                parser.error("Passwords differ")
            repo.create(name, password_hash(password), "admin")
            print("Administrator created")
        else:
            graphs = repo.list_legacy(
                name,
                args.legacy_owner,
                str(args.target),
                str(args.environment),
                apply=args.apply,
            )
            print("Assigned" if args.apply else "Preview", len(graphs))
            for graph in graphs:
                print(graph)
    except AuthError as error:
        message = (
            f"Password must be {PASSWORD_LENGTH_HINT}."
            if error.detail == "PASSWORD_LENGTH"
            else error.detail
        )
        parser.exit(1, message + "\n")


if __name__ == "__main__":
    main()
