import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from pydantic import SecretStr

_VERSION = "soc_v1"
_KEY_LENGTH = 87
_KEY = re.compile(
    r"soc_v1\.([0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})\.([A-Za-z0-9_-]{43})"
)
_DIGEST = re.compile(r"[0-9a-f]{64}")


class InvalidCredentialFormat(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class GeneratedCredential:
    credential_id: UUID
    api_key: SecretStr = field(repr=False)
    digest: SecretStr = field(repr=False)


@dataclass(frozen=True, slots=True)
class ParsedCredential:
    credential_id: UUID
    secret: SecretStr = field(repr=False)


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


def generate_credential() -> GeneratedCredential:
    credential_id = uuid4()
    secret = secrets.token_urlsafe(32)
    return GeneratedCredential(
        credential_id=credential_id,
        api_key=SecretStr(f"{_VERSION}.{credential_id}.{secret}"),
        digest=SecretStr(_digest(secret)),
    )


def parse_api_key(api_key: str | SecretStr) -> ParsedCredential:
    value = api_key.get_secret_value() if isinstance(api_key, SecretStr) else api_key
    if not isinstance(value, str) or len(value) != _KEY_LENGTH or (match := _KEY.fullmatch(value)) is None:
        raise InvalidCredentialFormat("Invalid API key format")
    return ParsedCredential(UUID(match[1]), SecretStr(match[2]))


def verify_digest(parsed: ParsedCredential, expected: SecretStr) -> bool:
    digest = expected.get_secret_value()
    return _DIGEST.fullmatch(digest) is not None and hmac.compare_digest(
        _digest(parsed.secret.get_secret_value()), digest
    )
