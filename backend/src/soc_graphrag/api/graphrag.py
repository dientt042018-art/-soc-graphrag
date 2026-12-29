"""Local HTTP boundary for the existing INT.10F runtime."""

from asyncio import CancelledError
from contextlib import contextmanager
from ipaddress import ip_address
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import UUID4, BaseModel, ConfigDict, Field, StringConstraints

from soc_graphrag.api.source_registry import Database
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.modules.graphrag.context import ContextError
from soc_graphrag.modules.graphrag.models import (
    GraphRAGRequest,
    Mode,
    SelectedObject,
    TimeWindow,
)
from soc_graphrag.modules.graphrag.runtime import open_runtime

router = APIRouter(prefix="/api/v1/graphrag", tags=["GraphRAG"])
class WorkspaceQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    mode: Mode
    expected_target_id: UUID4 | None = None
    environment_id: UUID4 | None = None
    source_ids: list[UUID4] = Field(default_factory=list, max_length=128)
    scope: Annotated[str, StringConstraints(min_length=1, max_length=512)] | None = None
    time: TimeWindow | None = None
    selected_objects: list[SelectedObject] = Field(default_factory=list, max_length=8)
    cloud_approved: bool = Field(default=False, strict=True)
    experimental: Literal["initial", "supplementary"] | None = None


def workspace_settings(request: Request, _database: Database) -> Settings:
    hostname = request.url.hostname
    try:
        local_host = hostname == "localhost" or ip_address(hostname or "").is_loopback
    except ValueError:
        local_host = False
    if (
        not local_host
        or request.headers.getlist("origin")
        not in ([], [f"{request.url.scheme}://{request.url.netloc}"])
        or request.headers.getlist("sec-fetch-site")
        not in ([], ["same-origin"], ["none"])
    ):
        raise HTTPException(403, "GRAPHRAG_LOCAL_ORIGIN_REQUIRED")
    if (
        request.method == "POST"
        and request.headers.get("content-type", "").split(";")[0].strip()
        != "application/json"
    ):
        raise HTTPException(415, "JSON_REQUIRED")
    return request.app.state.graphrag_settings or Settings()


def runtime_factory():
    return open_runtime


def service_factory():
    def service(runtime):
        return runtime.live_service(cloud_approved=True)

    return service


@contextmanager
def workspace_runtime(settings, factory):
    try:
        with factory(
            settings=settings,
            replay_plan=(PROJECT_ROOT / settings.graphrag_replay_plan).resolve()
            if settings.graphrag_replay_plan
            else None,
            replay_dataset=(PROJECT_ROOT / settings.graphrag_replay_dataset).resolve()
            if settings.graphrag_replay_dataset
            else None,
        ) as runtime:
            yield runtime
    except ContextError as exc:
        code = str(exc)
        if code not in {
            "REPLAY_PLAN_AND_DATASET_REQUIRED_TOGETHER",
            "EXISTING_SQLITE_REQUIRED",
            "GRAPH_BINDING_NOT_VERIFIED",
            "SCOPE_REGISTRY_MISMATCH",
            "DEEPSEEK_NOT_CONFIGURED",
        }:
            code = "RUNTIME_UNAVAILABLE_OR_INCOMPATIBLE"
        raise HTTPException(503, code) from None


@router.get("/context")
def context(
    response: Response,
    settings: Annotated[Settings, Depends(workspace_settings)],
    factory=Depends(runtime_factory),
):
    response.headers["Cache-Control"] = "no-store"
    provider = LLMSettings()
    with workspace_runtime(settings, factory) as runtime:
        catalog = runtime.catalog
        return {
            "target_id": catalog.target_id,
            "target_name": catalog.target_name,
            "environments": [
                {
                    "id": env.id,
                    "name": env.name,
                    "sources": [
                        {"id": source.id, "name": source.name, "scopes": source.scopes}
                        for source in env.sources
                    ],
                }
                for env in catalog.environments
            ],
            "provider": {
                "name": provider.llm_provider,
                "model": provider.llm_model,
                "configured": bool(provider.deepseek_api_key.get_secret_value().strip()),
                "cloud_allowed": settings.graphrag_allow_cloud,
            },
            "modes": list(Mode),
        }


def build_request(body, catalog):
    if body.expected_target_id is not None and body.expected_target_id != catalog.target_id:
        raise HTTPException(409, "GRAPH_TARGET_CHANGED")
    env = next(
        (env for env in catalog.environments if env.id == body.environment_id), None
    )
    if body.environment_id is None and len(catalog.environments) == 1:
        env = catalog.environments[0]
    if env is None:
        raise HTTPException(422, "SELECT_ENVIRONMENT")
    chosen = set(body.source_ids)
    available = {source.id for source in env.sources}
    if not chosen <= available:
        raise HTTPException(403, "SOURCE_NOT_AVAILABLE")
    sources = [source for source in env.sources if not chosen or source.id in chosen]
    scopes = sorted({scope for source in sources for scope in source.scopes})
    if body.scope is not None and body.scope not in scopes:
        raise HTTPException(403, "SCOPE_NOT_AVAILABLE")
    if not sources:
        raise HTTPException(422, "SOURCE_NOT_AVAILABLE")
    # The unrestricted flag is valid only for the catalog's full active environment.
    all_sources = not chosen and not env.has_inactive_sources
    return GraphRAGRequest(
        question=body.question,
        mode=body.mode,
        environment=str(env.id),
        target=str(catalog.target_id),
        allow_all_sources=all_sources,
        allowed_sources=()
        if all_sources
        else tuple(str(source.id) for source in sources),
        allowed_scopes=tuple(scopes),
        scope=body.scope,
        time=body.time,
        selected_objects=tuple(body.selected_objects),
    )


@router.post("/query")
def query(
    body: WorkspaceQuery,
    response: Response,
    settings: Annotated[Settings, Depends(workspace_settings)],
    factory=Depends(runtime_factory),
    make_service=Depends(service_factory),
):
    response.headers["Cache-Control"] = "no-store"
    if not settings.graphrag_allow_cloud or not body.cloud_approved:
        raise HTTPException(403, "CLOUD_APPROVAL_REQUIRED")
    with workspace_runtime(settings, factory) as runtime:
        request = build_request(body, runtime.catalog)
        try:
            result = make_service(runtime)(request, supplementary=body.experimental == "supplementary")
        except CancelledError:
            raise HTTPException(499, "REQUEST_CANCELLED") from None
        if getattr(getattr(runtime, "sync", None), "state", None) is not None:
            from sqlite3 import Error

            from soc_graphrag.modules.graphrag.evidence_exchange import register

            try:
                register(runtime, result)
            except Error:
                # Workspace remains usable when the optional exchange catalog is unavailable.
                result["evidence_exchange_unavailable"] = True
        return result


class WorkspaceArchive(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_id: str = Field(max_length=36)
    token: str = Field(min_length=1, max_length=131072)
    operation: Literal["GetEvent", "InspectEvidence"]
    raw_ordinal: int | None = Field(default=None, ge=0, le=31)


@router.post("/experimental/archive")
def experimental_archive(
    body: WorkspaceArchive,
    response: Response,
    settings: Annotated[Settings, Depends(workspace_settings)],
    factory=Depends(runtime_factory),
):
    from soc_graphrag.modules.graphrag.archive import inspect

    response.headers["Cache-Control"] = "no-store"
    with workspace_runtime(settings, factory) as runtime:
        try:
            return inspect(runtime, body.token, body.record_id, body.operation, body.raw_ordinal)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None
