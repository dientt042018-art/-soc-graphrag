import json
import math

from pydantic import JsonValue

from soc_graphrag.modules.raw_ingestion.models import RawRecord

from ..models import (
    DecodedPayload,
    DecodeErrorCode,
    DecodeResult,
    DecodeStatus,
    DecodeWarning,
    PayloadKind,
)

MAX_JSON_DEPTH = 64
MAX_JSON_INTEGER_DIGITS = 4_300


class _InvalidJsonPayload(Exception):
    def __init__(self, code: DecodeErrorCode) -> None:
        self.code = code
        super().__init__(code.value)


def _check_json_depth(text: str) -> None:
    """Bound nesting before parsing, ignoring structural characters inside strings."""
    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise _InvalidJsonPayload(DecodeErrorCode.JSON_LIMIT_EXCEEDED)
        elif char in "]}":
            depth -= 1


def _unique_object(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    obj: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in obj:
            raise _InvalidJsonPayload(DecodeErrorCode.DUPLICATE_JSON_KEY)
        obj[key] = value
    return obj


def _reject_constant(_token: str) -> float:
    raise _InvalidJsonPayload(DecodeErrorCode.INVALID_JSON)


def _parse_float(token: str) -> float:
    number = float(token)
    if not math.isfinite(number):
        raise _InvalidJsonPayload(DecodeErrorCode.JSON_LIMIT_EXCEEDED)
    return number


def _parse_integer(token: str) -> int:
    if len(token.lstrip("-")) > MAX_JSON_INTEGER_DIGITS:
        raise _InvalidJsonPayload(DecodeErrorCode.JSON_LIMIT_EXCEEDED)
    try:
        return int(token)
    except ValueError:
        # json.loads supplies a valid integer token. The interpreter can enforce a lower limit.
        raise _InvalidJsonPayload(DecodeErrorCode.JSON_LIMIT_EXCEEDED) from None


def _validate_unicode(document: JsonValue) -> None:
    # The JSON parser accepts lone surrogates in escapes even after strict UTF-8 decoding.
    pending = [document]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            value.encode("utf-8")
        elif isinstance(value, dict):
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)


class JsonDecoder:
    """Decode a UTF-8 JSON object with the P0 syntax and resource limits."""

    def decode(self, record: RawRecord, text: str) -> DecodeResult:
        has_bom = text.startswith("\ufeff")
        if has_bom:
            text = text[1:]

        try:
            _check_json_depth(text)
            document = json.loads(
                text,
                object_pairs_hook=_unique_object,
                parse_constant=_reject_constant,
                parse_float=_parse_float,
                parse_int=_parse_integer,
            )
            _validate_unicode(document)
        except _InvalidJsonPayload as error:
            return DecodeResult(record, DecodeStatus.REJECTED, error_code=error.code)
        except (json.JSONDecodeError, UnicodeEncodeError):
            return DecodeResult(
                record, DecodeStatus.REJECTED, error_code=DecodeErrorCode.INVALID_JSON
            )
        except RecursionError:
            return DecodeResult(
                record,
                DecodeStatus.REJECTED,
                error_code=DecodeErrorCode.JSON_LIMIT_EXCEEDED,
            )

        if not isinstance(document, dict):
            return DecodeResult(
                record,
                DecodeStatus.UNSUPPORTED,
                error_code=DecodeErrorCode.UNSUPPORTED_JSON_ROOT,
            )
        return DecodeResult(
            record,
            DecodeStatus.DECODED,
            payload=DecodedPayload(PayloadKind.JSON_OBJECT, document),
            warnings=(DecodeWarning.UTF8_BOM_REMOVED,) if has_bom else (),
        )
