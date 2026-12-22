"""Read-only dashboard aggregates over the existing local archive and graph."""

import json
import sqlite3
from collections import Counter
from datetime import UTC, datetime
from functools import lru_cache
from itertools import batched
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from neo4j import unit_of_work
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import UUID4, ValidationError

from soc_graphrag.api.source_registry import Database
from soc_graphrag.cdm_core.contracts import ConfigurationError, MappingReference
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.modules.knowledge_graph.runtime_sync_v21 import VERSION, RuntimeTarget
from soc_graphrag.modules.knowledge_graph.schema_v21 import (
    RELATIONSHIP_TARGETS,
    SchemaV21Error,
)
from soc_graphrag.modules.knowledge_graph.synchronization.models import (
    SyncError,
    TargetMismatch,
)
from soc_graphrag.modules.knowledge_graph.synchronization.repository import (
    GraphSyncRepository,
)
from soc_graphrag.modules.knowledge_graph.synchronization.target import (
    sqlite_owner_pin,
    target_writer_lock,
)
from soc_graphrag.modules.normalization.mapping.registry import MappingRegistry
from soc_graphrag.modules.source_registry.errors import NotFound, SourcePersistenceError
from soc_graphrag.modules.source_registry.repository import SourceRepository

router = APIRouter(prefix="/api/v1/dashboard", tags=["Dashboard"])
Timestamp = Annotated[int, Query(ge=-8640000000000000, le=8640000000000000)]
# OCSF Detection Finding, the class targeted by the Suricata alert mapping.
ALERT_CLASS = 2004
BUCKET_WIDTHS = (
    60_000,
    300_000,
    900_000,
    3_600_000,
    21_600_000,
    86_400_000,
    604_800_000,
)


@lru_cache(maxsize=1)
def _mapping_registry():
    return MappingRegistry.from_directory(allow_draft=True)


def _distribution(db, where, params, diagnostics):
    try:
        registry = _mapping_registry()
    except (ConfigurationError, OSError, ValueError):
        registry = None
        diagnostics.append("MAPPING_CATALOG_UNAVAILABLE")
    types, producers = Counter(), Counter()
    for ref, class_uid, count in db.execute(
        f"SELECT mapping_ref_json, class_uid, count(*) FROM normalized_events {where} "
        "GROUP BY mapping_ref_json, class_uid",
        params,
    ):
        mapping = None
        if registry is not None:
            try:
                reference = MappingReference.model_validate_json(ref)
                if reference.class_uid == class_uid:
                    mapping = registry.get_prepared(reference)
            except ValidationError:
                pass
        types[mapping.original_event_type if mapping else "Unknown"] += count
        producers[mapping.producer_type if mapping else "Unknown"] += count
    if types["Unknown"] and registry is not None:
        diagnostics.append("UNVERIFIED_MAPPING_REFERENCE")
    return (
        [{"event_type": key, "count": value} for key, value in sorted(types.items())],
        [{"producer": key, "count": value} for key, value in sorted(producers.items())],
    )


def _timeline(db, where, params, first, last):
    if first is None or last is None or first > last:
        return []
    minimum_width = (last - first) // 60 + 1
    width = next(
        (unit for unit in BUCKET_WIDTHS if unit >= minimum_width), minimum_width
    )
    counts = {
        bucket: (total, alerts)
        for bucket, total, alerts in db.execute(
            f"SELECT (event_time - ?) / ?, count(*), sum(class_uid = ?) FROM normalized_events "
            f"{where} AND event_time BETWEEN ? AND ? GROUP BY 1",
            (first, width, ALERT_CLASS, *params, first, last),
        )
    }
    return [
        {
            "bucket_start_ms": first + bucket * width,
            "bucket_end_ms": min(first + (bucket + 1) * width, last + 1),
            "total_events": counts.get(bucket, (0, 0))[0],
            "security_alerts": counts.get(bucket, (0, 0))[1],
        }
        for bucket in range((last - first) // width + 1)
    ]


def _recent_alerts(db, where, params, sources):
    for event_id, time, source_id, payload in db.execute(
        f"SELECT event_id, event_time, source_id, payload_json FROM normalized_events {where} "
        "AND class_uid = ? ORDER BY event_time DESC NULLS LAST, event_id LIMIT 10",
        (*params, ALERT_CLASS),
    ):
        event = json.loads(payload)
        finding = event.get("finding_info") or {}
        evidence = next(iter(event.get("evidences") or []), {})
        yield {
            "event_id": event_id,
            "event_time": time,
            "signature": finding.get("title"),
            "severity": event.get("severity")
            if event.get("severity") is not None
            else event.get("severity_id"),
            "source": sources.get(source_id),
            "source_ip": (evidence.get("src_endpoint") or {}).get("ip"),
            "destination_ip": (evidence.get("dst_endpoint") or {}).get("ip"),
        }


def _graph(database, settings, db, where, params):
    env = params[0]
    with database.read_only() as state:
        candidates = state.execute(
            "SELECT DISTINCT target_id, database_id, database_name, policy_sha256 "
            "FROM graph_sync_jobs WHERE environment_id = ? AND initialization_pending = 0 LIMIT 2",
            (env,),
        ).fetchall()
    if not candidates:
        return None, None, "GRAPH_TARGET_UNCONFIGURED"
    if len(candidates) != 1:
        return None, None, "GRAPH_TARGET_AMBIGUOUS"
    target_id, database_id, name, policy = candidates[0]
    if not settings.neo4j_password.get_secret_value():
        return None, None, "GRAPH_UNAVAILABLE"
    with target_writer_lock(database_id):
        binding = GraphSyncRepository(database).binding(target_id, database_id)
        if binding is None or (
            binding.target_id,
            binding.database_id,
            binding.database_name,
            binding.owner_path_sha256,
        ) != (
            target_id,
            database_id,
            name,
            sqlite_owner_pin(database.path),
        ):
            raise TargetMismatch("Dashboard graph binding differs")
        with database.read_only() as state:
            pending = state.execute(
                "SELECT 1 FROM graph_sync_jobs j LEFT JOIN graph_sync_job_items i ON i.job_id=j.job_id "
                "WHERE j.target_id=? AND (j.initialization_pending=1 OR "
                "i.status IN ('PROJECTING','COMMIT_UNKNOWN','RETRY_WAIT')) LIMIT 1",
                (target_id,),
            ).fetchone()
        if pending:
            return None, None, "GRAPH_SYNC_PENDING"
        with open_driver(settings) as driver, driver.session(database=name) as session:
            target = RuntimeTarget(driver, name, database_id, policy)

            @unit_of_work(timeout=5)
            def read(tx):
                target.assert_in_transaction(tx, binding)
                query_params = {
                    "env": env,
                    "projection": VERSION,
                    "roles": sorted(RELATIONSHIP_TARGETS),
                }
                ids = tx.run(
                    "MATCH (e:Event {environment_id:$env, projection_version:$projection}) "
                    "RETURN e.record_id AS id",
                    **query_params,
                )
                event_count = matched = 0
                for batch in batched((record["id"] for record in ids), 500):
                    event_count += len(batch)
                    matched += db.execute(
                        f"SELECT count(*) FROM normalized_events {where} "
                        "AND event_id IN (SELECT value FROM json_each(?))",
                        (*params, json.dumps(batch)),
                    ).fetchone()[0]
                entity_count = tx.run(
                    "MATCH (n:Entity {environment_id:$env}) RETURN count(n) AS total",
                    **query_params,
                ).single(strict=True)["total"]
                relationship_count = tx.run(
                    "MATCH (:Event {environment_id:$env, projection_version:$projection})"
                    "-[r]->(:Entity {environment_id:$env}) "
                    "WHERE type(r) IN $roles RETURN count(r) AS total",
                    **query_params,
                ).single(strict=True)["total"]
                return (
                    matched,
                    {
                        "target_id": target_id,
                        "events": event_count,
                        "entities": entity_count,
                        "relationships": relationship_count,
                    },
                    None,
                )

            return session.execute_read(read)


@router.get("/summary")
def summary(
    request: Request,
    response: Response,
    database: Database,
    environment_id: UUID4,
    start_ms: Timestamp | None = None,
    end_ms: Timestamp | None = None,
):
    response.headers["Cache-Control"] = "no-store"
    if request.headers.get("sec-fetch-site") not in (None, "none", "same-origin") or (
        request.headers.get("origin")
        not in (None, f"{request.url.scheme}://{request.url.netloc}")
    ):
        raise HTTPException(403, "Dashboard requires same-origin local access")
    if start_ms is not None and end_ms is not None and start_ms > end_ms:
        raise HTTPException(422, "start_ms must be at or before end_ms")
    diagnostics = []
    where, params = "WHERE environment_id = ?", [str(environment_id)]
    if start_ms is not None:
        where += " AND event_time >= ?"
        params.append(start_ms)
    if end_ms is not None:
        where += " AND event_time <= ?"
        params.append(end_ms)
    try:
        with database.read_only() as db:
            repository = SourceRepository(db)
            if repository.get_environment(environment_id).status != "ACTIVE":
                raise HTTPException(403, "Environment is disabled")
            sources = {
                str(source.source_id): source.name
                for source in repository.list_sources(environment_id)
            }
            total, alerts, source_count, first, last, missing = db.execute(
                "SELECT count(*), count(*) FILTER (WHERE class_uid = ?), count(DISTINCT source_id), "
                f"min(event_time), max(event_time), count(*)-count(event_time) FROM normalized_events {where}",
                (ALERT_CLASS, *params),
            ).fetchone()
            types, producers = _distribution(db, where, params, diagnostics)
            timeline = _timeline(
                db,
                where,
                params,
                start_ms if start_ms is not None else first,
                end_ms if end_ms is not None else last,
            )
            recent = list(_recent_alerts(db, where, params, sources))
            try:
                settings = (
                    getattr(request.app.state, "dashboard_settings", None) or Settings()
                )
                graph_count, graph, graph_issue = _graph(
                    database, settings, db, where, params
                )
            except (
                DriverError,
                Neo4jError,
                SyncError,
                SchemaV21Error,
                sqlite3.Error,
                OSError,
            ):
                graph_count, graph, graph_issue = None, None, "GRAPH_UNAVAILABLE"
    except NotFound:
        raise HTTPException(404, "Environment not found") from None
    except (SourcePersistenceError, ValidationError, sqlite3.Error, OSError):
        raise HTTPException(503, "Dashboard storage unavailable") from None
    if graph_issue:
        diagnostics.append(graph_issue)
    return {
        "environment_id": environment_id,
        "generated_at": datetime.now(UTC),
        "time_range": {
            "start_ms": start_ms if start_ms is not None else first,
            "end_ms": end_ms if end_ms is not None else last,
            "missing_event_time": missing,
        },
        "summary": {
            "normalized_events": total,
            "security_alerts": alerts,
            "graph_events": graph_count,
            "data_sources": source_count,
        },
        "event_timeline": timeline,
        "event_types": types,
        "producer_distribution": producers,
        "recent_alerts": recent,
        "graph_overview": graph,
        "diagnostics": diagnostics,
    }
