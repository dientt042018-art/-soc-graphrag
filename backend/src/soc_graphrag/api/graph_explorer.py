"""Loopback-only HTTP boundary for the existing evidence services."""

import logging
from collections.abc import Callable
from threading import Lock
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
from soc_graphrag.modules.evidence_access import retrieval as evidence
from soc_graphrag.modules.evidence_access.graph import EventFilter, GraphQueryService
from soc_graphrag.modules.evidence_access.inspector import EvidenceInspector
from soc_graphrag.modules.knowledge_graph.schema_v21 import RELATIONSHIP_TARGETS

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
    FindEvents | FindEntities | GetEvent | ExpandEntity | CorrelateEvent | InspectEvidence,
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


def create_app(make_reader: Callable[[], GraphQueryService], *, port: int) -> FastAPI:
    authority = f"127.0.0.1:{port}"
    origin = f"http://{authority}"
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    query_lock = Lock()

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
        if request.method == "POST":
            media = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if media != "application/json":
                return JSONResponse({"detail": "JSON request required"}, status_code=415)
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

    @app.post("/api/explorer")
    def query(body: ExplorerRequest):
        # The shared runtime target lock is nonblocking, even between readers.
        # Serialize this application's requests so they cannot contend with each other.
        try:
            with query_lock:
                reader = make_reader()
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
