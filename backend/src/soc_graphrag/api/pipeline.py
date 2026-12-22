"""Local, read-only monitoring over the existing pipeline stores."""

import asyncio
import sqlite3
from datetime import UTC, datetime
from typing import Literal, TypedDict

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from neo4j import READ_ACCESS
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import UUID4, BaseModel, ValidationError

from soc_graphrag.api.source_registry import Database
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.modules.knowledge_graph.runtime_sync_v21 import VERSION, RuntimeTarget
from soc_graphrag.modules.knowledge_graph.schema_v21 import SchemaV21Error
from soc_graphrag.modules.knowledge_graph.synchronization.models import (
    SyncError,
    TargetMismatch,
)
from soc_graphrag.modules.knowledge_graph.synchronization.repository import (
    GraphSyncRepository,
)
from soc_graphrag.modules.knowledge_graph.synchronization.target import sqlite_owner_pin
from soc_graphrag.modules.source_registry.errors import NotFound, SourcePersistenceError
from soc_graphrag.modules.source_registry.repository import SourceRepository

router = APIRouter(prefix="/api/v1/pipeline", tags=["Data Pipeline"])
Health = Literal["HEALTHY", "DEGRADED", "UNAVAILABLE", "UNKNOWN"]
_STORE_ERRORS = (sqlite3.Error, OSError)
_ERROR_LIMIT = 20


class Counts(TypedDict):
    raw_records: int | None
    normalized_events: int | None
    graph_events: int | None
    quarantined_records: int | None


class SourceStatistics(BaseModel):
    source_id: UUID4
    name: str
    counts: Counts


class Status(BaseModel):
    id: str
    status: Health
    count: int | None = None
    diagnostic: str | None = None


class ProcessingError(BaseModel):
    recorded_at: datetime
    source_id: UUID4
    stage: Literal["QUARANTINE", "NORMALIZATION", "GRAPH_SYNC"]
    code: str
    record_reference: str


class PipelineSummary(BaseModel):
    environment_id: UUID4
    generated_at: datetime
    summary: Counts
    stages: list[Status]
    services: list[Status]
    source_statistics: list[SourceStatistics]
    recent_errors: list[ProcessingError]
    diagnostics: list[str]


# Start from the environment's clients and seek the (client_id, message_id)
# index on the archive. The archive has no separate environment/source index.
_RAW_SCOPE = """
    FROM ingestion_clients c CROSS JOIN raw_records r ON r.client_id = c.client_id
    WHERE c.environment_id = ? AND r.environment_id = c.environment_id
"""
_COUNTS = {
    "raw_records": "SELECT r.source_id, count(*) "
    + _RAW_SCOPE
    + " GROUP BY r.source_id",
    "normalized_events": """
        SELECT source_id, count(*) FROM normalized_events WHERE environment_id = ? GROUP BY source_id
    """,
    "quarantined_records": """
        SELECT r.source_id, count(*) FROM raw_quarantine q
        JOIN raw_records r ON r.raw_record_id = q.existing_raw_record_id
        WHERE r.environment_id = ? GROUP BY r.source_id
    """,
}
_NORMALIZATION_COUNT = """
    SELECT count(*) FROM ingestion_clients c
    CROSS JOIN raw_records r ON r.client_id = c.client_id
    JOIN raw_processing_state p ON p.raw_record_id = r.raw_record_id
    WHERE c.environment_id = ? AND r.environment_id = c.environment_id
        AND p.status = 'COMPLETED'
"""
_ERROR_QUERIES = {
    "QUARANTINE": """
        SELECT q.quarantined_at, r.source_id, q.reason_code, q.quarantine_id
        FROM raw_quarantine q JOIN raw_records r ON r.raw_record_id = q.existing_raw_record_id
        WHERE r.environment_id = ?
        ORDER BY q.quarantined_at DESC, q.quarantine_id DESC LIMIT ?
    """,
    "NORMALIZATION": """
        SELECT p.updated_at, r.source_id,
            CASE WHEN p.status = 'FAILED' THEN 'NORMALIZATION_FAILED'
                 WHEN p.status = 'RETRY_WAIT' THEN 'NORMALIZATION_RETRY_WAIT'
                 ELSE 'NORMALIZATION_HOLD' END,
            p.raw_record_id
        FROM raw_processing_state p JOIN raw_records r USING (raw_record_id)
        WHERE r.environment_id = ? AND
            (p.status IN ('FAILED', 'RETRY_WAIT') OR p.quality_decision = 'HOLD')
        ORDER BY p.updated_at DESC, p.raw_record_id DESC LIMIT ?
    """,
    "GRAPH_SYNC": """
        SELECT i.updated_at, n.source_id,
            CASE i.status WHEN 'FAILED' THEN 'GRAPH_SYNC_FAILED'
                          WHEN 'RETRY_WAIT' THEN 'GRAPH_SYNC_RETRY_WAIT'
                          ELSE 'GRAPH_SYNC_COMMIT_UNKNOWN' END,
            i.event_id
        FROM graph_sync_jobs j JOIN graph_sync_job_items i USING (job_id)
        JOIN normalized_events n ON n.event_id = i.event_id
        WHERE j.environment_id = ? AND n.environment_id = j.environment_id
            AND i.status IN ('FAILED', 'RETRY_WAIT', 'COMMIT_UNKNOWN')
        ORDER BY i.updated_at DESC, i.event_id DESC, i.job_id DESC LIMIT ?
    """,
}


def _archive(database, env):
    issues = []
    try:
        with database.read_only() as db:
            repository = SourceRepository(db)
            if repository.get_environment(env).status != "ACTIVE":
                raise HTTPException(403, "Environment is disabled")
            sources = repository.list_sources(env)
            counts = {}
            for name, query in _COUNTS.items():
                try:
                    counts[name] = dict(db.execute(query, (str(env),)))
                except _STORE_ERRORS:
                    counts[name] = None
                    issues.append(f"{name.upper()}_UNAVAILABLE")
            try:
                completed = db.execute(_NORMALIZATION_COUNT, (str(env),)).fetchone()[0]
            except _STORE_ERRORS:
                completed = None
                issues.append("NORMALIZATION_COUNT_UNAVAILABLE")

            errors = []
            for stage, query in _ERROR_QUERIES.items():
                try:
                    errors.extend(
                        ProcessingError(
                            recorded_at=timestamp,
                            source_id=source_id,
                            stage=stage,
                            code=code,
                            record_reference=reference,
                        )
                        for timestamp, source_id, code, reference in db.execute(
                            query, (str(env), _ERROR_LIMIT)
                        )
                    )
                except (*_STORE_ERRORS, ValidationError):
                    issues.append(f"{stage}_HISTORY_UNAVAILABLE")

            try:
                targets = db.execute(
                    "SELECT DISTINCT target_id, database_id, database_name, policy_sha256 "
                    "FROM graph_sync_jobs WHERE environment_id = ? "
                    "AND initialization_pending = 0 LIMIT 2",
                    (str(env),),
                ).fetchall()
            except _STORE_ERRORS:
                targets = None
    except NotFound:
        raise HTTPException(404, "Environment not found") from None
    except (*_STORE_ERRORS, SourcePersistenceError, ValidationError):
        raise HTTPException(503, "Environment registry unavailable") from None

    return (
        sources,
        counts,
        sorted(
            errors,
            key=lambda error: (error.recorded_at, error.stage, error.record_reference),
            reverse=True,
        )[:_ERROR_LIMIT],
        targets,
        issues,
        completed,
    )


def _graph_counts(database, settings, targets, env):
    if targets is None:
        return None, "GRAPH_TARGET_UNAVAILABLE"
    if len(targets) != 1:
        return (
            None,
            "GRAPH_TARGET_AMBIGUOUS" if targets else "GRAPH_TARGET_UNCONFIGURED",
        )
    target_id, database_id, name, policy = targets[0]
    try:
        binding = GraphSyncRepository(database).binding(target_id, database_id)
        if binding is None or (
            binding.target_id,
            binding.database_id,
            binding.database_name,
            binding.owner_path_sha256,
        ) != (target_id, database_id, name, sqlite_owner_pin(database.path)):
            raise TargetMismatch("Pipeline graph binding differs")

        with (
            open_driver(settings) as driver,
            driver.session(database=name, default_access_mode=READ_ACCESS) as session,
            session.begin_transaction(timeout=4) as tx,
        ):
            target = RuntimeTarget(driver, name, database_id, policy)
            target.assert_in_transaction(tx, binding)
            return {
                row["source_id"]: row["total"]
                for row in tx.run(
                    "MATCH (e:Event {environment_id:$environment, projection_version:$version}) "
                    "RETURN e.source_id AS source_id, count(e) AS total",
                    environment=str(env),
                    version=VERSION,
                )
            }, None
    except (DriverError, Neo4jError, SyncError, SchemaV21Error, *_STORE_ERRORS):
        return None, "GRAPH_TARGET_UNAVAILABLE"


def _status(id, available, diagnostic, *, degraded=False):
    status = (
        "UNKNOWN" if available is None else "HEALTHY" if available else "UNAVAILABLE"
    )
    if available and degraded:
        status = "DEGRADED"
    return Status(
        id=id, status=status, diagnostic=diagnostic if status != "HEALTHY" else None
    )


@router.get("/summary")
async def summary(
    request: Request,
    response: Response,
    database: Database,
    environment_id: UUID4,
) -> PipelineSummary:
    response.headers["Cache-Control"] = "no-store"
    if request.headers.get("sec-fetch-site") not in (None, "none", "same-origin") or (
        request.headers.get("origin")
        not in (None, f"{request.url.scheme}://{request.url.netloc}")
    ):
        raise HTTPException(
            403, "Pipeline monitoring requires same-origin local access"
        )

    sources, counts, errors, targets, diagnostics, completed = await run_in_threadpool(
        _archive,
        database,
        environment_id,
    )
    state = request.app.state
    acquisition = getattr(state, "acquisition", None)
    neo4j_probe = run_in_threadpool(state.infrastructure.neo4j.is_available)
    if acquisition is None:
        kafka_available, neo4j_available = None, await neo4j_probe
        gateway_available = None
    else:
        kafka_available, neo4j_available = await asyncio.gather(
            acquisition.is_topic_available(),
            neo4j_probe,
        )
        gateway_available = acquisition.is_accepting()

    if neo4j_available:
        counts["graph_events"], graph_issue = await run_in_threadpool(
            _graph_counts,
            database,
            state.dashboard_settings,
            targets,
            environment_id,
        )
        if counts["graph_events"] is not None and (
            counts["graph_events"].keys()
            - {str(source.source_id) for source in sources}
        ):
            counts["graph_events"], graph_issue = None, "GRAPH_SOURCE_MISMATCH"
    else:
        counts["graph_events"], graph_issue = None, "NEO4J_UNAVAILABLE"
    if graph_issue:
        diagnostics.append(graph_issue)

    totals = {
        name: sum(rows.values()) if rows is not None else None
        for name, rows in counts.items()
    }
    services = [
        _status(
            "gateway",
            gateway_available,
            "GATEWAY_UNVERIFIED"
            if gateway_available is None
            else "KAFKA_TOPIC_UNAVAILABLE"
            if gateway_available
            else "GATEWAY_NOT_ACCEPTING",
            degraded=kafka_available is False,
        ),
        _status(
            "kafka",
            kafka_available,
            "KAFKA_TOPIC_UNVERIFIED"
            if kafka_available is None
            else "KAFKA_TOPIC_UNAVAILABLE",
        ),
        _status("worker", None, "WORKER_HEARTBEAT_UNAVAILABLE"),
        _status(
            "sqlite",
            True,
            "SQLITE_TELEMETRY_PARTIAL",
            degraded=any(counts[name] is None for name in _COUNTS)
            or completed is None
            or any(issue.endswith("_HISTORY_UNAVAILABLE") for issue in diagnostics),
        ),
        _status("neo4j", neo4j_available, "NEO4J_UNAVAILABLE"),
    ]
    stages = [
        Status(id="sources", status="UNKNOWN", count=len(sources)),
        *services[:2],
        services[3].model_copy(update={"id": "raw", "count": totals["raw_records"]}),
        services[2].model_copy(update={"id": "normalization", "count": completed}),
        services[3].model_copy(
            update={"id": "normalized", "count": totals["normalized_events"]}
        ),
        _status(
            "graph", neo4j_available, graph_issue, degraded=graph_issue is not None
        ).model_copy(update={"count": totals["graph_events"]}),
    ]
    return PipelineSummary(
        environment_id=environment_id,
        generated_at=datetime.now(UTC),
        summary=totals,
        stages=stages,
        services=services,
        source_statistics=[
            SourceStatistics(
                source_id=source.source_id,
                name=source.name,
                counts={
                    name: rows.get(str(source.source_id), 0)
                    if rows is not None
                    else None
                    for name, rows in counts.items()
                },
            )
            for source in sources
        ],
        recent_errors=errors,
        diagnostics=diagnostics,
    )
