from dataclasses import dataclass
from uuid import UUID

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.knowledge_graph.schema_v21 import REPLAY_FIELDS
from soc_graphrag.modules.query_understanding.models import TrustedContext
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.scope import (
    SCOPE_KEY,
    ScopePlan,
    scope_metadata,
)

from .models import GraphRAGRequest


class ContextError(ValueError):
    pass


@dataclass(frozen=True)
class SourceChoice:
    id: UUID
    name: str
    alias: str | None = None
    scopes: tuple[str, ...] = ()


@dataclass(frozen=True)
class EnvironmentChoice:
    id: UUID
    name: str
    sources: tuple[SourceChoice, ...]
    has_inactive_sources: bool = False


def _select(value, choices, code, aliases):
    matches = [
        choice
        for choice in choices
        if value is None
        or value.casefold()
        in {str(name).casefold() for name in aliases(choice) if name is not None}
    ]
    if len(matches) != 1:
        raise ContextError(code)
    return matches[0]


@dataclass(frozen=True)
class ContextCatalog:
    target_id: UUID
    target_name: str
    environments: tuple[EnvironmentChoice, ...]

    def resolve(self, request: GraphRAGRequest) -> TrustedContext:
        if request.target and request.target.casefold() not in (
            str(self.target_id),
            self.target_name.casefold(),
        ):
            raise ContextError("GRAPH_TARGET_NOT_AVAILABLE")
        env = _select(
            request.environment,
            self.environments,
            "SELECT_ENVIRONMENT",
            lambda e: (e.id, e.name),
        )
        if request.budget.max_tool_calls > 100:
            raise ContextError("RETRIEVAL_BUDGET_EXCEEDS_MAXIMUM")
        if request.allow_all_sources and (
            request.allowed_sources or env.has_inactive_sources
        ):
            raise ContextError("ALL_SOURCES_NOT_AVAILABLE")
        if not request.allow_all_sources and not request.allowed_sources:
            raise ContextError("AUTHORIZE_SOURCES")

        def aliases(s):
            return (s.id, s.name, s.alias)

        sources = (
            env.sources
            if request.allow_all_sources
            else tuple(
                dict.fromkeys(
                    _select(value, env.sources, "SOURCE_NOT_AVAILABLE", aliases)
                    for value in request.allowed_sources
                )
            )
        )
        if not sources:
            raise ContextError("SOURCE_NOT_AVAILABLE")
        selected = (
            _select(request.source, sources, "SOURCE_OUTSIDE_AUTHORITY", aliases)
            if request.source is not None
            else sources[0]
            if not request.allow_all_sources and len(sources) == 1
            else None
        )
        scope_sources = (selected,) if selected is not None else sources
        tokens = tuple(
            sorted({scope for source in scope_sources for scope in source.scopes})
        )

        def scope_aliases(token):
            return (token, ":".join(token.split(":")[-2:]))

        if tokens and not request.allowed_scopes:
            raise ContextError("AUTHORIZE_SCOPES")
        scopes = tuple(
            dict.fromkeys(
                _select(s, tokens, "SCOPE_NOT_AVAILABLE", scope_aliases)
                for s in request.allowed_scopes
            )
        )
        selected_scope = (
            _select(request.scope, scopes, "SCOPE_OUTSIDE_AUTHORITY", scope_aliases)
            if request.scope is not None
            else scopes[0]
            if len(scopes) == 1
            else None
        )
        return TrustedContext(
            mode=request.mode,
            environment_id=env.id,
            graph_target_id=self.target_id,
            allow_all_sources=request.allow_all_sources,
            allowed_source_ids=()
            if request.allow_all_sources
            else tuple(s.id for s in sources),
            selected_source_id=selected.id if selected else None,
            allowed_scopes=scopes,
            selected_scope=selected_scope,
            capabilities=request.capabilities,
        )


def load_catalog(
    database: SQLiteDatabase,
    *,
    target_id: UUID,
    target_name: str,
    plan: ScopePlan | None,
) -> ContextCatalog:
    with database.read_only() as connection:
        ids = {
            UUID(row[0])
            for row in connection.execute(
                "SELECT DISTINCT environment_id FROM graph_sync_jobs WHERE target_id=?",
                (str(target_id),),
            )
        }
        repo = SourceRepository(connection)
        environments = []
        for env in repo.list_environments():
            if env.environment_id not in ids or env.status != "ACTIVE":
                continue
            entries = repo.list_sources(env.environment_id)
            assignments = (
                {a.source_id: a for a in plan.assignments}
                if plan and plan.environment_id == env.environment_id
                else {}
            )
            choices = []
            for source in entries:
                if source.status != "ACTIVE":
                    continue
                assignment = assignments.get(source.source_id)
                scope = (
                    scope_metadata(plan, assignment) if assignment is not None else {}
                )
                if scope and source.source_config.get(SCOPE_KEY) != scope:
                    raise ContextError("SCOPE_REGISTRY_MISMATCH")
                choices.append(
                    SourceChoice(
                        source.source_id,
                        source.name,
                        assignment.external_source_id if assignment else None,
                        tuple(scope[k] for k in REPLAY_FIELDS if k in scope),
                    )
                )
            environments.append(
                EnvironmentChoice(
                    env.environment_id,
                    env.name,
                    tuple(choices),
                    any(s.status != "ACTIVE" for s in entries),
                )
            )
    return ContextCatalog(target_id, target_name, tuple(environments))
