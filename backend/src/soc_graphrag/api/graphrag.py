"""Local HTTP boundary for the existing INT.10F runtime."""

from contextlib import contextmanager
from ipaddress import ip_address
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import UUID4, BaseModel, ConfigDict, Field, StringConstraints

from soc_graphrag.api.source_registry import Database
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.modules.graphrag.context import ContextError
from soc_graphrag.modules.graphrag.models import GraphRAGRequest, GraphRAGResult
from soc_graphrag.modules.graphrag.query_models import Mode, TimeWindow
from soc_graphrag.modules.graphrag.runtime import open_runtime

router = APIRouter(prefix="/api/v1/graphrag", tags=["GraphRAG"])
DISPLAY_LIMIT = 1000
KINDS = (
    "events",
    "entities",
    "relationships",
    "observations",
    "correlations",
    "aggregations",
    "normalized",
    "provenance",
)
EVENT_FIELDS = frozenset(
    """
record_id environment_id source_id source_event_type class_uid time_kind record_time_ms scope_status
payload_sha256 projection_fingerprint normalized_lineage_sha256 mapping_id mapping_version mapping_sha256
ocsf_schema_version ocsf_schema_sha256 status_id account_label src_ip dst_ip observed_hostname auth_method
http_method request_target request_path response_code native_protocol protocol_num src_port dst_port dns_query_name
dns_query_type rcode rcode_id finding_title severity_id activity_name audit_type audit_operation audit_observed_hostname
""".split()
)


class WorkspaceQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    mode: Mode
    environment_id: UUID4 | None = None
    source_ids: list[UUID4] = Field(default_factory=list, max_length=128)
    scope: Annotated[str, StringConstraints(min_length=1, max_length=512)] | None = None
    time: TimeWindow | None = None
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
            "GEMINI_NOT_CONFIGURED",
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
                "configured": bool(provider.gemini_api_key.get_secret_value().strip()),
                "cloud_allowed": settings.graphrag_allow_cloud,
            },
            "modes": list(Mode),
        }


def build_request(body, catalog):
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
    )


def display_row(kind, row):
    if kind == "events":
        return {
            "labels": row["labels"],
            "props": {k: v for k, v in row["props"].items() if k in EVENT_FIELDS},
        }
    if kind == "normalized":
        return {
            k: row[k]
            for k in ("record_id", "payload_sha256", "validation_status")
            if k in row
        }
    if kind == "provenance":
        return {
            k: row[k]
            for k in ("record_id", "payload_sha256", "source_id", "scope_status")
            if k in row
        }
    if kind == "observations":
        obs = row.get("observation", {})
        return {
            "record_id": row.get("record_id"),
            "observation": {
                k: obs[k]
                for k in ("role", "field_path", "observed_value", "entity_id", "rel_id")
                if k in obs
            },
        }
    return row


def workspace_result(result: GraphRAGResult):
    reasoning = result.reasoning
    response = result.response
    blocked = {"FAILED", "BLOCKED"}
    hide_evidence = result.status in blocked or (
        response is not None
        and (response.status in blocked or response.retrieval_status in blocked)
    )
    if hide_evidence and response is not None:
        response = response.model_copy(
            update={
                "answer": response.answer
                if response.status == "CLARIFICATION"
                else "Không thể xuất kết quả bằng chứng cho lượt này.",
                "findings": (),
                "citations": (),
                "hypotheses": (),
                "assessments": (),
                "coverage": (),
                "objective_results": (),
                "http_activities": None,
            }
        )
    query = reasoning.query if reasoning else None
    entries = {}
    stages = []
    for stage in reasoning.stages if reasoning else ():
        execution = stage.execution
        plan = stage.plan
        steps = execution.steps if execution else ()
        if hide_evidence:
            steps = tuple(
                step.model_copy(update={"evidence": (), "correlation_seeds": ()})
                for step in steps
            )
        stages.append(
            {
                "number": stage.number,
                "status": execution.status if execution else None,
                "diagnostics": stage.diagnostics,
                "plan": {
                    "contract_version": plan.contract_version,
                    "steps": [
                        {
                            "step_id": step.step_id,
                            "objective_id": step.objective_id,
                            "operation": step.parameters.operation,
                            "depends_on": [
                                binding.upstream_step_id
                                for binding in step.input_bindings
                            ],
                        }
                        for step in plan.steps
                    ],
                }
                if plan
                else None,
                "steps": steps,
            }
        )
        if execution and not hide_evidence:
            for kind in KINDS:
                for key, row in getattr(execution.evidence_set, kind).items():
                    entries[(stage.number, kind, key)] = row
    cited = (
        [
            (c.reference.stage, c.reference.kind, c.reference.key)
            for c in response.citations
        ]
        if response
        else []
    )
    preferred = cited.copy()
    if response:
        preferred.extend(
            (ref.stage, ref.kind, ref.key)
            for assessment in response.assessments
            for ref in (
                *assessment.supporting_evidence,
                *assessment.contradicting_evidence,
            )
        )
        preferred.extend(
            (ref.stage, ref.kind, ref.key)
            for hypothesis in response.hypotheses
            for ref in hypothesis.basis_evidence
        )
    order = dict.fromkeys([*preferred, *entries])
    # The list cap limits optional evidence. Any exported citation must resolve.
    kept = [ref for ref in order if ref in entries][
        : max(DISPLAY_LIMIT, len(set(cited) & entries.keys()))
    ]
    evidence = [
        {
            "reference": {"stage": stage, "kind": kind, "key": key},
            "data": display_row(kind, entries[(stage, kind, key)]),
        }
        for stage, kind, key in kept
    ]

    def consistent_nodes(kind):
        nodes, conflicts = {}, set()
        for item in evidence:
            ref, data = item["reference"], item["data"]
            if ref["kind"] != kind:
                continue
            key = ref["key"]
            if key in nodes and nodes[key] != data:
                conflicts.add(key)
            nodes[key] = data
        return {key: value for key, value in nodes.items() if key not in conflicts}

    events = consistent_nodes("events")
    entities = consistent_nodes("entities")
    edges = {
        item["reference"]["key"]: row
        for item in evidence
        if item["reference"]["kind"] == "relationships"
        and (row := item["data"])["record_id"] in events
        and row["entity_id"] in entities
    }
    return {
        "contract_version": "soc.graphrag.workspace.v2",
        "status": result.status,
        "context": result.context,
        "response": response,
        "diagnostics": result.diagnostics,
        "metrics": result.metrics,
        "interpretation": {
            "status": query.status,
            "reason": query.reason,
            "clarification": query.clarification,
            "provider_error": query.provider_error,
            "objectives": [
                objective.model_dump(mode="json")
                for objective in query.objectives
            ],
        }
        if query
        else None,
        "playbook": reasoning.playbook if reasoning else None,
        "stages": stages,
        "evidence": evidence,
        "evidence_limited": len(kept) < len(entries),
        "graph": {
            "events": list(events.values()),
            "entities": list(entities.values()),
            "relationships": list(edges.values()),
        },
    }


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
        if body.experimental is not None:
            from soc_graphrag.experimental_graphrag.workspace import workspace

            return workspace(runtime, request, supplementary=body.experimental == "supplementary")
        return workspace_result(make_service(runtime).run(request))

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
    from soc_graphrag.experimental_graphrag.archive import inspect

    response.headers["Cache-Control"] = "no-store"
    with workspace_runtime(settings, factory) as runtime:
        try:
            return inspect(runtime, body.token, body.record_id, body.operation, body.raw_ordinal)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None
