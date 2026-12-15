import json
from dataclasses import dataclass
from enum import Enum, StrEnum
from hashlib import sha256
from math import isfinite
from pathlib import Path
from typing import Self

from pydantic import BaseModel, TypeAdapter, ValidationError

from ..source_adapter.models import ProfileId
from .config_models import (
    KeyValueParserConfig,
    ParserConfig,
    StructuredParserConfig,
    TextParserConfig,
)
from .models import ParserConfigReference

MAX_CONFIG_BYTES = 65_536
_ID = TypeAdapter(ProfileId)


class ParserConfigErrorCode(StrEnum):
    IO_ERROR = "IO_ERROR"
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"
    INVALID_ENCODING = "INVALID_ENCODING"
    INVALID_JSON = "INVALID_JSON"
    DUPLICATE_JSON_KEY = "DUPLICATE_JSON_KEY"
    UNSUPPORTED_SCHEMA_VERSION = "UNSUPPORTED_SCHEMA_VERSION"
    UNKNOWN_CONFIG_FAMILY = "UNKNOWN_CONFIG_FAMILY"
    INVALID_CONFIG = "INVALID_CONFIG"
    DUPLICATE_CONFIG_ID = "DUPLICATE_CONFIG_ID"


class ParserConfigError(ValueError):
    def __init__(self, code: ParserConfigErrorCode, path: Path | None = None) -> None:
        self.code = code
        self.path = path
        super().__init__(code.value)


class ConfigValidators:
    """Explicitly register the validated config model for each family."""

    def __init__(self) -> None:
        self._models: dict[str, type[ParserConfig]] = {}

    def register(self, family: str, model: type[ParserConfig]) -> None:
        _ID.validate_python(family)
        if family in self._models:
            raise ValueError("A config validator is already registered for this family")
        self._models[family] = model

    def get(self, family: str) -> type[ParserConfig] | None:
        return self._models.get(family)

    @classmethod
    def defaults(cls) -> Self:
        validators = cls()
        validators.register("structured", StructuredParserConfig)
        validators.register("text", TextParserConfig)
        validators.register("key_value", KeyValueParserConfig)
        return validators


@dataclass(frozen=True, slots=True)
class LoadedParserConfig:
    config: ParserConfig
    reference: ParserConfigReference

    def __post_init__(self) -> None:
        if (self.config.config_id, self.config.version) != (
            self.reference.config_id,
            self.reference.version,
        ):
            raise ValueError("Config reference does not match the config identity")
        _require_immutable(self.config)


def _require_immutable(value: object) -> None:
    # Extension validators also have to publish an immutable config snapshot.
    if value is None or isinstance(value, (str, bool, int, float, Enum)):
        return
    if isinstance(value, tuple):
        for item in value:
            _require_immutable(item)
        return
    if (
        isinstance(value, BaseModel)
        and value.model_config.get("frozen")
        and value.model_config.get("extra") == "forbid"
    ):
        for name in type(value).model_fields:
            _require_immutable(getattr(value, name))
        return
    raise ValueError("Parser configuration fields must be immutable")


class _DuplicateKey(ValueError):
    pass


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise _DuplicateKey
        obj[key] = value
    return obj


def _finite_float(token: str) -> float:
    value = float(token)
    if not isfinite(value):
        raise ValueError("Nonfinite JSON number")
    return value


def _read_document(path: Path) -> tuple[object, bytes]:
    try:
        if not path.is_file():
            raise ParserConfigError(ParserConfigErrorCode.IO_ERROR, path)
        with path.open("rb") as file:
            raw = file.read(MAX_CONFIG_BYTES + 1)
    except OSError:
        raise ParserConfigError(ParserConfigErrorCode.IO_ERROR, path) from None
    if len(raw) > MAX_CONFIG_BYTES:
        raise ParserConfigError(ParserConfigErrorCode.LIMIT_EXCEEDED, path)

    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_float=_finite_float,
            parse_constant=_finite_float,
        ), raw
    except UnicodeDecodeError:
        raise ParserConfigError(ParserConfigErrorCode.INVALID_ENCODING, path) from None
    except _DuplicateKey:
        raise ParserConfigError(
            ParserConfigErrorCode.DUPLICATE_JSON_KEY, path
        ) from None
    except (ValueError, RecursionError):
        raise ParserConfigError(ParserConfigErrorCode.INVALID_JSON, path) from None


def load_parser_config(
    path: Path, validators: ConfigValidators | None = None
) -> LoadedParserConfig:
    document, raw = _read_document(path)
    if not isinstance(document, dict):
        raise ParserConfigError(ParserConfigErrorCode.INVALID_CONFIG, path)
    if "schema_version" in document and (
        type(document["schema_version"]) is not int or document["schema_version"] != 1
    ):
        raise ParserConfigError(ParserConfigErrorCode.UNSUPPORTED_SCHEMA_VERSION, path)
    try:
        family = _ID.validate_python(document.get("family"))
    except ValidationError:
        raise ParserConfigError(ParserConfigErrorCode.INVALID_CONFIG, path) from None

    registered = ConfigValidators.defaults() if validators is None else validators
    model = registered.get(family)
    if model is None:
        raise ParserConfigError(ParserConfigErrorCode.UNKNOWN_CONFIG_FAMILY, path)
    try:
        config = model.model_validate(document)
    except ValidationError:
        raise ParserConfigError(ParserConfigErrorCode.INVALID_CONFIG, path) from None
    if config.family != family:
        raise ParserConfigError(ParserConfigErrorCode.INVALID_CONFIG, path)

    reference = ParserConfigReference(
        config_id=config.config_id,
        version=config.version,
        sha256=sha256(raw).hexdigest(),
    )
    try:
        return LoadedParserConfig(config, reference)
    except ValueError:
        raise ParserConfigError(ParserConfigErrorCode.INVALID_CONFIG, path) from None
