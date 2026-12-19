"""KG.INT.01A: read-only inventory of the existing configured project databases."""

import argparse
import json
import sqlite3
from hashlib import sha256
from urllib.parse import urlsplit

TABLES = (
    "environments", "ingestion_clients", "data_sources", "source_bindings",
    "raw_records", "raw_delivery_receipts", "raw_quarantine", "raw_processing_state",
    "normalized_events", "normalized_event_raw_refs", "graph_sync_jobs",
    "graph_sync_job_items", "graph_projection_state",
)


def sqlite_inventory(path, migration_dir):
    # Never create or migrate the configured database. No payloads or credentials.
    from soc_graphrag.infrastructure.sqlite import SQLiteDatabase

    with SQLiteDatabase(path).read_only() as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        def rows(sql):
            return [dict(row) for row in conn.execute(sql)]

        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        )}
        result = {"path": str(path), "counts": {
            table: conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            if table in tables else None for table in TABLES
        }}
        result["migrations"] = rows(
            "SELECT version,name,checksum FROM schema_migrations ORDER BY version"
        ) if "schema_migrations" in tables else []
        expected = [{"version": int(p.name.split('_', 1)[0]),
                     "name": p.stem.split('_', 1)[1],
                     "checksum": sha256(p.read_bytes()).hexdigest()}
                    for p in sorted(migration_dir.glob("*.sql"))]
        result["migration_catalog_exact"] = result["migrations"] == expected
        result["quick_check"] = [row[0] for row in conn.execute("PRAGMA quick_check")]
        result["foreign_key_violation_count"] = sum(1 for _ in conn.execute("PRAGMA foreign_key_check"))
        if "normalized_events" in tables:
            result["normalized_groups"] = rows("""
                SELECT environment_id,source_id,class_uid,graph_eligible,validation_status,
                       json_extract(mapping_ref_json,'$.mapping_id') AS mapping_id,
                       json_extract(mapping_ref_json,'$.mapping_version') AS mapping_version,
                       json_extract(mapping_ref_json,'$.config_sha256') AS config_sha256,
                       count(*) AS count
                FROM normalized_events GROUP BY 1,2,3,4,5,6,7,8 ORDER BY 1,2,3,4,5,6,7,8
            """)
        if "raw_records" in tables:
            result["archived_scope_groups"] = rows("""
                SELECT environment_id,source_id,producer_hint,
                    CASE WHEN json_type(source_config,'$.soc_identity_scope')='object'
                         THEN 'PRESENT_UNVERIFIED' ELSE 'ABSENT_OR_INVALID' END AS scope_metadata,
                    count(*) AS count
                FROM raw_records GROUP BY 1,2,3,4 ORDER BY 1,2,3,4
            """)
        if "graph_sync_jobs" in tables:
            result["sync_jobs"] = rows("""
                SELECT target_id,database_id,environment_id,status,compatibility,count(*) AS count
                FROM graph_sync_jobs GROUP BY 1,2,3,4,5 ORDER BY 1,2,3,4,5
            """)
        if "graph_sync_job_items" in tables:
            result["sync_items"] = rows("SELECT status,count(*) AS count FROM graph_sync_job_items GROUP BY status")
        if "graph_projection_state" in tables:
            result["projection_state"] = rows("SELECT target_id,compatibility,count(*) AS count FROM graph_projection_state GROUP BY 1,2")
        return result


def graph_inventory(tx):
    def rows(query):
        return tx.run(query).data()

    identity = rows("CALL db.info() YIELD id,name RETURN id,name")
    version = rows("CALL dbms.components() YIELD versions,edition RETURN versions[0] AS version,edition")
    constraints = rows("SHOW CONSTRAINTS YIELD name,type,entityType,labelsOrTypes,properties,ownedIndex RETURN * ORDER BY name")
    indexes = rows("SHOW INDEXES YIELD name,type,entityType,labelsOrTypes,properties,owningConstraint,state RETURN * ORDER BY name")
    nodes = rows("MATCH (n) RETURN count(n) AS count")[0]["count"]
    rels = rows("MATCH ()-[r]->() RETURN count(r) AS count")[0]["count"]
    labels = rows("MATCH (n) RETURN labels(n) AS labels,count(*) AS count ORDER BY labels")
    versions = rows("MATCH (n) WHERE n:Event OR n:NormalizedRecord RETURN n.graph_schema_version AS schema,n.projection_version AS projection,count(*) AS count")
    types = rows("MATCH ()-[r]->() RETURN type(r) AS type,count(*) AS count ORDER BY type")
    markers = rows("MATCH (n:GraphSyncTarget) RETURN n.marker_version AS version,count(n) AS count ORDER BY version")
    # Name prefix alone is not a schema compatibility proof. Use the accepted checker.
    v21_exact = False
    if any(x["name"].startswith("kg21_") for x in constraints):
        from soc_graphrag.modules.knowledge_graph.projection_v21 import _catalog
        from soc_graphrag.modules.knowledge_graph.schema_v21 import SchemaV21Error
        try:
            _catalog(tx)
            v21_exact = True
        except SchemaV21Error:
            pass
    return {"database": identity, "server": version, "nodes": nodes, "relationships": rels,
            "labels": labels, "relationship_types": types, "projection_versions": versions,
            "event_nodes": sum(x["count"] for x in labels if "Event" in x["labels"]),
            "entity_nodes": sum(x["count"] for x in labels if "Entity" in x["labels"]),
            "administrative_nodes": sum(x["count"] for x in markers),
            "v1_marker_count": sum(x["count"] for x in markers if x["version"] == 1),
            "v2_marker_count": sum(x["count"] for x in markers if x["version"] == 2),
            "ownership_markers": markers, "constraints": constraints, "indexes": indexes,
            "v21_catalog_exact": v21_exact}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, choices=["neo4j"],
                        help="Existing application database, not system")
    args = parser.parse_args()
    report = {"milestone": "KG.INT.01A", "mode": "read-only", "errors": {}}
    try:
        from neo4j.exceptions import DriverError, Neo4jError
        from soc_graphrag.core.config import PROJECT_ROOT, Settings
        from soc_graphrag.infrastructure.neo4j import open_driver
        settings = Settings()
        uri = urlsplit(settings.neo4j_uri)
        report["configured_target"] = {"host": uri.hostname, "port": uri.port or 7687,
                                       "database": args.database}
    except (ImportError, OSError, TypeError, ValueError) as exc:
        report["errors"]["configuration"] = type(exc).__name__
        print(json.dumps(report, indent=2))
        return 1
    try:
        report["sqlite"] = sqlite_inventory(settings.sqlite_database,
            PROJECT_ROOT / "backend/src/soc_graphrag/infrastructure/migrations")
    except (OSError, sqlite3.Error, ValueError) as exc:
        report["errors"]["sqlite"] = type(exc).__name__
    try:
        if not settings.neo4j_password.get_secret_value():
            raise ValueError("Neo4j password not configured")
        with open_driver(settings) as driver, driver.session(database=args.database) as session:
            report["neo4j"] = session.execute_read(graph_inventory)
    except (DriverError, Neo4jError, OSError, ValueError) as exc:
        report["errors"]["neo4j"] = type(exc).__name__
    # Report partial inventory if a dependency is unavailable; no automatic repair.
    print(json.dumps(report, indent=2, default=str, ensure_ascii=False))
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
