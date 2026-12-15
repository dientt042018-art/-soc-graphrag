"""Create, execute, recover and verify explicit Knowledge Graph jobs."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

from neo4j.exceptions import DriverError, Neo4jError
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.knowledge_graph.projection import (
    GraphProjectionRepository,
    GraphProjectionService,
    ProjectionArtifacts,
)
from soc_graphrag.modules.knowledge_graph.synchronization import (
    GraphSyncRepository,
    GraphSyncService,
    JobStatus,
    Neo4jSyncTarget,
    SyncError,
)
from soc_graphrag.modules.knowledge_graph.synchronization.models import JobType
from soc_graphrag.worker.graph_sync_worker import run_graph_sync_worker


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sqlite", type=Path, required=True, help="Existing migrated SQLite database"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser(
        "create", help="Retain the policy and capture fixed job membership"
    )
    run = commands.add_parser("run", help="Process the fixed membership of one job")
    resume = commands.add_parser(
        "resume", help="Reconcile unfinished intent and process due retries"
    )
    retry = commands.add_parser(
        "retry", help="Explicitly retry failed items in this same job"
    )
    reproject = commands.add_parser(
        "reproject", help="Create a scoped compare-and-set re-projection job"
    )
    verify = commands.add_parser(
        "verify-target",
        help="Read-only audit of target ownership, state and graph shape",
    )
    status = commands.add_parser(
        "status", help="Read SQLite job state without connecting to Neo4j"
    )
    for command in (create, run, resume, retry, reproject, verify):
        command.add_argument("--database", required=True, help="Neo4j database name")
        command.add_argument(
            "--artifacts",
            type=Path,
            required=True,
            help="Retained content-addressed policy directory",
        )
    for command in (create, reproject):
        command.add_argument("--target-id", type=UUID, required=True)
        command.add_argument("--environment-id", type=UUID, required=True)
        command.add_argument("--source-id", type=UUID)
        command.add_argument(
            "--approved-sha256",
            required=True,
            help="Manifest digest supplied by the approving operator",
        )
        command.add_argument(
            "--approved-artifacts",
            type=Path,
            help="Import an approved content-addressed policy bundle",
        )
    reproject.add_argument(
        "--event-id",
        type=UUID,
        action="append",
        help="Limit membership to these already projected event IDs",
    )
    verify.add_argument("--target-id", type=UUID, required=True)
    create.add_argument(
        "--initialize-target",
        action="store_true",
        help="Bind an empty Neo4j database on its first job",
    )
    for command in (run, resume, retry, status):
        command.add_argument("--job-id", type=UUID, required=True)
    status.add_argument(
        "--items",
        action="store_true",
        help="Include item statuses and durable fingerprints",
    )
    args = parser.parse_args()

    state = GraphSyncRepository(SQLiteDatabase(args.sqlite.resolve()))
    try:
        if args.command == "status":
            document = asdict(state.summary(args.job_id))
            if args.items:
                document["items"] = [asdict(item) for item in state.items(args.job_id)]
            print(json.dumps(document, default=str, indent=2))
            return 0

        with open_driver(Settings()) as driver:
            artifacts = ProjectionArtifacts(args.artifacts.resolve())
            target = Neo4jSyncTarget(driver, args.database)
            projection = GraphProjectionService(
                GraphProjectionRepository(driver, artifacts, database=args.database)
            )
            service = GraphSyncService(state, projection, target)
            if args.command == "verify-target":
                verification = service.verify_target(args.target_id)
                print(json.dumps(asdict(verification), indent=2))
                return int(bool(verification.findings))
            if args.command in ("create", "reproject"):
                summary = service.create_job(
                    args.target_id,
                    args.environment_id,
                    source_id=args.source_id,
                    approved_sha256=args.approved_sha256,
                    initialize_target=getattr(args, "initialize_target", False),
                    job_type=JobType.REPROJECT
                    if args.command == "reproject"
                    else JobType.INCREMENTAL,
                    event_ids=tuple(args.event_id)
                    if getattr(args, "event_id", None)
                    else None,
                    approved_artifacts=ProjectionArtifacts(
                        args.approved_artifacts.resolve()
                    )
                    if args.approved_artifacts
                    else None,
                )
            else:
                summary = run_graph_sync_worker(
                    service,
                    args.job_id,
                    resume=args.command != "run",
                    retry_failed=args.command == "retry",
                )
        print(json.dumps(asdict(summary), default=str, indent=2))
        if summary.job.status is JobStatus.INTERRUPTED:
            return 130
        return int(
            summary.job.status in (JobStatus.BLOCKED, JobStatus.COMPLETED_WITH_ERRORS)
        )
    except SyncError as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
    except (DriverError, Neo4jError, OSError, ValueError):
        print("Unable to open the configured synchronization target", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
