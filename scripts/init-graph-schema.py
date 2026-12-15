"""Check or explicitly initialize Graph Schema v1 on Neo4j Community."""

import argparse
import re
from collections import Counter
from dataclasses import dataclass
from time import monotonic, sleep
from urllib.parse import urlsplit

from neo4j import READ_ACCESS, WRITE_ACCESS, Query, Session
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import ValidationError
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.modules.knowledge_graph.schema import GRAPH_SCHEMA_VERSION

SCHEMA_FILE = PROJECT_ROOT / "resources/graph_schema/v1.cypher"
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


def definitions() -> tuple[Definition, ...]:
    result = []
    for text in SCHEMA_FILE.read_text(encoding="utf-8").split(";"):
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
    if Counter(item.kind for item in result) != {
        "UNIQUENESS": 4,
        "RELATIONSHIP_UNIQUENESS": 5,
        "RANGE": 2,
    } or len({item.name for item in result}) != len(result):
        raise SchemaError(
            "The bundled schema must contain 4 node constraints, 5 relationship constraints and 2 distinctly named indexes"
        )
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
        raise SchemaError("Graph Schema v1 requires Neo4j 5.26 Community")
    return info["version"], info["edition"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database", required=True, help="Explicit Neo4j database name"
    )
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

    submitted = 0
    try:
        settings = Settings()
        target = urlsplit(settings.neo4j_uri)
        expected = definitions()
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
                f"Graph Schema {GRAPH_SCHEMA_VERSION} {mode_name} on "
                f"{target.hostname}:{target.port or 7687}/{args.database} "
                f"(Neo4j {version} {edition})",
                flush=True,
            )
            missing, states = inspect_catalog(session, expected)
            failed = [name for name, state in states.items() if state == "FAILED"]
            if failed:
                raise SchemaError("Failed indexes: " + ", ".join(failed))
            if args.apply:
                for definition in missing:
                    submitted += 1
                    session.run(Query(definition.ddl, timeout=30)).consume()
            online = require_online(session, expected, args.online_timeout)
        print(
            f"PASS 9 uniqueness constraints, 2 independent RANGE indexes, {online} managed indexes ONLINE. DDL submitted: {submitted}"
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
