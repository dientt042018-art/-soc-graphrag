"""Loopback-only HTTP boundary for the existing evidence services."""

import logging
from collections.abc import Callable
from dataclasses import asdict
from threading import Lock
from time import time_ns
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.modules.graphrag.graph_retrieval import evidence
from soc_graphrag.modules.graphrag.graph_retrieval.exploration import TEMPLATES
from soc_graphrag.modules.graphrag.graph_retrieval.graph import (
    EventFilter,
    GraphQueryLimit,
    GraphQueryService,
    StaleProjection,
)
from soc_graphrag.modules.graphrag.graph_retrieval.inspector import EvidenceInspector
from soc_graphrag.modules.knowledge_graph.schema_v21 import (
    RELATIONSHIP_TARGETS,
    REPLAY_FIELDS,
    SOURCE_TYPES,
    SchemaV21Error,
)
from soc_graphrag.modules.knowledge_graph.synchronization.models import SyncBlocked
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.scope import scope_metadata

MAX_INT = 2**53 - 1
logger = logging.getLogger(__name__)
SOURCE_ID = r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
RECORD_ID = SOURCE_ID.replace("-4", "-5")
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
RecordID = Annotated[str, StringConstraints(pattern=RECORD_ID)]
SourceID = Annotated[str, StringConstraints(pattern=SOURCE_ID)]
SearchText = Annotated[str, StringConstraints(min_length=1, max_length=256)]
Scope = Annotated[str, StringConstraints(min_length=1, max_length=512)]
Unsigned = Annotated[int, Field(ge=0, le=MAX_INT)]
PageSize = Annotated[int, Field(ge=1, le=50)]


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Filters(StrictRequest):
    class_uid: Unsigned | None = None
    source_event_type: SearchText | None = None
    source_id: SourceID | None = None
    scope: Scope | None = None
    start_ms: Annotated[int, Field(ge=-MAX_INT, le=MAX_INT)] | None = None
    end_ms: Annotated[int, Field(ge=-MAX_INT, le=MAX_INT)] | None = None
    status_id: Unsigned | None = None
    observed_ip: SearchText | None = None
    observed_account: SearchText | None = None

    @model_validator(mode="after")
    def check_combinations(self):
        if self.start_ms is not None and self.end_ms is not None and self.start_ms > self.end_ms:
            raise ValueError("Invalid time range")
        if (self.observed_ip or self.observed_account) and not (self.source_id or self.scope):
            raise ValueError("Observed values require source or scope")
        return self


class Page(StrictRequest):
    limit: PageSize = 20
    offset: Unsigned = 0


class FindEvents(Page):
    operation: Literal["FindEvents"]
    filters: Filters = Field(default_factory=Filters)


class FindEntities(Page):
    operation: Literal["FindEntities"]
    entity_type: Literal["IPAddress", "Account", "Device", "Domain", "URL"]
    value: SearchText | None = None
    scope: Scope | None = None


class GetEvent(StrictRequest):
    operation: Literal["GetEvent"]
    record_id: RecordID


class GetSubgraph(StrictRequest):
    operation: Literal["GetSubgraph"]
    filters: Filters = Field(default_factory=Filters)
    record_ids: list[RecordID] = Field(default_factory=list, max_length=50)
    entity_ids: list[Digest] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def unique_seeds(self):
        if (len(set(self.record_ids)) != len(self.record_ids)
                or len(set(self.entity_ids)) != len(self.entity_ids)):
            raise ValueError("Duplicate graph seed")
        return self


class RecordRef(StrictRequest):
    record_id: RecordID
    pin: Digest | None = None


class ResolveEvidence(StrictRequest):
    operation: Literal["ResolveEvidence"]
    records: list[RecordRef] = Field(default_factory=list, max_length=1000)
    entity_ids: list[Digest] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def unique_batch(self):
        size = len(self.records) + len(self.entity_ids)
        if not 0 < size <= 1000 or len({r.record_id for r in self.records}) + len(set(self.entity_ids)) != size:
            raise ValueError("Invalid evidence batch")
        return self


class RelatedEntities(Page):
    operation: Literal["RelatedEntities"]
    seed_id: Digest
    template_id: SearchText
    related_id: Digest | None = None
    filters: Filters = Field(default_factory=Filters)
    offset: int = Field(default=0, ge=0, le=10000)

    @model_validator(mode="after")
    def validate_exploration(self):
        template = TEMPLATES.get(self.template_id)
        if not template or self.seed_id == self.related_id:
            raise ValueError("Invalid exploration")
        if self.filters.model_fields_set - {"source_event_type", "start_ms", "end_ms"}:
            raise ValueError("Unsupported filter")
        if self.filters.source_event_type is not None and self.filters.source_event_type not in template.event_types:
            raise ValueError("Incompatible event type")
        return self


class Timeline(Page):
    operation: Literal["Timeline"]
    source_event_type: SearchText
    source_id: SourceID | None = None
    scope: Scope | None = None
    from_ms: int = Field(ge=-8640000000000000, le=8640000000000000)
    to_exclusive_ms: int = Field(ge=-8640000000000000, le=8640000000000000)
    bucket_ms: int = Field(gt=0, le=MAX_INT)
    bucket: int | None = Field(default=None, ge=0, lt=200)
    offset: int = Field(default=0, ge=0, le=1000)
    timezone: SearchText = "UTC"

    @model_validator(mode="after")
    def valid_window(self):
        width = self.to_exclusive_ms - self.from_ms
        if (not 0 < width <= self.bucket_ms * 200 or
                self.source_event_type not in {name for _, name in SOURCE_TYPES.values()} or
                (self.bucket is None and self.offset) or
                (self.bucket is not None and self.bucket * self.bucket_ms >= width)):
            raise ValueError("Invalid timeline")
        return self


class SharedEvents(Page):
    operation: Literal["SharedEvents"]
    left: Digest
    right: Digest
    left_role: SearchText
    right_role: SearchText
    filters: Filters = Field(default_factory=Filters)
    offset: int = Field(default=0, ge=0, le=10000)

    @model_validator(mode="after")
    def valid_pair(self):
        if self.left == self.right or any(r not in RELATIONSHIP_TARGETS for r in (self.left_role, self.right_role)):
            raise ValueError("Invalid pair")
        return self


class ExpandEntity(Page):
    operation: Literal["ExpandEntity"]
    entity_id: Digest
    role: SearchText | None = None
    filters: Filters = Field(default_factory=Filters)

    @field_validator("role")
    @classmethod
    def known_role(cls, value):
        if value is not None and value not in RELATIONSHIP_TARGETS:
            raise ValueError("Unsupported relationship role")
        return value


class CorrelateEvent(StrictRequest):
    operation: Literal["CorrelateEvent"]
    record_id: RecordID
    rule: Literal["EC.01", "EC.02", "EC.03-O", "EC.03", "EC.04", "EC.05"]


class InspectEvidence(StrictRequest):
    operation: Literal["InspectEvidence"]
    record_id: RecordID
    raw_ordinal: Annotated[int, Field(ge=0, le=31)] | None = None


ExplorerRequest = Annotated[
    Timeline | RelatedEntities | ResolveEvidence | SharedEvents | FindEvents | FindEntities | GetEvent | GetSubgraph | ExpandEntity | CorrelateEvent | InspectEvidence,
    Field(discriminator="operation"),
]


def _request_model(body: ExplorerRequest) -> evidence.Request:
    params = body.model_dump(exclude={"operation"})
    if isinstance(body, (FindEvents, ExpandEntity)):
        params["filters"] = EventFilter(**params["filters"])
    request_type = {
        FindEvents: evidence.FindEvents,
        FindEntities: evidence.FindEntities,
        GetEvent: evidence.GetEvent,
        ExpandEntity: evidence.ExpandEntity,
        CorrelateEvent: evidence.CorrelateEvent,
        InspectEvidence: evidence.InspectEvidence,
    }[type(body)]
    return request_type(**params)


def create_app(make_reader: Callable[[], GraphQueryService], *, port: int, investigations=None, settings=None, auth_database=None) -> FastAPI:
    authority = f"127.0.0.1:{port}"
    origin = f"http://{authority}"
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    from soc_graphrag.api.auth import install_auth
    from soc_graphrag.core.config import Settings
    from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
    from soc_graphrag.modules.auth.repository import AuthRepository
    from soc_graphrag.modules.auth.service import AuthService

    settings = settings or Settings()
    database = auth_database or (investigations.repo.database if investigations else SQLiteDatabase(settings.sqlite_database))
    auth = AuthService(AuthRepository(database), settings)
    install_auth(app, lambda _request: auth)
    query_lock = Lock()
    if investigations is not None:
        from .investigation_graph import investigation_router

        app.include_router(investigation_router(investigations, query_lock))

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if (
            not request.client
            or request.client.host != "127.0.0.1"
            or request.headers.getlist("host") != [authority]
            or request.headers.getlist("origin") not in ([], [origin])
            or request.headers.get("sec-fetch-site") not in (None, "none", "same-origin")
        ):
            return JSONResponse({"detail": "Local Explorer request required"}, status_code=403)
        if request.method in {"POST", "PATCH"}:
            media = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if media != "application/json":
                return JSONResponse({"detail": "JSON request required"}, status_code=415)
        if request.method in {"POST", "PATCH"} and request.url.path.startswith("/api/explorer/investigations"):
            length = request.headers.get("content-length", "")
            if not length.isascii() or not length.isdecimal() or len(length) > 7 or int(length) > 2_097_152:
                return JSONResponse({"detail": "Investigation request exceeds limit"}, status_code=413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'"
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError):
        return JSONResponse({"detail": "Invalid Explorer operation or parameters"}, status_code=422)

    @app.get("/")
    def index():
        return RedirectResponse("/explorer/")

    @app.get("/api/explorer/context")
    def context():
        try:
            with query_lock:
                reader = make_reader()
                reader.events(limit=1)
                environment_id = reader.environment_id
                with reader.service.state.database.read_only() as connection:
                    registry = SourceRepository(connection)
                    environment = registry.get_environment(environment_id)
                    sources = registry.list_sources(environment_id)
                plan = reader.service.replay_plan
                scopes = {}
                if plan is not None and str(plan.environment_id) == environment_id:
                    for assignment in plan.assignments:
                        metadata = scope_metadata(plan, assignment)
                        for field in REPLAY_FIELDS:
                            if field in metadata:
                                scopes[metadata[field]] = f"{field} · {assignment.host_partition}"
                return {
                    "environment_id": environment_id,
                    "environment_name": environment.name,
                    "target_id": reader.target_id,
                    "sources": [{"source_id": entry.source_id, "name": entry.name} for entry in sources],
                    "scopes": [{"token": token, "label": scopes[token]} for token in sorted(scopes)],
                    "templates": [{**asdict(t), "event_types": t.event_types} for t in TEMPLATES.values()],
                    "event_types": sorted({event_type for _, event_type in SOURCE_TYPES.values()}),
                }
        except Exception as exc:
            logger.warning("Explorer context unavailable (%s)", type(exc).__name__)
            return JSONResponse({"detail": "Explorer context unavailable"}, status_code=503)

    @app.get("/api/explorer/overview")
    def overview():
        try:
            with query_lock:
                reader = make_reader()
                return {
                    "context": {"environment_id": reader.environment_id, "target_id": reader.target_id},
                    **reader.overview(),
                }
        except Exception as exc:
            logger.warning("Explorer overview unavailable (%s)", type(exc).__name__)
            return JSONResponse({"detail": "Explorer overview unavailable"}, status_code=503)

    @app.post("/api/explorer")
    def query(body: ExplorerRequest):
        # The shared runtime target lock is nonblocking, even between readers.
        # Serialize this application's requests so they cannot contend with each other.
        try:
            with query_lock:
                reader = make_reader()
                if isinstance(body, (GetSubgraph, ResolveEvidence, SharedEvents, RelatedEntities, Timeline)):
                    if isinstance(body, GetSubgraph):
                        result = reader.visualization(
                            filters=EventFilter(**body.filters.model_dump()),
                            record_ids=body.record_ids, entity_ids=body.entity_ids,
                        )
                    else:
                        try:
                            if isinstance(body, ResolveEvidence):
                                result = reader.resolve_evidence({r.record_id: r.pin for r in body.records},
                                                                 body.entity_ids)
                            elif isinstance(body, Timeline):
                                if body.source_id:
                                    with reader.service.state.database.read_only() as db:
                                        sources = SourceRepository(db).list_sources(reader.environment_id)
                                    if not any(str(entry.source_id) == body.source_id for entry in sources):
                                        raise SchemaV21Error("Unavailable source")
                                if body.scope:
                                    plan = reader.service.replay_plan
                                    if not plan or not any(body.scope == scope_metadata(plan, a).get(field)
                                                           for a in plan.assignments for field in REPLAY_FIELDS):
                                        raise SchemaV21Error("Unavailable scope")
                                result = reader.timeline(**body.model_dump(exclude={"operation", "timezone"}))
                                result.update(selection=body.model_dump(exclude_none=True), read_ms=time_ns() // 1000000)
                            elif isinstance(body, RelatedEntities):
                                result = reader.related_entities(body.seed_id, body.template_id,
                                                                 EventFilter(**body.filters.model_dump()),
                                                                 body.limit, body.offset, body.related_id)
                                result["selection"] = body.model_dump(exclude_none=True)
                            else:
                                result = reader.shared_events(body.left, body.right, body.left_role, body.right_role,
                                                              EventFilter(**body.filters.model_dump()),
                                                              body.limit, body.offset)
                        except (StaleProjection, GraphQueryLimit, SchemaV21Error, SyncBlocked) as exc:
                            reason = ("STALE" if isinstance(exc, StaleProjection) else
                                      "BUDGET" if isinstance(exc, GraphQueryLimit) else "UNAVAILABLE")
                            result = {"events": [], "entities": [], "relationships": [], "complete": False,
                                      "coverage": "NONE", "reason": reason, "next_offset": None}
                        result.update(operation=body.operation, snapshot="REQUEST_TRANSACTION",
                                      policy_sha256=reader.service.artifacts.reference.sha256)
                    response = JSONResponse({
                        "version": "graph-visualization-1.0.0",
                        "context": {"environment_id": reader.environment_id, "target_id": reader.target_id},
                        **result,
                    })
                    if len(response.body) > evidence.MAX_BUNDLE_BYTES:
                        return JSONResponse({"detail": "Graph response exceeds byte limit. Narrow filters."},
                                            status_code=413)
                    return response
                if isinstance(body, InspectEvidence):
                    service = EvidenceInspector(reader)
                else:
                    service = evidence.EvidenceRetrievalService(reader)
                bundle = service.retrieve(_request_model(body))
            return Response(bundle.to_json(), media_type="application/json")
        except Exception as exc:
            # Unexpected exceptions may contain stored values. Keep their text out of logs and responses.
            logger.error("Unexpected Explorer failure (%s)", type(exc).__name__)
            return JSONResponse({"detail": "Explorer request failed"}, status_code=500)

    app.mount(
        "/explorer",
        StaticFiles(directory=PROJECT_ROOT / "frontend/graph-explorer", html=True),
        name="graph-explorer",
    )
    return app
