"""Parse and resolve source references without coercion or implicit iteration."""

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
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
        if not separator or namespace not in {"record", "context", "item", "provenance"}:
            raise ValueError(f"Invalid source reference {text!r}")
        if namespace == "item" and not allow_item:
            raise ValueError("item# is only available within array fields")
        if namespace == "provenance" and pointer != "/record_uid":
            raise ValueError("Only provenance#/record_uid is available")
        if (pointer and not pointer.startswith("/")) or _BAD_ESCAPE.search(pointer):
            raise ValueError(f"Invalid JSON Pointer in source reference {text!r}")
        parts = pointer[1:].split("/") if pointer else []
        return cls(
            text,
            namespace,
            tuple(part.replace("~1", "/").replace("~0", "~") for part in parts),
        )

    def resolve(
        self,
        record: dict,
        context: dict,
        *,
        item: Any = _UNSET,
        provenance: dict | None = None,
    ) -> ReferenceResult:
        value = {
            "record": record,
            "context": context,
            "item": item,
            "provenance": provenance or {},
        }[self.namespace]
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


def raw_record_uid(raw_refs, environment_id: str, source_id: str) -> str | None:
    """Stable ID for a single scoped raw reference; never use run IDs or payload fields."""
    if len(raw_refs) != 1 or not isinstance(raw_refs[0], dict):
        return None
    ref = raw_refs[0]
    if (
        ref.get("kind") != "cdm.raw.record.v1"
        or ref.get("environment_id") != environment_id
        or ref.get("source_id") != source_id
    ):
        return None
    record_id, digest, pointer = (
        ref.get(key) for key in ("raw_record_id", "sha256", "adaptation_pointer")
    )
    if (
        not isinstance(record_id, str)
        or not record_id.strip()
        or not isinstance(digest, str)
        or re.fullmatch(r"[0-9a-fA-F]{64}", digest) is None
        or not isinstance(pointer, str)
    ):
        return None
    identity = json.dumps(
        ["cdm.raw.record.v1", environment_id, source_id, record_id, digest.lower(), pointer],
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return "soc:raw:" + sha256(identity.encode("utf-8")).hexdigest()
