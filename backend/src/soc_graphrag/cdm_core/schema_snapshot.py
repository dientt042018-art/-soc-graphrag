"""Load and pin the SOC compiled schema for a normalization snapshot."""

from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

from .resources import (
    SCHEMA_COMPILE_VERSION,
    SCHEMA_PATH,
    SCHEMA_SHA256,
    SCHEMA_VERSION,
)
from .schema_registry import SchemaRegistry


class SchemaResourceError(RuntimeError):
    """The pinned SOC compiled schema cannot be used."""


@dataclass(frozen=True, slots=True)
class SchemaSnapshot:
    registry: SchemaRegistry
    path: Path
    sha256: str
    version: str
    compile_version: int


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def load_schema(path: Path = SCHEMA_PATH) -> SchemaSnapshot:
    try:
        digest = _sha256(path)
        if digest != SCHEMA_SHA256:
            raise SchemaResourceError(f"Unexpected SHA-256 for compiled schema: {path}")
        registry = SchemaRegistry(path)
        if _sha256(path) != digest:
            raise SchemaResourceError(
                f"Compiled schema changed during initialization: {path}"
            )
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SchemaResourceError(
            f"Unable to load the compiled OCSF schema: {path}"
        ) from error
    return SchemaSnapshot(
        registry, path, digest, SCHEMA_VERSION, SCHEMA_COMPILE_VERSION
    )
