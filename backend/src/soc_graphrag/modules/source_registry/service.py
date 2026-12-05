import hmac
import json
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import UUID4, SecretStr, TypeAdapter, ValidationError

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase

from .credentials import (
    InvalidCredentialFormat,
    ParsedCredential,
    generate_credential,
    parse_api_key,
    verify_digest,
)
from .errors import (
    AuthenticationRejected,
    AuthorizationRejected,
    InvalidServiceInput,
    NotFound,
    SourcePersistenceError,
    StorageUnavailable,
)
from .models import ClientCredential, NonBlank, UtcTimestamp
from .repository import SourceRepository
from .service_models import (
    AuthenticatedClient,
    AuthorizedSourceContext,
    IssuedCredential,
)

_ID = TypeAdapter(UUID4)
_EXPIRES = TypeAdapter(UtcTimestamp)
_EXTERNAL_ID = TypeAdapter(NonBlank)
_AUTH_FAILURE = "Ingestion client authentication rejected"
_SOURCE_FAILURE = "Ingestion source authorization rejected"


def _identifier(value: UUID | str) -> UUID:
    try:
        return _ID.validate_python(value)
    except ValidationError:
        raise InvalidServiceInput("Expected a UUIDv4 identifier") from None


def _expiration(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, datetime):
        raise InvalidServiceInput("Credential expiry must be a UTC datetime")
    try:
        return _EXPIRES.validate_python(value)
    except ValidationError:
        raise InvalidServiceInput("Credential expiry must be a UTC datetime") from None


def _external_id(value: str) -> str:
    try:
        return _EXTERNAL_ID.validate_python(value)
    except ValidationError:
        raise InvalidServiceInput("External source ID must be a nonblank string") from None


def _parse(api_key: str | SecretStr) -> ParsedCredential:
    try:
        return parse_api_key(api_key)
    except InvalidCredentialFormat:
        raise AuthenticationRejected(_AUTH_FAILURE) from None


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SourceRegistryService:
    """Point-in-time credential verification and source authorization for ingestion."""

    def __init__(self, database: SQLiteDatabase, *, clock: Callable[[], datetime] = _utc_now) -> None:
        self._database = database
        self._clock = clock
        self._proof_key = secrets.token_bytes(32)

    @contextmanager
    def _transaction(self, *, write: bool = False) -> Iterator[SourceRepository]:
        try:
            with SourceRepository.transaction(self._database, write=write) as repository:
                yield repository
        except (SourcePersistenceError, ValidationError, json.JSONDecodeError):
            raise StorageUnavailable("Source Registry persistence is unavailable") from None

    def _now(self) -> datetime:
        now = self._clock()
        if not isinstance(now, datetime) or now.utcoffset() != timedelta(0):
            raise InvalidServiceInput("Service clock must return a UTC datetime")
        return now.astimezone(UTC)

    def issue_credential(
        self, client_id: UUID | str, expires_at: datetime | None = None
    ) -> IssuedCredential:
        client_id = _identifier(client_id)
        expires_at = _expiration(expires_at)
        with self._transaction(write=True) as repository:
            try:
                client = repository.get_client(client_id)
                environment = repository.get_environment(client.environment_id)
            except NotFound:
                raise InvalidServiceInput("Ingestion client does not exist") from None
            if client.status != "ACTIVE" or environment.status != "ACTIVE":
                raise AuthorizationRejected("Credential issuance requires an active client and environment")
            if expires_at is not None and expires_at <= self._now():
                raise InvalidServiceInput("Credential expiry must be later than issuance")
            generated = generate_credential()
            credential = repository.store_credential_digest(
                client_id=client_id,
                credential_id=generated.credential_id,
                secret_digest=generated.digest.get_secret_value(),
                expires_at=expires_at,
            )
            if expires_at is not None and expires_at <= credential.created_at:
                raise InvalidServiceInput("Credential expiry must be later than issuance")
        return IssuedCredential(credential=credential, api_key=generated.api_key)

    def revoke_credential(self, credential_id: UUID | str) -> ClientCredential:
        credential_id = _identifier(credential_id)
        with self._transaction(write=True) as repository:
            try:
                credential = repository.revoke_credential(credential_id)
            except NotFound:
                raise InvalidServiceInput("Credential does not exist") from None
        return credential

    def _current_identity(
        self, repository: SourceRepository, credential_id: UUID, now: datetime
    ) -> tuple[AuthenticatedClient, SecretStr]:
        try:
            credential = repository.get_credential(credential_id)
            if credential.status != "ACTIVE" or (credential.expires_at is not None and now >= credential.expires_at):
                raise AuthenticationRejected(_AUTH_FAILURE)
            client = repository.get_client(credential.client_id)
            environment = repository.get_environment(client.environment_id)
            if client.status != "ACTIVE" or environment.status != "ACTIVE":
                raise AuthenticationRejected(_AUTH_FAILURE)
            digest = repository.get_credential_digest(credential_id)
        except NotFound:
            raise AuthenticationRejected(_AUTH_FAILURE) from None
        return AuthenticatedClient(environment_id=environment.environment_id, client_id=client.client_id,
                                   credential_id=credential_id), digest

    def _authenticate(
        self, repository: SourceRepository, parsed: ParsedCredential, now: datetime
    ) -> tuple[AuthenticatedClient, SecretStr]:
        identity, digest = self._current_identity(repository, parsed.credential_id, now)
        if not verify_digest(parsed, digest):
            raise AuthenticationRejected(_AUTH_FAILURE)
        return identity, digest

    def _proof(self, identity: AuthenticatedClient, digest: SecretStr) -> bytes:
        message = (identity.credential_id.bytes + identity.client_id.bytes + identity.environment_id.bytes
                   + digest.get_secret_value().encode("utf-8"))
        return hmac.digest(self._proof_key, message, "sha256")

    def authenticate_client(self, api_key: str | SecretStr) -> AuthenticatedClient:
        parsed = _parse(api_key)
        with self._transaction() as repository:
            identity, digest = self._authenticate(repository, parsed, self._now())
            identity._proof = self._proof(identity, digest)
        return identity

    def _authorize(
        self, repository: SourceRepository, identity: AuthenticatedClient, external_source_id: str, now: datetime
    ) -> AuthorizedSourceContext:
        try:
            binding = repository.resolve_binding(identity.client_id, external_source_id)
        except NotFound:
            raise AuthorizationRejected(_SOURCE_FAILURE) from None
        if (binding.client_id != identity.client_id or binding.environment_id != identity.environment_id
                or binding.external_source_id != external_source_id
                or any(status != "ACTIVE" for status in (binding.environment_status, binding.client_status,
                                                         binding.source_status, binding.binding_status))):
            raise AuthorizationRejected(_SOURCE_FAILURE)
        return AuthorizedSourceContext(
            environment_id=binding.environment_id,
            client_id=binding.client_id,
            source_id=binding.source_id,
            binding_id=binding.binding_id,
            credential_id=identity.credential_id,
            external_source_id=binding.external_source_id,
            producer_hint=binding.source_metadata.producer_hint,
            source_type_hint=binding.source_metadata.source_type_hint,
            source_config_json=json.dumps(binding.source_metadata.source_config, ensure_ascii=False, allow_nan=False),
            authorized_at=now,
        )

    def authorize_source(
        self, authenticated_client: AuthenticatedClient, external_source_id: str
    ) -> AuthorizedSourceContext:
        if not isinstance(authenticated_client, AuthenticatedClient) or not isinstance(authenticated_client._proof, bytes):
            raise AuthenticationRejected(_AUTH_FAILURE)
        external_source_id = _external_id(external_source_id)
        with self._transaction() as repository:
            now = self._now()
            current, digest = self._current_identity(repository, authenticated_client.credential_id, now)
            if (authenticated_client.client_id != current.client_id
                    or authenticated_client.environment_id != current.environment_id
                    or not hmac.compare_digest(authenticated_client._proof, self._proof(current, digest))):
                raise AuthenticationRejected(_AUTH_FAILURE)
            return self._authorize(repository, current, external_source_id, now)

    def authorize_ingestion(self, api_key: str | SecretStr, external_source_id: str) -> AuthorizedSourceContext:
        parsed = _parse(api_key)
        external_source_id = _external_id(external_source_id)
        with self._transaction() as repository:
            now = self._now()
            identity, _ = self._authenticate(repository, parsed, now)
            return self._authorize(repository, identity, external_source_id, now)
