"""Parse the JSON wire format emitted by OCSF Toolkit v0.9.0."""

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite


class SchemaValidationStatus(StrEnum):
    NOT_RUN = "NOT_RUN"
    VALID = "VALID"
    VALID_WITH_WARNINGS = "VALID_WITH_WARNINGS"
    INVALID = "INVALID"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class ToolkitFinding:
    code: str
    severity: str | None
    target_path: str | None
    message: str


class ReportError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("Nonfinite JSON constant")


def _finite_number(text: str) -> float:
    value = float(text)
    if not isfinite(value):
        raise ValueError("Number is outside JSON float range")
    return value


def read_json_object(data: bytes) -> dict:
    try:
        obj = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
            parse_float=_finite_number,
        )
    except (ValueError, RecursionError) as error:
        raise ReportError(
            "MALFORMED_JSON", "Expected complete UTF-8 JSON with unique keys"
        ) from error
    if not isinstance(obj, dict):
        raise ReportError("INVALID_JSON_OBJECT", "Expected a JSON object")
    return obj


_CODE = re.compile(r"[a-z][a-z0-9_]{0,127}")
_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\[\]*-]{0,254}")
_REASONS = {
    "validation_attribute_required_missing": "A required OCSF attribute is missing.",
    "validation_attribute_recommended_missing": "A recommended OCSF attribute is missing.",
    "validation_attribute_enum_value_unknown": "An OCSF enum value is undefined.",
    "validation_attribute_wrong_type": "An OCSF attribute has the wrong type.",
    "validation_attribute_unknown": "An attribute is absent from the active schema.",
    "validation_constraint_failed": "An OCSF constraint failed.",
    "validation_class_deprecated": "The OCSF class is deprecated.",
}


def _finding(item, *, validation: bool) -> ToolkitFinding:
    if not isinstance(item, dict):
        raise ReportError("REPORT_SCHEMA", "A Toolkit finding must be an object")
    code, message = item.get("code"), item.get("message")
    details = item.get("details", {})
    severity = item.get("level") if validation else None
    prefix = "validation_" if validation else "issue_"
    if (
        not isinstance(code, str)
        or not _CODE.fullmatch(code)
        or not code.startswith(prefix)
        or not isinstance(message, str)
        or not message
        or not isinstance(details, dict)
        or (validation and severity not in ("warning", "error"))
        or (not validation and not isinstance(item.get("source"), str))
    ):
        raise ReportError(
            "REPORT_SCHEMA", "A Toolkit finding is missing required fields"
        )
    path = details.get("attribute_path", details.get("attribute"))
    safe_path = path if isinstance(path, str) and _PATH.fullmatch(path) else None
    # Toolkit messages and details can reflect input. The original lives in the report evidence.
    safe_message = _REASONS.get(
        code,
        "Toolkit reported a validation finding."
        if validation
        else "Toolkit reported a processing issue.",
    )
    return ToolkitFinding(code, severity, safe_path, safe_message)


def _findings(items, *, validation: bool) -> tuple[ToolkitFinding, ...]:
    if not isinstance(items, list):
        raise ReportError("REPORT_SCHEMA", "Toolkit findings must be a list")
    return tuple(_finding(item, validation=validation) for item in items)


@dataclass(frozen=True, slots=True)
class ParsedReport:
    event_source: str
    event_destination: str | None
    findings: tuple[ToolkitFinding, ...]
    issues: tuple[ToolkitFinding, ...]
    observables_added: int | None = None

    @property
    def validation_status(self) -> SchemaValidationStatus:
        if any(finding.severity == "error" for finding in self.findings):
            return SchemaValidationStatus.INVALID
        if self.findings:
            return SchemaValidationStatus.VALID_WITH_WARNINGS
        return SchemaValidationStatus.VALID


def parse_report(data: bytes, *, enrichment: bool = False) -> ParsedReport:
    document = read_json_object(data)
    if (
        type(document.get("report_version")) is not int
        or document["report_version"] != 1
    ):
        raise ReportError("REPORT_VERSION", "Unsupported Toolkit report version")
    section = "enrichment" if enrichment else "validation"
    keys = {"report_version", "event_source", section, "issues"}
    if enrichment:
        keys.add("event_destination")
    event_source = document.get("event_source")
    content = document.get(section)
    if (
        document.keys() - keys
        or not isinstance(event_source, str)
        or not event_source
        or not isinstance(content, dict)
    ):
        raise ReportError("REPORT_SCHEMA", "Unexpected Toolkit report structure")
    issues = _findings(document.get("issues", []), validation=False)
    if not enrichment:
        if content.keys() - {"findings"}:
            raise ReportError(
                "REPORT_SCHEMA", "Unknown Toolkit validation section fields"
            )
        return ParsedReport(
            event_source,
            None,
            _findings(content.get("findings", []), validation=True),
            issues,
        )

    destination = document.get("event_destination")
    count = content.get("observables_added")
    siblings = content.get("enum_siblings_added")
    if (
        not isinstance(destination, str)
        or not destination
        or content.keys() != {"observables_added", "enum_siblings_added"}
        or type(count) is not int
        or count < 0
        or type(siblings) is not int
        or siblings != 0
    ):
        raise ReportError("REPORT_SCHEMA", "Invalid observables-only enrichment report")
    return ParsedReport(event_source, destination, (), issues, count)
