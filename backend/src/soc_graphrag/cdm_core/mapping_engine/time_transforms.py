"""P0 timestamps with explicit offsets or preloaded IANA timezone rules."""

import re
from datetime import UTC, datetime, timedelta, timezone

from .transform_runtime_types import TransformResult, TransformStatus
from .transforms import INT64_MAX, INT64_MIN

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MONTHS = {
    name: number
    for number, name in enumerate(
        (
            "Jan",
            "Feb",
            "Mar",
            "Apr",
            "May",
            "Jun",
            "Jul",
            "Aug",
            "Sep",
            "Oct",
            "Nov",
            "Dec",
        ),
        1,
    )
}
_OFFSET = re.compile(r"([+-])([0-9]{2}):?([0-9]{2})")
_ISO = re.compile(
    r"(?P<local>[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?)"
    r"(?P<offset>Z|[+-][0-9]{2}:?[0-9]{2})"
)
_SYSLOG = re.compile(
    r"(?P<month>[A-Z][a-z]{2}) {1,2}(?P<day>[0-9]{1,2}) "
    r"(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2}):(?P<second>[0-9]{2})"
)
_APACHE = re.compile(
    r"(?P<day>[0-9]{2})/(?P<month>[A-Z][a-z]{2})/(?P<year>[0-9]{4}):"
    r"(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2}):(?P<second>[0-9]{2}) (?P<offset>[+-][0-9]{4})"
)


def _offset(text):
    if text == "Z":
        return UTC
    match = _OFFSET.fullmatch(text) if type(text) is str else None
    if match is None:
        raise ValueError("Expected a UTC offset")
    sign, hours, minutes = match.groups()
    hours, minutes = int(hours), int(minutes)
    if hours > 23 or minutes > 59:
        raise ValueError("UTC offset is out of range")
    seconds = (hours * 60 + minutes) * 60
    return timezone(timedelta(seconds=-seconds if sign == "-" else seconds))


def _milliseconds(instant):
    delta = instant.astimezone(UTC) - _EPOCH
    return (delta.days * 86400 + delta.seconds) * 1000 + delta.microseconds // 1000


def _invalid_timestamp(slot):
    return TransformResult.failure(
        TransformStatus.INVALID,
        "INVALID_TIMESTAMP",
        "Timestamp or UTC offset has invalid syntax or range",
        slot,
    )


def _bounded_ms(value, params, slot):
    if not params.get("min_ms", INT64_MIN) <= value <= params.get("max_ms", INT64_MAX):
        return TransformResult.failure(
            TransformStatus.INVALID,
            "TIMESTAMP_RANGE",
            "Epoch milliseconds are outside the permitted range",
            slot,
        )
    return TransformResult.success(value)


def iso_to_epoch_ms(inputs, params, context):
    slot = inputs[0]
    match = _ISO.fullmatch(slot.value)
    if match is not None:
        try:
            instant = datetime.fromisoformat(match["local"]).replace(
                tzinfo=_offset(match["offset"])
            )
            return TransformResult.success(_milliseconds(instant))
        except (ValueError, OverflowError):
            pass
    return _invalid_timestamp(slot)


def unix_seconds_to_ms(inputs, params, context):
    slot = inputs[0]
    return _bounded_ms(slot.value * 1000, params, slot)


def unix_decimal_seconds_to_ms(inputs, params, context):
    slot = inputs[0]
    match = re.fullmatch(r"([+-]?)([0-9]+)(?:\.([0-9]+))?", slot.value)
    if match is None:
        return _invalid_timestamp(slot)
    sign, whole, fraction = match.groups()
    whole = whole.lstrip("0") or "0"
    if len(whole) > 16:
        return _bounded_ms(INT64_MIN - 1 if sign == "-" else INT64_MAX + 1, params, slot)
    fraction = fraction or ""
    value = int(whole) * 1000 + int((fraction + "000")[:3])
    if sign == "-":
        value = -value - int(any(ch != "0" for ch in fraction[3:]))
    return _bounded_ms(value, params, slot)


def unix_ms_validate(inputs, params, context):
    slot = inputs[0]
    return _bounded_ms(slot.value, params, slot)


def _text_datetime(match, year):
    month = _MONTHS.get(match["month"])
    if month is None:
        raise ValueError("Invalid English month abbreviation")
    return datetime(
        year,
        month,
        int(match["day"]),
        int(match["hour"]),
        int(match["minute"]),
        int(match["second"]),
    )


def apache_to_epoch_ms(inputs, params, context):
    slot = inputs[0]
    text = slot.value
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    match = _APACHE.fullmatch(text)
    if match is not None:
        try:
            instant = _text_datetime(match, int(match["year"])).replace(
                tzinfo=_offset(match["offset"])
            )
            return TransformResult.success(_milliseconds(instant))
        except (ValueError, OverflowError):
            pass
    return _invalid_timestamp(slot)


def _time_evidence(values):
    year, fold = values.get("year"), values.get("fold")
    zone_key, offset = values.get("iana_zone"), values.get("utc_offset")
    if year is not None and (type(year) is not int or not 1 <= year <= 9999):
        raise ValueError("Invalid year")
    if fold is not None and (type(fold) is not int or fold not in (0, 1)):
        raise ValueError("Invalid fold")
    if zone_key is not None and (
        type(zone_key) is not str or not zone_key or zone_key.isspace()
    ):
        raise ValueError("Invalid IANA zone key")
    return year, fold, zone_key, _offset(offset) if offset is not None else None


def _conflicting_evidence(supplied, trusted):
    _, _, supplied_zone, supplied_offset = supplied
    _, _, trusted_zone, trusted_offset = trusted
    return (
        any(zone is not None for zone in (supplied_zone, trusted_zone))
        and any(offset is not None for offset in (supplied_offset, trusted_offset))
    ) or any(
        left is not None and right is not None and left != right
        for left, right in zip(supplied, trusted)
    )


def _local_to_utc(local, zone, fold, slot):
    candidates = {}
    for choice in (0, 1):
        utc = local.replace(tzinfo=zone, fold=choice).astimezone(UTC)
        if utc.astimezone(zone).replace(tzinfo=None) == local:
            candidates[choice] = utc
    if not candidates or (fold is not None and fold not in candidates):
        return TransformResult.failure(
            TransformStatus.INVALID,
            "NONEXISTENT_LOCAL_TIME",
            "Local time or fold is invalid in this zone",
            slot,
        )
    if fold is None and len(set(candidates.values())) > 1:
        return TransformResult.failure(
            TransformStatus.CONFLICT,
            "AMBIGUOUS_LOCAL_TIME",
            "Local time repeats and requires a trusted fold",
            slot,
        )
    instant = candidates[fold] if fold is not None else next(iter(candidates.values()))
    return TransformResult.success(_milliseconds(instant))


def syslog_to_epoch_ms(inputs, params, context):
    timestamp, evidence = inputs
    match = _SYSLOG.fullmatch(timestamp.value)
    if match is None:
        return _invalid_timestamp(timestamp)
    try:
        supplied = _time_evidence(evidence.value)
        trusted = _time_evidence(context.trusted_time_context or {})
    except ValueError:
        return TransformResult.failure(
            TransformStatus.INVALID,
            "INVALID_TIME_CONTEXT",
            "Time context has an invalid year, offset, zone, or fold",
            evidence,
        )
    year, fold, zone_key, offset = supplied
    if _conflicting_evidence(supplied, trusted):
        return TransformResult.failure(
            TransformStatus.CONFLICT,
            "TIME_CONTEXT_CONFLICT",
            "Supplied time evidence is contradictory",
            evidence,
        )
    if year is None or (offset is None and zone_key is None):
        return TransformResult.failure(
            TransformStatus.MISSING,
            "TIME_CONTEXT_MISSING",
            "Trusted year and offset or IANA zone are required",
            evidence,
        )
    try:
        local = _text_datetime(match, year)
        if offset is not None:
            return TransformResult.success(_milliseconds(local.replace(tzinfo=offset)))
        zone = context.time_zones.get(zone_key)
        if zone is None:
            return TransformResult.failure(
                TransformStatus.INVALID,
                "IANA_ZONE_UNAVAILABLE",
                "Requested IANA zone is not loaded in the context",
                evidence,
            )
        return _local_to_utc(local, zone, fold, timestamp)
    except (ValueError, OverflowError):
        return _invalid_timestamp(timestamp)
