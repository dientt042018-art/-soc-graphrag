"""Read-only catalog verification for FIX.06A on a dedicated Neo4j instance.

No connection defaults from SOC settings, no DDL writes, no data modifications.
"""

import argparse
import os
import re
import sys

from soc_graphrag.modules.knowledge_graph.schema_v21 import RELATIONSHIP_TARGETS


def expected_catalog():
    constraints = {
        "kg21_event_id": ("UNIQUENESS", "NODE", "Event", ("record_id",)),
        "kg21_entity_id": ("UNIQUENESS", "NODE", "Entity", ("entity_id",)),
    }
    constraints.update({
        f"kg21_{kind.lower()}_id": ("RELATIONSHIP_UNIQUENESS", "RELATIONSHIP", kind, ("rel_id",))
        for kind in RELATIONSHIP_TARGETS
    })
    indexes = {
        "kg21_event_scope_class_time": ("RANGE", "NODE", "Event", ("environment_id", "class_uid", "record_time_ms")),
        "kg21_event_sensor_flow": ("RANGE", "NODE", "Event", ("environment_id", "sensor_scope", "native_flow_id")),
        "kg21_auth_host_time": ("RANGE", "NODE", "Authentication", ("environment_id", "host_scope", "record_time_ms")),
        "kg21_entity_value": ("RANGE", "NODE", "Entity", ("environment_id", "entity_type", "identity_value")),
    }
    return constraints, indexes


def _matches(row, signature):
    kind, entity, label, properties = signature
    return (row["type"] == kind and row["entityType"] == entity and
            row["labelsOrTypes"] == [label] and tuple(row["properties"] or ()) == properties)


def verify_catalog(constraint_rows, index_rows):
    """Detect wrong shapes, missing objects, foreign schemas and non-online indexes."""
    expected_constraints, expected_indexes = expected_catalog()
    constraints = {r["name"]: r for r in constraint_rows}
    indexes = {r["name"]: r for r in index_rows}
    if set(constraints) != set(expected_constraints):
        raise ValueError("Unexpected/missing constraints: " + str(sorted(set(constraints) ^ set(expected_constraints))))
    allowed_indexes = set(expected_indexes)
    for name, signature in expected_constraints.items():
        row = constraints[name]
        if not _matches(row, signature):
            raise ValueError(f"Constraint differs: {name}")
        backing = row["ownedIndex"]
        if backing not in indexes:
            raise ValueError(f"Missing owned index: {name}")
        index = indexes[backing]
        if not _matches(index, ("RANGE", *signature[1:])) or index["owningConstraint"] != name:
            raise ValueError(f"Owned index differs: {name}")
        if index["state"] != "ONLINE":
            raise ValueError(f"Owned index not ONLINE: {name}")
        allowed_indexes.add(backing)
    for name, signature in expected_indexes.items():
        row = indexes.get(name)
        if row is None or not _matches(row, signature) or row["owningConstraint"] is not None:
            raise ValueError(f"Independent index missing or differs: {name}")
        if row["state"] != "ONLINE":
            raise ValueError(f"Independent index not ONLINE: {name}")
    foreign = set(indexes) - allowed_indexes
    if any(indexes[name]["type"] != "LOOKUP" for name in foreign):
        raise ValueError("Unexpected non-lookup indexes; use a dedicated v2.1 target")
    return len(expected_constraints), len(expected_indexes), len(allowed_indexes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uri", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--expected-database-id", required=True)
    args = parser.parse_args()
    password = os.environ.get("SOC_KG21_TEST_PASSWORD")
    if not password:
        parser.error("Set SOC_KG21_TEST_PASSWORD for the dedicated test instance")
    from neo4j import READ_ACCESS, GraphDatabase, Query
    from neo4j.exceptions import DriverError, Neo4jError

    try:
        with (
            GraphDatabase.driver(args.uri, auth=(args.user, password)) as driver,
            driver.session(database=args.database, default_access_mode=READ_ACCESS) as session,
        ):
            def read(query):
                return session.run(Query(query, timeout=10)).data()

            identity = read("CALL db.info() YIELD id, name RETURN id, name")
            if identity != [{"id": args.expected_database_id, "name": args.database}]:
                raise ValueError("Database ID or name mismatch")
            info = read("CALL dbms.components() YIELD versions, edition RETURN versions[0] AS version, edition")
            if len(info) != 1 or info[0]["edition"] != "community" or not re.fullmatch(r"5\.26\.\d+", info[0]["version"]):
                raise ValueError("Expected project-pinned Neo4j 5.26 Community")
            if read("MATCH (n) RETURN 1 AS present LIMIT 1"):
                raise ValueError("FIX.06A requires an empty dedicated graph (including no GraphSyncTarget)")
            constraints = read("SHOW CONSTRAINTS YIELD name, type, entityType, labelsOrTypes, properties, ownedIndex")
            indexes = read("SHOW INDEXES YIELD name, type, entityType, labelsOrTypes, properties, owningConstraint, state")
            counts = verify_catalog(constraints, indexes)
            if read("CALL db.info() YIELD id, name RETURN id, name") != identity:
                raise ValueError("Database changed during verification")
        print(f"PASS: {counts[0]} constraints, {counts[1]} independent indexes, {counts[2]} managed indexes ONLINE; no graph data written")
        return 0
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    except (DriverError, Neo4jError, OSError) as exc:
        print(f"FAIL: {type(exc).__name__}; check isolated target and credentials", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
