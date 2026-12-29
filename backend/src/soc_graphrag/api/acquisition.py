import asyncio
import re
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from ipaddress import ip_address
from typing import Annotated, Literal

from fastapi import APIRouter, Request, Response, Security
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel, SecretStr
from starlette.requests import ClientDisconnect

from soc_graphrag.infrastructure.kafka.coordinator import (
    ProducerError,
    ProducerErrorCode,
)
from soc_graphrag.modules.acquisition import limits
from soc_graphrag.modules.acquisition.contracts import (
    ErrorCode,
    ExternalMessage,
    IngestionError,
    InvalidExternalJson,
    parse_external_json,
)
from soc_graphrag.modules.auth.models import AuthError, principal_context
from soc_graphrag.modules.auth.repository import require_current
from soc_graphrag.modules.source_registry.errors import (
    AuthenticationRejected,
    AuthorizationRejected,
    InvalidServiceInput,
    StorageUnavailable,
)

from .acquisition_runtime import AcquisitionRuntime, IngestionResult

router = APIRouter(tags=["Acquisition"])
_BODY_TYPE = re.compile(r'application/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?', re.IGNORECASE | re.ASCII)
_BEARER = re.compile(r"Bearer +([A-Za-z0-9._~+/-]+=*)", re.IGNORECASE | re.ASCII)
_CHALLENGE = 'Bearer realm="soc-graphrag"'


class _Bearer(HTTPBearer):
    async def __call__(self, request: Request) -> SecretStr | None:
        headers = request.headers.getlist("authorization")
        match = _BEARER.fullmatch(headers[0]) if len(headers) == 1 else None
        return SecretStr(match[1]) if match else None


Credential = Annotated[SecretStr | None, Security(_Bearer(auto_error=False, scheme_name="IngestionBearer"))]


class DeliveryReceipt(BaseModel):
    topic: str
    partition: int
    offset: int


class Accepted(BaseModel):
    status: Literal["accepted"]
    message_id: str
    delivery: DeliveryReceipt


class ErrorDetail(BaseModel):
    code: str
    message: str
    delivery_outcome: Literal["not_enqueued", "unknown"]


class Failure(BaseModel):
    status: Literal["rejected", "unconfirmed"]
    error: ErrorDetail


class AcquisitionReadiness(BaseModel):
    status: Literal["ready", "not_ready"]


class _RejectedRequest(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(code)


def _failure(status: int, code: str, message: str, *, unknown: bool = False) -> JSONResponse:
    failure = Failure(
        status="unconfirmed" if unknown else "rejected",
        error=ErrorDetail(code=code, message=message, delivery_outcome="unknown" if unknown else "not_enqueued"),
    )
    return JSONResponse(failure.model_dump(), status_code=status,
                        headers={"WWW-Authenticate": _CHALLENGE} if status == 401 else None)


def _local_peer(request: Request) -> bool:
    try:
        return request.client is not None and ip_address(request.client.host).is_loopback
    except ValueError:
        return False


def _declared_length(request: Request) -> int | None:
    if (lengths := request.headers.getlist("content-length")):
        if len(lengths) != 1 or re.fullmatch(r"[0-9]+", lengths[0]) is None:
            raise _RejectedRequest(400, "invalid_content_length", "Content-Length must be one decimal length.")
        digits = lengths[0].lstrip("0") or "0"
        cap = str(limits.MAX_HTTP_BODY_BYTES)
        if (len(digits), digits) > (len(cap), cap):
            raise _RejectedRequest(413, "body_too_large", "Request body exceeds the size limit.")
        return int(digits)
    return None


async def _read_body(request: Request, timeout_s: float) -> bytes:
    content_types = request.headers.getlist("content-type")
    if len(content_types) != 1 or _BODY_TYPE.fullmatch(content_types[0].strip()) is None:
        raise _RejectedRequest(415, "unsupported_content_type", "Content-Type must be application/json in UTF-8.")
    encodings = request.headers.getlist("content-encoding")
    if encodings and (len(encodings) != 1 or encodings[0].strip().lower() != "identity"):
        raise _RejectedRequest(415, "unsupported_content_encoding", "Only identity Content-Encoding is supported.")
    declared = _declared_length(request)
    body = bytearray()
    try:
        async with asyncio.timeout(timeout_s):
            async for chunk in request.stream():
                if len(chunk) > limits.MAX_HTTP_BODY_BYTES - len(body):
                    raise _RejectedRequest(413, "body_too_large", "Request body exceeds the size limit.")
                body.extend(chunk)
    except TimeoutError:
        raise _RejectedRequest(408, "body_timeout", "Request body did not arrive before the deadline.") from None
    except ClientDisconnect:
        raise _RejectedRequest(400, "incomplete_body", "Request body did not arrive in full.") from None
    if declared is not None and declared != len(body):
        raise _RejectedRequest(400, "invalid_content_length", "Content-Length does not match the request body.")
    return bytes(body)


def _ingest(runtime: AcquisitionRuntime, body: bytes, credential: SecretStr, received_at: datetime,
            database=None) -> IngestionResult:
    try:
        message = parse_external_json(body)
    except InvalidExternalJson:
        raise _RejectedRequest(400, "invalid_json", "Request must contain valid UTF-8 JSON with unique keys.") from None
    except IngestionError as exc:
        if exc.code in (ErrorCode.BODY_TOO_LARGE, ErrorCode.PAYLOAD_TOO_LARGE):
            raise _RejectedRequest(413, exc.code.value, "Request body or raw payload exceeds the size limit.") from None
        raise _RejectedRequest(422, exc.code.value, "Request does not match the ingestion contract.") from None
    except Exception:
        raise _RejectedRequest(500, "internal_error", "Acquisition could not process the request.") from None
    principal = principal_context.get()
    if principal is None:
        return message.message_id, runtime.service.ingest(message, credential, received_at=received_at)

    @contextmanager
    def admission():
        with database.connect(immediate=True) as db:
            require_current(db, principal, admin=True)
            yield

    return message.message_id, runtime.service.ingest(message, credential, received_at=received_at, admission=admission)


_NOT_ENQUEUED = frozenset({
    ProducerErrorCode.UNAVAILABLE, ProducerErrorCode.CAPACITY, ProducerErrorCode.NATIVE_BUFFER_FULL,
    ProducerErrorCode.NOT_ENQUEUED,
})
_ERROR_RESPONSES = {
    400: {"model": Failure, "description": "Invalid JSON or incomplete body"},
    401: {"model": Failure, "description": "Bearer authentication failed",
          "headers": {"WWW-Authenticate": {"schema": {"type": "string"}}}},
    403: {"model": Failure, "description": "Source or connection is not authorized"},
    408: {"model": Failure, "description": "Request body deadline elapsed"},
    413: {"model": Failure, "description": "HTTP body or raw payload exceeds the size limit"},
    415: {"model": Failure, "description": "Unsupported media type or content encoding"},
    422: {"model": Failure, "description": "Invalid external message contract"},
    500: {"model": Failure, "description": "Internal acquisition error"},
    503: {"model": Failure, "description": "Acquisition unavailable or delivery unconfirmed"},
    504: {"model": Failure, "description": "Delivery outcome unknown at the caller deadline"},
}


@router.post(
    "/api/v1/logs", status_code=202, response_model=Accepted, responses=_ERROR_RESPONSES,
    openapi_extra={"requestBody": {"required": True, "content": {"application/json": {
        "schema": ExternalMessage.model_json_schema(),
    }}}},
)
async def post_logs(request: Request, credential: Credential) -> Accepted | JSONResponse:
    received_at = datetime.now(UTC)
    if not _local_peer(request):
        return _failure(403, "local_access_required", "Acquisition requires a local connection.")
    runtime: AcquisitionRuntime | None = getattr(request.app.state, "acquisition", None)
    if runtime is None or not runtime.admit():
        return _failure(503, "admission_unavailable", "Acquisition cannot admit another request.")

    task = None
    try:
        if credential is None:
            raise AuthenticationRejected()
        body = await _read_body(request, runtime.body_timeout_s)
        database = request.state.auth.repo.database if principal_context.get() else None
        task = runtime.start_ingestion(partial(_ingest, runtime, body, credential, received_at, database))
        message_id, receipt = await asyncio.shield(task)
        return Accepted(status="accepted", message_id=message_id, delivery=DeliveryReceipt(
            topic=receipt.topic, partition=receipt.partition, offset=receipt.offset,
        ))
    except _RejectedRequest as exc:
        return _failure(exc.status_code, exc.code, exc.message)
    except AuthError as exc:
        return _failure(exc.status, exc.detail, "Workspace session or role is unavailable.")
    except AuthenticationRejected:
        return _failure(401, "authentication_rejected", "Bearer authentication failed.")
    except AuthorizationRejected:
        return _failure(403, "authorization_rejected", "This source is not authorized for the client.")
    except StorageUnavailable:
        return _failure(503, "storage_unavailable", "Source Registry is unavailable.")
    except (IngestionError, InvalidServiceInput) as exc:
        if isinstance(exc, IngestionError) and exc.code is ErrorCode.SOURCE_CONTEXT_MISMATCH:
            return _failure(403, "source_context_mismatch", "This source is not authorized for the client.")
        return _failure(500, "envelope_preparation_failed", "Acquisition could not prepare the envelope.")
    except ProducerError as exc:
        if exc.code in _NOT_ENQUEUED:
            return _failure(503, exc.code.value, "Acquisition could not enqueue the message.")
        status = 504 if exc.code is ProducerErrorCode.CALLER_TIMEOUT else 503
        return _failure(status, exc.code.value, "Kafka delivery could not be confirmed.", unknown=True)
    except Exception:
        return _failure(500, "internal_error", "Acquisition could not process the request.", unknown=task is not None)
    finally:
        if task is None:
            runtime.release()


@router.get("/health/acquisition", response_model=AcquisitionReadiness, responses={
    403: {"model": Failure}, 503: {"model": AcquisitionReadiness},
})
async def acquisition_health(request: Request, response: Response) -> AcquisitionReadiness | JSONResponse:
    if not _local_peer(request):
        return _failure(403, "local_access_required", "Acquisition health requires a local connection.")
    runtime: AcquisitionRuntime | None = getattr(request.app.state, "acquisition", None)
    if runtime is not None and await runtime.is_ready():
        return AcquisitionReadiness(status="ready")
    response.status_code = 503
    return AcquisitionReadiness(status="not_ready")
