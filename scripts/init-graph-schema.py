"""Check or explicitly initialize the selected graph schema on existing Neo4j."""

import argparse
import re
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from time import monotonic, sleep
from urllib.parse import urlsplit

from neo4j import READ_ACCESS, WRITE_ACCESS, Query, Session
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import ValidationError
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.modules.knowledge_graph.schema import GRAPH_SCHEMA_VERSION

SCHEMA_FILE = PROJECT_ROOT / "resources/graph_schema/v1.cypher"
SCHEMA_V21_FILE = PROJECT_ROOT / "resources/graph_schema/v2.1.cypher"
V21_DDL_SHA256 = "8724bfe1b928ed124e4842959b622a3823f6d2be2905396c953974e850abb3e8"
_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"
_NODE_UNIQUE = re.compile(
    rf"CREATE CONSTRAINT ({_IDENTIFIER}) IF NOT EXISTS\s+"
    rf"FOR \(n:({_IDENTIFIER})\) REQUIRE n\.({_IDENTIFIER}) IS UNIQUE"
)
_RELATIONSHIP_UNIQUE = re.compile(
    rf"CREATE CONSTRAINT ({_IDENTIFIER}) IF NOT EXISTS\s+"
    rf"FOR \(\)-\[r:({_IDENTIFIER})\]-\(\) REQUIRE r\.({_IDENTIFIER}) IS UNIQUE"
)
_RANGE = re.compile(
    rf"CREATE RANGE INDEX ({_IDENTIFIER}) IF NOT EXISTS\s+"
    rf"FOR \(n:({_IDENTIFIER})\) ON \((n\.{_IDENTIFIER}(?:, n\.{_IDENTIFIER})*)\)"
)


class SchemaError(RuntimeError):
    """A schema verification or compatibility check failed."""


@dataclass(frozen=True, slots=True)
class Definition:
    name: str
    entity: str
    label: str
    properties: tuple[str, ...]
    kind: str
    ddl: str

    def fits(self, row: dict, kind: str | None = None) -> bool:
        return (
            row["type"] == (self.kind if kind is None else kind)
            and row["entityType"] == self.entity
            and row["labelsOrTypes"] == [self.label]
            and tuple(row["properties"] or ()) == self.properties
        )


def definitions(version: str = GRAPH_SCHEMA_VERSION) -> tuple[Definition, ...]:
    if version not in {GRAPH_SCHEMA_VERSION, "2.1"}:
        raise SchemaError("Unsupported schema version")
    path = SCHEMA_V21_FILE if version == "2.1" else SCHEMA_FILE
    raw = path.read_bytes()
    if version == "2.1" and sha256(raw).hexdigest() != V21_DDL_SHA256:
        raise SchemaError("v2.1 DDL digest differs from accepted baseline")
    result = []
    for text in raw.decode("utf-8").split(";"):
        statement = text.strip()
        if not statement:
            continue
        if match := _NODE_UNIQUE.fullmatch(statement):
            name, label, prop = match.groups()
            result.append(
                Definition(name, "NODE", label, (prop,), "UNIQUENESS", statement)
            )
        elif match := _RELATIONSHIP_UNIQUE.fullmatch(statement):
            name, label, prop = match.groups()
            result.append(
                Definition(
                    name,
                    "RELATIONSHIP",
                    label,
                    (prop,),
                    "RELATIONSHIP_UNIQUENESS",
                    statement,
                )
            )
        elif match := _RANGE.fullmatch(statement):
            name, label, props = match.groups()
            result.append(
                Definition(
                    name,
                    "NODE",
                    label,
                    tuple(prop[2:] for prop in props.split(", ")),
                    "RANGE",
                    statement,
                )
            )
        else:
            raise SchemaError("The bundled schema contains an unsupported statement")
    counts = {"UNIQUENESS": 2, "RELATIONSHIP_UNIQUENESS": 13, "RANGE": 4} if version == "2.1" else {
        "UNIQUENESS": 4, "RELATIONSHIP_UNIQUENESS": 5, "RANGE": 2,
    }
    if Counter(item.kind for item in result) != counts or len({item.name for item in result}) != len(result):
        raise SchemaError("Unexpected schema definition counts or duplicate names")
    return tuple(result)


def read_catalog(session: Session) -> tuple[dict, dict]:
    constraints = session.run(
        Query(
            "SHOW CONSTRAINTS YIELD name, type, entityType, labelsOrTypes, properties, ownedIndex",
            timeout=5,
        )
    ).data()
    indexes = session.run(
        Query(
            "SHOW INDEXES YIELD name, type, entityType, labelsOrTypes, properties, owningConstraint, state",
            timeout=5,
        )
    ).data()
    return (
        {item["name"]: item for item in constraints},
        {item["name"]: item for item in indexes},
    )


def inspect_catalog(
    session: Session, expected: tuple[Definition, ...]
) -> tuple[tuple[Definition, ...], dict[str, str]]:
    constraints, indexes = read_catalog(session)
    v21 = any(item.name.startswith("kg21_") for item in expected)
    if v21:
        constraint_names = {item.name for item in expected if item.kind != "RANGE"}
        independent_names = {item.name for item in expected if item.kind == "RANGE"}
        backing_names = {row["ownedIndex"] for row in constraints.values()}
        if set(constraints) - constraint_names or any(
            name not in independent_names | backing_names and row["type"] != "LOOKUP"
            for name, row in indexes.items()
        ):
            raise SchemaError("Legacy or foreign catalog present; cutover requires inventory and explicit approval; no DDL submitted")
    elif any(name.startswith("kg21_") for name in (*constraints, *indexes)):
        raise SchemaError("v2.1 catalog present; v1 schema operations are blocked")
    missing = []
    states = {}
    for definition in expected:
        name = definition.name
        if definition.kind == "RANGE":
            existing = indexes.get(name)
            if name in constraints or (
                existing is not None
                and (
                    not definition.fits(existing)
                    or existing["owningConstraint"] is not None
                )
            ):
                raise SchemaError(
                    f"Schema conflict for {name}. Expected an independent RANGE index"
                )
            if existing is not None:
                states[name] = existing["state"]
                continue
        else:
            existing = constraints.get(name)
            if existing is not None:
                if not definition.fits(existing):
                    raise SchemaError(
                        f"Schema conflict for {name}. Constraint definition differs"
                    )
                backing_name = existing["ownedIndex"]
                backing = indexes.get(backing_name)
                if (
                    backing is None
                    or not definition.fits(backing, "RANGE")
                    or backing["owningConstraint"] != name
                ):
                    raise SchemaError(
                        f"Schema conflict for {name}. Expected matching owned RANGE index"
                    )
                states[backing_name] = backing["state"]
                continue
            if name in indexes:
                raise SchemaError(
                    f"Schema conflict for {name}. An index uses the required constraint name"
                )

        for other in (*constraints.values(), *indexes.values()):
            if definition.fits(other) or definition.fits(other, "RANGE"):
                raise SchemaError(
                    f"Schema conflict for {name}. {other['name']} already occupies its definition"
                )
        missing.append(definition)
    return tuple(missing), states


def require_online(
    session: Session, expected: tuple[Definition, ...], timeout: int
) -> int:
    deadline = monotonic() + timeout
    while True:
        missing, states = inspect_catalog(session, expected)
        if missing:
            raise SchemaError(
                "Missing definitions: " + ", ".join(item.name for item in missing)
            )
        failed = [name for name, state in states.items() if state == "FAILED"]
        if failed:
            raise SchemaError("Failed indexes: " + ", ".join(failed))
        pending = [name for name, state in states.items() if state != "ONLINE"]
        if not pending:
            return len(states)
        if monotonic() >= deadline:
            raise SchemaError(
                "Timed out waiting for ONLINE indexes: " + ", ".join(pending)
            )
        sleep(0.25)


def _server(session: Session) -> tuple[str, str]:
    info = session.run(
        Query(
            "CALL dbms.components() YIELD versions, edition RETURN versions[0] AS version, edition",
            timeout=5,
        )
    ).single(strict=True)
    if info["edition"] != "community" or not re.fullmatch(
        r"5\.26\.\d+", info["version"]
    ):
        raise SchemaError("Graph Schema requires Neo4j 5.26 Community")
    return info["version"], info["edition"]


def database_identity(session: Session, database: str, expected_id: str | None) -> str:
    rows = session.run(Query("CALL db.info() YIELD id, name RETURN id, name", timeout=5)).data()
    if len(rows) != 1 or rows[0]["name"] != database or not isinstance(rows[0]["id"], str) or not rows[0]["id"]:
        raise SchemaError("Cannot identify selected database")
    actual = rows[0]["id"]
    if expected_id is not None and actual != expected_id:
        raise SchemaError("Database identity mismatch")
    return actual


def require_empty_for_v21_apply(session: Session, missing: tuple[Definition, ...]) -> None:
    if missing and session.run(Query("MATCH (n) RETURN 1 AS present LIMIT 1", timeout=5)).data():
        raise SchemaError("Nonempty graph; no schema changes permitted before approved cutover")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database", required=True, help="Explicit Neo4j database name"
    )
    parser.add_argument("--schema-version", choices=(GRAPH_SCHEMA_VERSION, "2.1"),
                        default="2.1", help="Runtime v2.1 default; legacy v1 requires explicit selection")
    parser.add_argument("--expected-database-id", help="Required for v2.1 apply")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", action="store_true", help="Read-only verification (default)"
    )
    mode.add_argument("--apply", action="store_true", help="Create missing definitions")
    parser.add_argument("--online-timeout", type=int, default=30, metavar="SECONDS")
    args = parser.parse_args()
    if not args.database.strip() or args.database != args.database.strip():
        parser.error("--database must be a non-blank name")
    if not 1 <= args.online_timeout <= 600:
        parser.error("--online-timeout must be between 1 and 600 seconds")

    if args.schema_version == "2.1" and args.database == "system":
        parser.error("v2.1 schema cannot target the system database")
    if args.schema_version == "2.1" and args.apply and not args.expected_database_id:
        parser.error("v2.1 --apply requires --expected-database-id from a current inventory")

    submitted = 0
    try:
        settings = Settings()
        target = urlsplit(settings.neo4j_uri)
        expected = definitions(args.schema_version)
        mode_name = "apply" if args.apply else "check"
        with (
            open_driver(settings) as driver,
            driver.session(
                database=args.database,
                default_access_mode=WRITE_ACCESS if args.apply else READ_ACCESS,
            ) as session,
        ):
            version, edition = _server(session)
            print(
                f"Graph Schema {args.schema_version} {mode_name} on "
                f"{target.hostname}:{target.port or 7687}/{args.database} "
                f"(Neo4j {version} {edition})",
                flush=True,
            )
            if args.schema_version == "2.1" or args.expected_database_id:
                identity = database_identity(session, args.database, args.expected_database_id)
                print(f"Database ID: {identity}", flush=True)
            missing, states = inspect_catalog(session, expected)
            failed = [name for name, state in states.items() if state == "FAILED"]
            if failed:
                raise SchemaError("Failed indexes: " + ", ".join(failed))
            if args.apply:
                if args.schema_version == "2.1":
                    require_empty_for_v21_apply(session, missing)
                    database_identity(session, args.database, args.expected_database_id)
                for definition in missing:
                    submitted += 1
                    session.run(Query(definition.ddl, timeout=30)).consume()
            online = require_online(session, expected, args.online_timeout)
        print(
            f"PASS {sum(d.kind != 'RANGE' for d in expected)} uniqueness constraints, "
            f"{sum(d.kind == 'RANGE' for d in expected)} independent RANGE indexes, "
            f"{online} managed indexes ONLINE. DDL submitted: {submitted}"
        )
        return 0
    except SchemaError as exc:
        print(f"FAIL {exc}")
    except (DriverError, Neo4jError, OSError, ValidationError, ValueError) as exc:
        print(
            f"FAIL {type(exc).__name__}. Check the selected database, connection settings and privileges."
        )
    if submitted:
        print(
            f"DDL was submitted for {submitted} definition(s). Earlier changes may have committed. Check actual schema before retrying."
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
