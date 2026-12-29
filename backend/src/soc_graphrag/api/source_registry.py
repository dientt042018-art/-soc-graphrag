import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from ipaddress import ip_address
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import (
    UUID4,
    AfterValidator,
    BaseModel,
    ConfigDict,
    TypeAdapter,
    ValidationError,
)

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import ContextHint, IngestionError
from soc_graphrag.modules.auth.models import current
from soc_graphrag.modules.auth.repository import require_current
from soc_graphrag.modules.source_registry.errors import (
    Conflict,
    NotFound,
    SourcePersistenceError,
)
from soc_graphrag.modules.source_registry.models import (
    Environment,
    IngestionClient,
    NonBlank,
    RegistryStatus,
    SourceBinding,
    SourceMetadata,
    UtcTimestamp,
)
from soc_graphrag.modules.source_registry.repository import SourceRepository

router = APIRouter(prefix="/api/v1", tags=["Source Registry"])
_CONTEXT_HINT = TypeAdapter(ContextHint)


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


def _loopback(host: str) -> bool:
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def local_database(request: Request) -> SQLiteDatabase:
    if request.client is None or not _loopback(request.client.host):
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


def _source_text(value: str) -> str:
    try:
        return _CONTEXT_HINT.validate_python(value)
    except IngestionError:
        raise ValueError("Invalid source metadata") from None


SourceText = Annotated[NonBlank, AfterValidator(_source_text)]


class _RegistryWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class RegisterSource(_RegistryWrite):
    name: SourceText
    source_type_hint: SourceText | None = None
    producer_hint: SourceText | None = None
    client_id: UUID4
    external_source_id: SourceText


class RenameSource(_RegistryWrite):
    name: SourceText


def _check_write_request(request: Request) -> None:
    hosts = request.headers.getlist("host")
    try:
        host = urlsplit(f"//{hosts[0]}") if len(hosts) == 1 else None
        # Accessing .port validates the syntax and range.
        port = host.port if host else None
        valid_host = (
            host is not None
            and host.netloc == hosts[0]
            and not any(char.isspace() for char in hosts[0])
            and host.username is None
            and (port is None or port > 0)
            and (host.hostname == "localhost" or _loopback(host.hostname or ""))
        )
    except ValueError:
        valid_host = False
    if (
        request.client is None
        or not _loopback(request.client.host)
        or not valid_host
        or request.headers.getlist("origin") not in ([], [f"{request.url.scheme}://{hosts[0]}"])
        or request.headers.getlist("sec-fetch-site") not in ([], ["none"], ["same-origin"])
    ):
        raise HTTPException(403, "Local Source Registry request required")
    types = request.headers.getlist("content-type")
    if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON request required")


class _RegistryWriteRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request: Request):
            _check_write_request(request)
            try:
                return await handler(request)
            except RequestValidationError:
                # FastAPI's default error includes the rejected input values.
                raise HTTPException(422, "Invalid Source Registry request") from None

        return guarded


write_router = APIRouter(route_class=_RegistryWriteRoute)


@contextmanager
def write_repository(database: SQLiteDatabase) -> Iterator[SourceRepository]:
    try:
        if not database.path.is_file():
            raise OSError("Source Registry database is missing")
        with database.connect(immediate=True) as connection:
            require_current(connection, current(), admin=True)
            yield SourceRepository(connection)
    except NotFound:
        raise HTTPException(404, "Source Registry record not found") from None
    except Conflict:
        raise HTTPException(409, "External Source ID already exists for this Client") from None
    except (SourcePersistenceError, sqlite3.Error, OSError, ValidationError, ValueError):
        raise HTTPException(503, "Source Registry storage unavailable") from None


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


@router.get("/sources/{source_id}/bindings")
def source_bindings(source_id: UUID4, database: Database) -> list[SourceBinding]:
    with read_repository(database) as repository:
        repository.get_source(source_id)
        return repository.list_source_bindings(source_id)


@write_router.post("/environments/{environment_id}/sources", status_code=201)
def register_source(environment_id: UUID4, body: RegisterSource, database: Database) -> SourceSummary:
    with write_repository(database) as repository:
        environment = repository.get_environment(environment_id)
        client = repository.get_client(body.client_id)
        if client.environment_id != environment_id:
            raise HTTPException(422, "Client does not belong to this Environment")
        if environment.status != "ACTIVE" or client.status != "ACTIVE":
            raise HTTPException(409, "Environment and Client must be active")
        source = repository.create_source(
            environment_id=environment_id,
            metadata=SourceMetadata(
                name=body.name, source_type_hint=body.source_type_hint, producer_hint=body.producer_hint,
            ),
        )
        repository.create_binding(
            environment_id=environment_id, client_id=body.client_id,
            source_id=source.source_id, external_source_id=body.external_source_id,
        )
        return SourceSummary.model_validate(source)


@write_router.patch("/sources/{source_id}")
def rename_source(source_id: UUID4, body: RenameSource, database: Database) -> SourceSummary:
    with write_repository(database) as repository:
        return SourceSummary.model_validate(repository.rename_source(source_id, body.name))


@write_router.post("/sources/{source_id}/disable")
def disable_source(source_id: UUID4, body: _RegistryWrite, database: Database) -> SourceSummary:
    with write_repository(database) as repository:
        return SourceSummary.model_validate(repository.disable_source(source_id))


router.include_router(write_router)
