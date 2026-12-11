"""Parse and resolve source references without coercion or implicit iteration."""

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class ReferenceStatus(StrEnum):
    FOUND = "FOUND"
    MISSING = "MISSING"
    INVALID_CONTAINER = "INVALID_CONTAINER"


@dataclass(frozen=True, slots=True)
class ReferenceResult:
    status: ReferenceStatus
    value: Any = None
    failed_segment: int | None = None


_UNSET = object()
_BAD_ESCAPE = re.compile(r"~(?![01])")


@dataclass(frozen=True, slots=True)
class SourceReference:
    text: str
    namespace: str
    segments: tuple[str, ...]

    @classmethod
    def parse(cls, text: str, *, allow_item: bool = False):
        if not isinstance(text, str):
            raise ValueError("A source reference must be a string")
        namespace, separator, pointer = text.partition("#")
        if not separator or namespace not in {"record", "context", "item"}:
            raise ValueError(f"Invalid source reference {text!r}")
        if namespace == "item" and not allow_item:
            raise ValueError("item# is only available within array fields")
        if (pointer and not pointer.startswith("/")) or _BAD_ESCAPE.search(pointer):
            raise ValueError(f"Invalid JSON Pointer in source reference {text!r}")
        parts = pointer[1:].split("/") if pointer else []
        return cls(
            text,
            namespace,
            tuple(part.replace("~1", "/").replace("~0", "~") for part in parts),
        )

    def resolve(
        self, record: dict, context: dict, *, item: Any = _UNSET
    ) -> ReferenceResult:
        value = {"record": record, "context": context, "item": item}[self.namespace]
        if value is _UNSET:
            return ReferenceResult(ReferenceStatus.MISSING)
        for index, segment in enumerate(self.segments):
            if not isinstance(value, dict):
                return ReferenceResult(
                    ReferenceStatus.INVALID_CONTAINER, failed_segment=index
                )
            if segment not in value:
                return ReferenceResult(ReferenceStatus.MISSING, failed_segment=index)
            value = value[segment]
        return ReferenceResult(ReferenceStatus.FOUND, value)
