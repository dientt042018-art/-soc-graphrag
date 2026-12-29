"""Serve the local Graph Explorer for an explicitly approved runtime target."""

from argparse import ArgumentParser
from pathlib import Path
from uuid import UUID

import uvicorn
from neo4j.exceptions import DriverError, Neo4jError
from soc_graphrag.api.graph_explorer import create_app
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.modules.investigation_graph.repository import Repository
from soc_graphrag.modules.investigation_graph.service import InvestigationService
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.graphrag.graph_retrieval.graph import GraphQueryService
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.projection import ProjectionStorageError
from soc_graphrag.modules.knowledge_graph.runtime_sync_v21 import RuntimeSyncService
from soc_graphrag.modules.knowledge_graph.synchronization.models import SyncError
from soc_graphrag.modules.source_registry.scope import load_scope_plan


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--expect-database", required=True, type=Path)
    parser.add_argument("--database-id", required=True)
    parser.add_argument("--target-id", required=True, type=UUID)
    parser.add_argument("--policy-sha256", required=True)
    parser.add_argument("--replay-plan", required=True, type=Path)
    parser.add_argument("--replay-dataset", required=True, type=Path)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535 or args.target_id.version != 4:
        parser.error("Invalid loopback port or target ID")
    settings = Settings()
    if not settings.sqlite_database.is_file() or settings.sqlite_database != args.expect_database.resolve():
        parser.error("Configured SQLite must point to the expected existing archive")
    if not (PROJECT_ROOT / "frontend/graph-explorer/vendor/cytoscape-3.33.1.min.js").is_file():
        parser.error("Missing local Cytoscape.js 3.33.1 asset")
    try:
        plan = load_scope_plan(args.replay_plan)
        engine = GraphMappingEngine(PROJECT_ROOT / "resources/graph_mappings",
                                    PROJECT_ROOT / "resources/ocsf/ocsf-1.7.0.compiled.json")
        database = SQLiteDatabase(settings.sqlite_database)
        with database.connect(immediate=True) as connection:
            apply_migrations(connection)
        with open_driver(settings) as driver:
            runtime = RuntimeSyncService(database, driver, "neo4j",
                                         args.database_id, engine, replay_plan=plan,
                                         replay_dataset=args.replay_dataset)
            if runtime.artifacts.reference.sha256 != args.policy_sha256:
                parser.error("Runtime policy differs from the approved pin")

            def make_reader() -> GraphQueryService:
                return GraphQueryService(runtime, args.target_id, plan.environment_id)

            repository = Repository(database, args.target_id, plan.environment_id)
            investigations = InvestigationService(repository, make_reader)
            uvicorn.run(create_app(make_reader, port=args.port, investigations=investigations, settings=settings), host="127.0.0.1",
                        port=args.port, proxy_headers=False, access_log=False)
    except (ValueError, OSError, DriverError, Neo4jError, SyncError, ProjectionStorageError) as exc:
        parser.exit(1, f"Graph Explorer startup failed ({type(exc).__name__}). Verify server pins and database access.\n")


if __name__ == "__main__":
    main()
