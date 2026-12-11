import json
import math
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError

from .models import ProfileReference, SourceProfile

MAX_PROFILE_BYTES = 65_536


class ProfileConfigErrorCode(StrEnum):
    IO_ERROR = "IO_ERROR"
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"
    INVALID_ENCODING = "INVALID_ENCODING"
    INVALID_JSON = "INVALID_JSON"
    DUPLICATE_JSON_KEY = "DUPLICATE_JSON_KEY"
    UNSUPPORTED_SCHEMA_VERSION = "UNSUPPORTED_SCHEMA_VERSION"
    INVALID_PROFILE = "INVALID_PROFILE"
    DUPLICATE_PROFILE_ID = "DUPLICATE_PROFILE_ID"


class ProfileConfigError(ValueError):
    def __init__(self, code: ProfileConfigErrorCode, path: Path | None = None) -> None:
        self.code = code
        self.path = path
        super().__init__(code.value)


@dataclass(frozen=True, slots=True)
class LoadedProfile:
    profile: SourceProfile
    reference: ProfileReference


class _DuplicateKey(ValueError):
    pass


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey
        result[key] = value
    return result


def _finite_float(token: str) -> float:
    number = float(token)
    if not math.isfinite(number):
        raise ValueError("Nonfinite JSON number")
    return number


def load_profile(path: Path) -> LoadedProfile:
    try:
        if not path.is_file():
            raise ProfileConfigError(ProfileConfigErrorCode.IO_ERROR, path)
        with path.open("rb") as file:
            raw = file.read(MAX_PROFILE_BYTES + 1)
    except OSError:
        raise ProfileConfigError(ProfileConfigErrorCode.IO_ERROR, path) from None
    if len(raw) > MAX_PROFILE_BYTES:
        raise ProfileConfigError(ProfileConfigErrorCode.LIMIT_EXCEEDED, path)

    try:
        document = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_finite_float,
            parse_float=_finite_float,
        )
    except UnicodeDecodeError:
        raise ProfileConfigError(
            ProfileConfigErrorCode.INVALID_ENCODING, path
        ) from None
    except _DuplicateKey:
        raise ProfileConfigError(
            ProfileConfigErrorCode.DUPLICATE_JSON_KEY, path
        ) from None
    except (ValueError, RecursionError):
        raise ProfileConfigError(ProfileConfigErrorCode.INVALID_JSON, path) from None

    try:
        profile = SourceProfile.model_validate(document)
    except ValidationError as error:
        code = ProfileConfigErrorCode.INVALID_PROFILE
        if any(
            issue["type"] == "unsupported_profile_schema"
            for issue in error.errors(include_input=False, include_context=False)
        ):
            code = ProfileConfigErrorCode.UNSUPPORTED_SCHEMA_VERSION
        raise ProfileConfigError(code, path) from None

    reference = ProfileReference(
        profile_id=profile.profile_id,
        version=profile.version,
        sha256=sha256(raw).hexdigest(),
    )
    return LoadedProfile(profile, reference)
