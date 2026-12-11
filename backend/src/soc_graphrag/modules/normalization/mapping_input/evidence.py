import re
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from soc_graphrag.cdm_core.contracts import (
    InputEvidenceIssue,
    TimeEvidence,
    TrustedTimeContext,
)

from ..decoder.models import DecodeWarning
from ..parsers.models import ParsedRecord
from ..source_adapter.json_pointer import resolve_pointer
from .models import EvidenceScope, TemporalAttestation

_MONTHS = {
    name: index
    for index, name in enumerate(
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
_SYSLOG = re.compile(
    r"([A-Z][a-z]{2}) {1,2}([0-9]{1,2}) ([0-9]{2}):([0-9]{2}):([0-9]{2})"
)
_OFFSET = re.compile(r"([+-])([0-9]{2}):?([0-9]{2})")
_ISO_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
    r"(?P<offset>Z|[+-][0-9]{2}:?[0-9]{2})"
)


class InvalidTimeEvidence(ValueError):
    pass


class TimeEvidenceConflict(ValueError):
    pass


def scope_matches(scope: EvidenceScope, record: ParsedRecord) -> bool:
    raw = record.raw_record
    source = raw.source
    return (
        scope.environment_id == source.environment_id
        and scope.source_id == source.source_id
        and scope.raw_record_id == raw.raw_record_id
        and scope.payload_sha256 == raw.payload_sha256
        and (scope.binding_id is None or scope.binding_id == source.binding_id)
        and scope.valid_from <= source.received_at < scope.valid_until
    )


def upstream_issues(
    record: ParsedRecord, raw_ref: dict[str, str]
) -> tuple[InputEvidenceIssue, ...]:
    issues = []
    for notice in record.issues:
        if isinstance(notice, DecodeWarning):
            code = notice.value
        else:
            code = "PARSER_" + re.sub(r"[^A-Z0-9_]", "_", notice.code.upper())
            if len(code) > 96:
                code = "UPSTREAM_PARSER_WARNING"
        issues.append(InputEvidenceIssue(code, "WARNING", (raw_ref,)))
    return tuple(issues)


def _fixed_offset(value: str) -> timezone:
    if value == "Z":
        return UTC
    match = _OFFSET.fullmatch(value)
    if match is None:
        raise InvalidTimeEvidence
    sign, hour, minute = match.groups()
    if int(hour) > 23 or int(minute) > 59:
        raise InvalidTimeEvidence
    delta = timedelta(hours=int(hour), minutes=int(minute))
    return timezone(delta if sign == "+" else -delta)


def _ssh_ambiguous(
    record: ParsedRecord, context: TrustedTimeContext, attestation: TemporalAttestation
) -> bool:
    stamp = record.data.get("timestamp_text")
    match = _SYSLOG.fullmatch(stamp) if isinstance(stamp, str) else None
    if (
        match is None
        or context.year is None
        or (context.utc_offset is None and context.iana_zone is None)
    ):
        raise InvalidTimeEvidence
    month, day, hour, minute, second = match.groups()
    if month not in _MONTHS:
        raise InvalidTimeEvidence
    local = datetime(
        context.year, _MONTHS[month], int(day), int(hour), int(minute), int(second)
    )
    if context.utc_offset is not None:
        _fixed_offset(context.utc_offset)
        if context.fold is not None or attestation.fold_references:
            raise InvalidTimeEvidence
        return False

    zone = ZoneInfo(context.iana_zone)
    candidates = set()
    for fold in (0, 1):
        utc = local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if utc.astimezone(zone).replace(tzinfo=None) == local:
            candidates.add(utc)
    if not candidates:
        raise TimeEvidenceConflict
    ambiguous = len(candidates) > 1
    if ambiguous and (context.fold is None or not attestation.fold_references):
        raise InvalidTimeEvidence
    if not ambiguous and (context.fold is not None or attestation.fold_references):
        raise InvalidTimeEvidence
    return ambiguous


def _snapshot_instant(value: object) -> datetime:
    match = _ISO_TIME.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise InvalidTimeEvidence
    _fixed_offset(match["offset"])
    return datetime.fromisoformat(value).astimezone(UTC)


def trusted_time(
    record: ParsedRecord,
    source_type: str,
    attestation: TemporalAttestation,
) -> TimeEvidence:
    if not scope_matches(attestation.scope, record):
        raise TimeEvidenceConflict
    try:
        context = TrustedTimeContext(
            **attestation.model_dump(
                include={
                    "year",
                    "utc_offset",
                    "iana_zone",
                    "fold",
                    "snapshot_time_iso8601",
                },
                exclude_none=True,
            )
        )
        ambiguous = False
        if source_type == "syslog_text" and context.snapshot_time_iso8601 is None:
            ambiguous = _ssh_ambiguous(record, context, attestation)
        elif (
            source_type == "gathered_facts_json"
            and context.snapshot_time_iso8601 is not None
        ):
            if (
                attestation.origin != "collection_system"
                or attestation.fold_references
                or any(
                    getattr(context, name) is not None
                    for name in ("year", "utc_offset", "iana_zone", "fold")
                )
            ):
                raise InvalidTimeEvidence
            instant = _snapshot_instant(context.snapshot_time_iso8601)
            recorded = resolve_pointer(record.data, "/date_time/iso8601")
            if isinstance(recorded, str) and _snapshot_instant(recorded) != instant:
                raise TimeEvidenceConflict
        else:
            raise InvalidTimeEvidence
    except (ValidationError, ZoneInfoNotFoundError, ValueError, OverflowError) as error:
        if isinstance(error, TimeEvidenceConflict):
            raise
        raise InvalidTimeEvidence from None

    return TimeEvidence(
        attestation.origin,
        context,
        attestation.references,
        ambiguous,
        attestation.fold_references,
    )
