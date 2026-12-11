import re
from enum import Enum, auto

from pydantic import JsonValue

MAX_POINTER_CHARS = 512

_INVALID_ESCAPE = re.compile(r"~(?![01])")
_SURROGATE = re.compile(r"[\ud800-\udfff]")
_ARRAY_INDEX = re.compile(r"0|[1-9][0-9]*")


class InvalidJsonPointer(ValueError):
    pass


class InvalidArrayIndex(InvalidJsonPointer):
    pass


class PointerResult(Enum):
    MISSING = auto()


def parse_pointer(pointer: str) -> tuple[str, ...]:
    """Parse the JSON string form of a bounded RFC 6901 pointer."""
    if not pointer:
        return ()
    if (
        len(pointer) > MAX_POINTER_CHARS
        or not pointer.startswith("/")
        or _INVALID_ESCAPE.search(pointer)
        or _SURROGATE.search(pointer)
    ):
        raise InvalidJsonPointer("Invalid JSON Pointer")
    return tuple(
        token.replace("~1", "/").replace("~0", "~") for token in pointer[1:].split("/")
    )


def resolve_pointer(document: JsonValue, pointer: str) -> JsonValue | PointerResult:
    """Return the addressed value or MISSING, which is distinct from JSON null."""
    current = document
    for token in parse_pointer(pointer):
        if isinstance(current, dict):
            if token not in current:
                return PointerResult.MISSING
            current = current[token]
        elif isinstance(current, list):
            if _ARRAY_INDEX.fullmatch(token) is None:
                raise InvalidArrayIndex("Invalid JSON Pointer array index")
            if len(token) > len(str(len(current))) or (index := int(token)) >= len(
                current
            ):
                return PointerResult.MISSING
            current = current[index]
        else:
            return PointerResult.MISSING
    return current
