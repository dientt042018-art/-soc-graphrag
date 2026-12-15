"""Bind trusted Python implementations to the existing transform catalog."""

from collections.abc import Callable
from dataclasses import dataclass
from inspect import signature

from pydantic import JsonValue

from . import time_transforms, transforms
from .transform_catalog import TRANSFORM_CATALOG, TransformMetadata
from .transform_runtime_types import TransformContext, TransformInput, TransformResult

type TransformCallable = Callable[
    [tuple[TransformInput, ...], dict[str, JsonValue], TransformContext],
    TransformResult,
]

_P0_REVISION = "0.1.0"
_P0_IMPLEMENTATIONS = (
    transforms.identity,
    transforms.to_integer,
    transforms.to_string,
    transforms.to_boolean,
    transforms.normalize_ip,
    transforms.validate_port,
    transforms.normalize_mac,
    time_transforms.iso_to_epoch_ms,
    time_transforms.unix_seconds_to_ms,
    time_transforms.unix_decimal_seconds_to_ms,
    time_transforms.unix_ms_validate,
    transforms.http_target_path,
    transforms.http_target_query,
    time_transforms.syslog_to_epoch_ms,
    time_transforms.apache_to_epoch_ms,
    transforms.enum_lookup,
    transforms.sentinel_to_missing,
    transforms.sum_integers,
    transforms.coalesce,
)


@dataclass(frozen=True, slots=True)
class RegisteredTransform:
    name: str
    metadata: TransformMetadata
    implementation: TransformCallable


class TransformRegistry:
    def __init__(self):
        self._entries: dict[str, RegisteredTransform] = {}

    @classmethod
    def p0(cls):
        registry = cls()
        for implementation in _P0_IMPLEMENTATIONS:
            registry.register(
                implementation.__name__, implementation, revision=_P0_REVISION
            )
        registry.require_complete()
        return registry

    def register(
        self, name: str, implementation: TransformCallable, *, revision: str
    ) -> None:
        metadata = TRANSFORM_CATALOG[name]
        if name in self._entries:
            raise ValueError(f"Transform {name!r} is already registered")
        if revision != metadata.version:
            raise ValueError(
                f"Runtime revision for {name!r} must match catalog revision {metadata.version!r}"
            )
        try:
            signature(implementation).bind((), {}, TransformContext())
        except (TypeError, ValueError) as error:
            raise TypeError(
                "Transform implementation must accept inputs, params, and context"
            ) from error
        self._entries[name] = RegisteredTransform(name, metadata, implementation)

    def lookup(self, name: str) -> RegisteredTransform:
        return self._entries[name]

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._entries))

    def require_complete(self) -> None:
        missing = TRANSFORM_CATALOG.keys() - self._entries.keys()
        if missing:
            raise ValueError(f"Missing runtime implementations for {sorted(missing)}")
