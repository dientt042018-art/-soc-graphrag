import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from neo4j.exceptions import DriverError, Neo4jError

from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import GeminiClient
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.evidence_access.graph import GraphQueryService
from soc_graphrag.modules.evidence_access.retrieval import EvidenceRetrievalService
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.runtime_sync_v21 import RuntimeSyncService
from soc_graphrag.modules.knowledge_graph.synchronization.models import SyncError
from soc_graphrag.modules.knowledge_graph.synchronization.target import Neo4jSyncTarget
from soc_graphrag.modules.source_registry.errors import StorageError
from soc_graphrag.modules.source_registry.scope import load_scope_plan

from .context import ContextCatalog, ContextError, load_catalog
from .service import GraphRAGService


@dataclass(frozen=True)
class GraphRAGRuntime:
    sync: RuntimeSyncService
    catalog: ContextCatalog

    def evidence(self, context):
        graph = GraphQueryService(
            self.sync, context.graph_target_id, context.environment_id
        )
        try:
            # Run the existing read guard before either provider stage.
            graph._read(lambda tx: None)
        except (SyncError, DriverError, Neo4jError, OSError):
            raise ContextError("TARGET_READ_NOT_AUTHORIZED") from None
        return EvidenceRetrievalService(graph)

    def live_service(self, *, cloud_approved: bool) -> GraphRAGService:
        if not cloud_approved:
            raise ContextError("CLOUD_APPROVAL_REQUIRED")
        config = LLMSettings()
        if not config.gemini_api_key.get_secret_value().strip():
            raise ContextError("GEMINI_NOT_CONFIGURED")
        return GraphRAGService(
            self.catalog,
            self.evidence,
            GeminiClient(config),
            provider=config.llm_provider,
            model=config.llm_model,
            cloud_approved=True,
            max_input_bytes=config.llm_input_bytes,
            max_output_bytes=config.llm_output_bytes,
        )


@contextmanager
def open_runtime(
    *,
    replay_plan: Path | None = None,
    replay_dataset: Path | None = None,
    settings: Settings | None = None,
):
    if (replay_plan is None) != (replay_dataset is None):
        raise ContextError("REPLAY_PLAN_AND_DATASET_REQUIRED_TOGETHER")
    settings = settings if settings is not None else Settings()
    database = SQLiteDatabase(settings.sqlite_database)
    if not database.path.is_file():
        raise ContextError("EXISTING_SQLITE_REQUIRED")
    try:
        plan = load_scope_plan(replay_plan) if replay_plan is not None else None
        with open_driver(settings) as driver:
            # Discover the real database ID from the configured endpoint.
            identity = Neo4jSyncTarget(driver, "neo4j").identity()
            engine = GraphMappingEngine(
                PROJECT_ROOT / "resources/graph_mappings",
                PROJECT_ROOT / "resources/ocsf/ocsf-1.7.0.compiled.json",
            )
            runtime = RuntimeSyncService(
                database,
                driver,
                identity.name,
                identity.id,
                engine,
                replay_plan=plan,
                replay_dataset=replay_dataset,
            )
            _, marker, _ = runtime.target.inspect()
            if (
                marker is None
                or runtime.state.binding(marker.target_id, identity.id) != marker
            ):
                raise ContextError("GRAPH_BINDING_NOT_VERIFIED")
            catalog = load_catalog(
                database,
                target_id=UUID(marker.target_id),
                target_name=identity.name,
                plan=plan,
            )
            yield GraphRAGRuntime(runtime, catalog)
    except ContextError:
        raise
    except (
        DriverError,
        Neo4jError,
        OSError,
        sqlite3.Error,
        StorageError,
        SyncError,
        ValueError,
    ):
        raise ContextError("RUNTIME_UNAVAILABLE_OR_INCOMPATIBLE") from None
