"""Pure P0 scalar, network, lookup, and multi-input transformations."""

import re
from ipaddress import ip_address
from urllib.parse import urlsplit

from .conditions import same_scalar
from .transform_catalog import _boolean_token_groups
from .transform_runtime_types import InputState, TransformResult, TransformStatus

INT64_MIN = -(2**63)
INT64_MAX = 2**63 - 1
_DECIMAL = re.compile(r"[+-]?[0-9]+")
_MAC = re.compile(r"[0-9A-Fa-f]{2}([:-])[0-9A-Fa-f]{2}(?:\1[0-9A-Fa-f]{2}){4}")


def _invalid(code, message, slot=None):
    return TransformResult.failure(TransformStatus.INVALID, code, message, slot)


def identity(inputs, params, context):
    return TransformResult.success(inputs[0].value)


def to_integer(inputs, params, context):
    slot = inputs[0]
    value = slot.value
    if type(value) is str:
        if not _DECIMAL.fullmatch(value):
            return _invalid("INVALID_INTEGER", "Expected decimal integer text", slot)
        digits = value.lstrip("+-").lstrip("0") or "0"
        if len(digits) > 19:
            return _invalid(
                "INTEGER_RANGE", "Integer is outside the permitted range", slot
            )
        value = -int(digits) if value.startswith("-") else int(digits)
    if not params.get("min", INT64_MIN) <= value <= params.get("max", INT64_MAX):
        return _invalid("INTEGER_RANGE", "Integer is outside the permitted range", slot)
    return TransformResult.success(value)


def _integer_decimal_text(value: int) -> str:
    # Each formatted chunk stays below Python's interpreter-wide digit limit.
    base = 1_000_000_000
    magnitude = abs(value)
    suffix = []
    while magnitude >= base:
        magnitude, chunk = divmod(magnitude, base)
        suffix.append(f"{chunk:09d}")
    sign = "-" if value < 0 else ""
    return sign + str(magnitude) + "".join(reversed(suffix))


def to_string(inputs, params, context):
    slot = inputs[0]
    value = _integer_decimal_text(slot.value) if type(slot.value) is int else slot.value
    if params.get("non_empty") and (not value or value.isspace()):
        return _invalid("EMPTY_STRING", "Expected nonblank text", slot)
    return TransformResult.success(value)


def to_boolean(inputs, params, context):
    slot = inputs[0]
    groups = _boolean_token_groups(params)
    if groups is None:
        if type(slot.value) is bool:
            return TransformResult.success(slot.value)
    else:
        for group, result in zip(groups, (True, False)):
            if any(same_scalar(slot.value, token) for token in group):
                return TransformResult.success(result)
    return _invalid(
        "UNKNOWN_BOOLEAN_TOKEN",
        "Input is outside the declared Boolean token tables",
        slot,
    )


def normalize_ip(inputs, params, context):
    slot = inputs[0]
    if "/" not in slot.value and "%" not in slot.value:
        try:
            return TransformResult.success(ip_address(slot.value).compressed)
        except ValueError:
            pass
    return _invalid(
        "INVALID_IP", "Expected an IPv4 or IPv6 literal without scope or prefix", slot
    )


def validate_port(inputs, params, context):
    slot = inputs[0]
    minimum = 0 if params.get("allow_zero", True) else 1
    if not minimum <= slot.value <= 65535:
        return _invalid("PORT_RANGE", "Port is outside the permitted range", slot)
    return TransformResult.success(slot.value)


def normalize_mac(inputs, params, context):
    slot = inputs[0]
    if not _MAC.fullmatch(slot.value):
        return _invalid(
            "INVALID_MAC", "Expected six hex octets with a consistent separator", slot
        )
    return TransformResult.success(slot.value.lower().replace("-", ":"))


def enum_lookup(inputs, params, context):
    slot = inputs[0]
    key = _integer_decimal_text(slot.value) if type(slot.value) is int else slot.value
    table = params["table"]
    if params.get("case") == "ascii_insensitive":
        if not key.isascii():
            return _invalid("ENUM_KEY_UNKNOWN", "Expected an ASCII lookup token", slot)
        key = key.lower()
        table = {token.lower(): value for token, value in table.items()}
    if key not in table:
        return _invalid(
            "ENUM_KEY_UNKNOWN", "Input is outside the declared lookup table", slot
        )
    return TransformResult.success(table[key])


def sentinel_to_missing(inputs, params, context):
    slot = inputs[0]
    if slot.state in (InputState.MISSING, InputState.INVALID):
        return TransformResult.from_unavailable_input(slot)
    scope = params["source_scope"]
    field = scope["field"]
    top_level_ref = (
        "record#/" + field.replace("~", "~0").replace("/", "~1")
        if "#" not in field
        else field
    )
    if (
        scope["producer_type"] != context.producer_type
        or slot.source_ref not in (field, top_level_ref)
        or (
            scope.get("source_version") is not None
            and scope["source_version"] != context.source_version
        )
    ):
        return _invalid(
            "SENTINEL_SCOPE",
            "Sentinel rule does not apply to this producer, version, or field",
            slot,
        )
    if any(same_scalar(slot.value, sentinel) for sentinel in params["values"]):
        return TransformResult.failure(
            TransformStatus.MISSING,
            "SENTINEL_MISSING",
            "Declared sentinel matched",
            slot,
        )
    if slot.state is InputState.NULL:
        return TransformResult.from_unavailable_input(slot)
    return TransformResult.success(slot.value)


def sum_integers(inputs, params, context):
    minimum = params.get("min_item", INT64_MIN)
    maximum = params.get("max_item", INT64_MAX)
    for slot in inputs:
        if slot.state is InputState.INVALID:
            return TransformResult.from_unavailable_input(slot)
        if slot.state is InputState.VALUE and not minimum <= slot.value <= maximum:
            return _invalid(
                "INTEGER_RANGE", "Input integer is outside the permitted range", slot
            )
    for state in (InputState.MISSING, InputState.NULL):
        for slot in inputs:
            if slot.state is state:
                return TransformResult.from_unavailable_input(slot)
    total = sum(slot.value for slot in inputs)
    if not INT64_MIN <= total <= INT64_MAX:
        return _invalid("INTEGER_OVERFLOW", "Sum is outside signed 64-bit range")
    return TransformResult.success(total)


def _equal_json(left, right):
    if type(left) is not type(right):
        return False
    if type(left) is dict:
        return left.keys() == right.keys() and all(
            _equal_json(value, right[key]) for key, value in left.items()
        )
    if type(left) is list:
        return len(left) == len(right) and all(
            _equal_json(a, b) for a, b in zip(left, right)
        )
    return same_scalar(left, right)


def coalesce(inputs, params, context):
    skip_null = params.get("skip_null", False)
    require_equal = params.get("mode", "first_available") == "require_equal"
    selected = first_null = None
    for slot in inputs:
        if slot.state is InputState.MISSING:
            continue
        if slot.state is InputState.INVALID:
            return TransformResult.from_unavailable_input(slot)
        if slot.state is InputState.NULL and skip_null:
            if first_null is None:
                first_null = slot
            continue
        if selected is None:
            selected = slot
            if not require_equal:
                break
        elif not _equal_json(slot.value, selected.value):
            return TransformResult.failure(
                TransformStatus.CONFLICT,
                "COALESCE_CONFLICT",
                "Available inputs differ in type or value",
                slot,
            )

    selected = selected or first_null or inputs[0]
    if selected.state is InputState.VALUE:
        return TransformResult.success(selected.value, selected)
    return TransformResult.from_unavailable_input(selected)


def _request_target_component(slot, component):
    text = slot.value
    if not text or any(ord(ch) <= 32 or ord(ch) == 127 for ch in text) or "#" in text:
        return _invalid("INVALID_REQUEST_TARGET", "Invalid HTTP request target", slot)
    if text == "*":
        value = None
    elif text.startswith("/"):
        path, sep, query = text.partition("?")
        value = path if component == "path" else query if sep else None
    else:
        try:
            parsed = urlsplit(text)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
            ):
                raise ValueError("Unsupported target form")
            _ = parsed.port
        except ValueError:
            return _invalid(
                "INVALID_REQUEST_TARGET", "Unsupported or invalid HTTP request target", slot
            )
        if component == "path":
            value = parsed.path or None
        else:
            value = parsed.query if "?" in text else None
    if value is None:
        return TransformResult.failure(
            TransformStatus.MISSING, "URL_COMPONENT_MISSING",
            "Requested URL component is absent", slot,
        )
    return TransformResult.success(value)


def http_target_path(inputs, params, context):
    return _request_target_component(inputs[0], "path")


def http_target_query(inputs, params, context):
    return _request_target_component(inputs[0], "query")
