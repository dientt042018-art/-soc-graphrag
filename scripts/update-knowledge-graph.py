"""Create, execute, recover and audit explicit v2.1 jobs on project storage."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

from neo4j.exceptions import DriverError, Neo4jError
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.projection import ProjectionStorageError
from soc_graphrag.modules.knowledge_graph.runtime_sync_v21 import RuntimeSyncService
from soc_graphrag.modules.knowledge_graph.synchronization import (
    GraphSyncRepository,
    JobStatus,
    SyncError,
)
from soc_graphrag.modules.source_registry.scope import load_scope_plan
from soc_graphrag.worker.graph_sync_worker import run_graph_sync_worker


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite", type=Path, help="Existing migrated SQLite (default: Settings)")
    parser.add_argument("--schema-version", choices=("2.1",), default="2.1",
                        help="Only v2.1 is active; legacy jobs cannot run via this CLI")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="Capture fixed membership of new eligible events")
    run = commands.add_parser("run", help="Process one job")
    resume = commands.add_parser("resume", help="Reconcile pending intent and process due retries")
    retry = commands.add_parser("retry", help="Explicitly retry failed items in the same job")
    verify = commands.add_parser("verify-target", help="Read-only audit of target, graph and SQLite ACKs")
    status = commands.add_parser("status", help="Read one SQLite job without connecting to Neo4j")
    for command in (create, run, resume, retry, verify):
        command.add_argument("--database", default="neo4j", choices=("neo4j",))
        command.add_argument("--expected-database-id", required=True, help="Exact db.info ID")
        command.add_argument("--replay-plan", type=Path)
        command.add_argument("--replay-dataset", type=Path)
    create.add_argument("--target-id", type=UUID, required=True)
    create.add_argument("--environment-id", type=UUID, required=True)
    create.add_argument("--source-id", type=UUID)
    create.add_argument("--initialize-target", action="store_true", help="Explicit first binding of empty v2.1 database")
    verify.add_argument("--target-id", type=UUID, required=True)
    for command in (run, resume, retry, status):
        command.add_argument("--job-id", type=UUID, required=True)
    status.add_argument("--items", action="store_true")
    args = parser.parse_args()
    if args.command != "status" and bool(args.replay_plan) != bool(args.replay_dataset):
        parser.error("Supply --replay-plan and --replay-dataset together")
    try:
        settings = Settings()
        sqlite = (args.sqlite or settings.sqlite_database).resolve()
        state = GraphSyncRepository(SQLiteDatabase(sqlite))
        if args.command == "status":
            document = asdict(state.summary(args.job_id))
            if args.items:
                document["items"] = [asdict(item) for item in state.items(args.job_id)]
            print(json.dumps(document, default=str, indent=2))
            return 0
        with open_driver(settings) as driver:
            engine = GraphMappingEngine(PROJECT_ROOT / "resources/graph_mappings",
                                        PROJECT_ROOT / "resources/ocsf/ocsf-1.7.0.compiled.json")
            service = RuntimeSyncService(
                state.database, driver, args.database, args.expected_database_id, engine,
                replay_plan=load_scope_plan(args.replay_plan) if args.replay_plan else None,
                replay_dataset=args.replay_dataset,
            )
            if args.command == "verify-target":
                verification = service.verify_target(args.target_id)
                print(json.dumps(asdict(verification), indent=2))
                return int(bool(verification.findings or verification.pending))
            if args.command == "create":
                summary = service.create_job(args.target_id, args.environment_id,
                                             source_id=args.source_id, initialize_target=args.initialize_target)
            else:
                summary = run_graph_sync_worker(service, args.job_id, resume=args.command != "run",
                                                retry_failed=args.command == "retry")
        print(json.dumps(asdict(summary), default=str, indent=2))
        if summary.job.status is JobStatus.INTERRUPTED:
            return 130
        return int(summary.job.status in (JobStatus.BLOCKED, JobStatus.COMPLETED_WITH_ERRORS))
    except (SyncError, ProjectionStorageError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
    except (DriverError, Neo4jError, OSError, ValueError):
        print("Unable to open or verify the configured synchronization target", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
