import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from ipaddress import ip_address
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import UUID4, BaseModel, ConfigDict, ValidationError

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.source_registry.errors import NotFound, SourcePersistenceError
from soc_graphrag.modules.source_registry.models import (
    Environment,
    IngestionClient,
    RegistryStatus,
    UtcTimestamp,
)
from soc_graphrag.modules.source_registry.repository import SourceRepository

router = APIRouter(prefix="/api/v1", tags=["Source Registry"])


class SourceSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source_id: UUID4
    environment_id: UUID4
    name: str
    source_type_hint: str | None
    producer_hint: str | None
    status: RegistryStatus
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


def local_database(request: Request) -> SQLiteDatabase:
    try:
        local = request.client is not None and ip_address(request.client.host).is_loopback
    except ValueError:
        local = False
    if not local:
        raise HTTPException(status_code=403, detail="Source Registry reads require a local connection")
    return request.app.state.infrastructure.sqlite


@contextmanager
def read_repository(database: SQLiteDatabase) -> Iterator[SourceRepository]:
    try:
        with database.read_only() as connection:
            yield SourceRepository(connection)
    except NotFound:
        raise HTTPException(status_code=404, detail="Source Registry record not found") from None
    except (SourcePersistenceError, sqlite3.Error, OSError, ValidationError, ValueError):
        raise HTTPException(status_code=503, detail="Source Registry storage unavailable") from None


Database = Annotated[SQLiteDatabase, Depends(local_database)]


@router.get("/environments")
def environments(database: Database) -> list[Environment]:
    with read_repository(database) as repository:
        return repository.list_environments()


@router.get("/environments/{environment_id}/sources")
def environment_sources(environment_id: UUID4, database: Database) -> list[SourceSummary]:
    with read_repository(database) as repository:
        repository.get_environment(environment_id)
        return [SourceSummary.model_validate(source) for source in repository.list_sources(environment_id)]


@router.get("/sources/{source_id}")
def source_details(source_id: UUID4, database: Database) -> SourceSummary:
    with read_repository(database) as repository:
        return SourceSummary.model_validate(repository.get_source(source_id))


@router.get("/environments/{environment_id}/clients")
def environment_clients(environment_id: UUID4, database: Database) -> list[IngestionClient]:
    with read_repository(database) as repository:
        repository.get_environment(environment_id)
        return repository.list_clients(environment_id)
