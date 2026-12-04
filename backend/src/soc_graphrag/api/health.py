from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from soc_graphrag.bootstrap import Infrastructure

router = APIRouter(prefix="/api/v1/health", tags=["health"])
DependencyStatus = Literal["available", "unavailable"]


class DependencyHealth(BaseModel):
    sqlite: DependencyStatus
    neo4j: DependencyStatus


class Readiness(BaseModel):
    status: Literal["ready", "not_ready"]
    dependencies: DependencyHealth


@router.get("/live")
def live() -> dict[str, str]:
    return {"status": "alive"}


@router.get("/ready", responses={503: {"model": Readiness}})
def ready(request: Request, response: Response) -> Readiness:
    infrastructure: Infrastructure = request.app.state.infrastructure
    sqlite_available = infrastructure.sqlite.is_available()
    neo4j_available = infrastructure.neo4j.is_available()
    is_ready = sqlite_available and neo4j_available
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Readiness(
        status="ready" if is_ready else "not_ready",
        dependencies=DependencyHealth(
            sqlite="available" if sqlite_available else "unavailable",
            neo4j="available" if neo4j_available else "unavailable",
        ),
    )
