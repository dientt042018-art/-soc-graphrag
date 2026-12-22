import json
import re

from pydantic import ValidationError

from soc_graphrag.modules.query_understanding.models import Mode
from soc_graphrag.modules.query_understanding.service import (
    _invalid_constant,
    _strict_object,
)

from .context_builder import _GRAPH_ID, _SECRET
from .models import (
    MAX_CITATIONS,
    GeneratedResponse,
    ResponseContext,
    ValidationDiagnostic,
)

_INLINE_CITATION = re.compile(r"\bE[0-9]+\b")
_ANSWER_CITATION = re.compile(r"\[(E[0-9]+)\]")
_INLINE_HYPOTHESIS = re.compile(r"\b(?:H[0-9]{2}|hypothesis-[0-9]+)\b")


class ResponseValidationError(ValueError):
    def __init__(self, code: str, diagnostic: ValidationDiagnostic | None = None):
        super().__init__(code)
        self.diagnostic = diagnostic or ValidationDiagnostic(
            stage="citation" if "CITATION" in code else "domain", issue=code
        )


def _schema_diagnostic(exc: ValidationError) -> ValidationDiagnostic:
    error = exc.errors(include_input=False, include_url=False)[0]
    typed = error["type"]
    kind = {
        "missing": "MISSING_FIELD",
        "extra_forbidden": "UNKNOWN_FIELD",
        "literal_error": "INVALID_VALUE",
        "string_type": "WRONG_TYPE",
        "tuple_type": "WRONG_TYPE",
        "model_type": "WRONG_TYPE",
        "too_long": "TOO_MANY_ITEMS",
        "too_short": "TOO_FEW_ITEMS",
        "string_too_long": "STRING_TOO_LONG",
        "string_too_short": "STRING_TOO_SHORT",
    }.get(typed, "SCHEMA_CONSTRAINT")
    locations = {"answer", "findings", "citations", "hypothesis", "text"}
    field = (
        ".".join(
            "[]" if type(item) is int else item if item in locations else "*"
            for item in error["loc"]
        )
        or "$"
    )
    context = error.get("ctx", {})
    return ValidationDiagnostic(
        stage="schema",
        issue=kind,
        field=field,
        limit=context.get("max_length", context.get("min_length")),
        actual=context.get("actual_length"),
    )


def _validate_prose(prose: str, field: str) -> None:
    if not prose.strip():
        detail = ValidationDiagnostic(stage="domain", issue="EMPTY_TEXT", field=field)
    elif _GRAPH_ID.search(prose):
        detail = ValidationDiagnostic(
            stage="domain", issue="GRAPH_ID_DETECTED", field=field
        )
    # Ordinary layout is valid in generated prose. Collapse only these separators
    # to spaces for scanning so a credential split over lines is still detected.
    elif _SECRET.search(
        prose.replace("\r\n", " ").replace("\n", " ").replace("\t", " ")
    ):
        detail = ValidationDiagnostic(
            stage="domain", issue="SECRET_PATTERN_DETECTED", field=field
        )
    else:
        return
    raise ResponseValidationError("UNSAFE_OUTPUT", detail)


def validate_response(
    text: str, context: ResponseContext, *, max_output_bytes: int
) -> tuple[GeneratedResponse, set[str]]:
    size = len(text.encode("utf-8"))
    if size > max_output_bytes:
        raise ResponseValidationError(
            "OUTPUT_LIMIT",
            ValidationDiagnostic(
                stage="limits",
                issue="OUTPUT_BYTES",
                limit=max_output_bytes,
                actual=size,
            ),
        )
    try:
        json.loads(
            text, object_pairs_hook=_strict_object, parse_constant=_invalid_constant
        )
    except json.JSONDecodeError:
        raise ResponseValidationError(
            "INVALID_STRUCTURE",
            ValidationDiagnostic(
                stage="json",
                issue="MALFORMED_JSON",
            ),
        ) from None
    except (ValueError, RecursionError):
        raise ResponseValidationError(
            "INVALID_STRUCTURE",
            ValidationDiagnostic(
                stage="json",
                issue="JSON_POLICY_REJECTED",
            ),
        ) from None
    try:
        result = GeneratedResponse.model_validate_json(text, strict=True)
    except ValidationError as exc:
        raise ResponseValidationError(
            "INVALID_STRUCTURE", _schema_diagnostic(exc)
        ) from None
    if (context.mode is Mode.INVESTIGATION) != ("findings" in result.model_fields_set):
        raise ResponseValidationError(
            "INVALID_STRUCTURE",
            ValidationDiagnostic(
                stage="schema",
                issue="MISSING_FIELD"
                if context.mode is Mode.INVESTIGATION
                else "UNKNOWN_FIELD",
                field="findings",
            ),
        )
    allowed = {citation.code for citation in context.citations}
    hypotheses = {
        row["id"] for row in context.payload.get("hypotheses", ()) if "status" in row
    }
    answer_citations = set(_ANSWER_CITATION.findall(result.answer))
    if len(answer_citations) > MAX_CITATIONS:
        raise ResponseValidationError(
            "OUTPUT_LIMIT",
            ValidationDiagnostic(
                stage="limits",
                issue="TOO_MANY_CITATIONS",
                field="answer",
                limit=MAX_CITATIONS,
                actual=len(answer_citations),
            ),
        )
    used = answer_citations.copy()
    for finding in result.findings:
        used.update(finding.citations)
        if finding.hypothesis not in hypotheses:
            raise ResponseValidationError("UNKNOWN_HYPOTHESIS")
    if not used <= allowed:
        raise ResponseValidationError("UNKNOWN_CITATION")
    for field, prose, cited in (
        ("answer", result.answer, answer_citations),
        *(("findings.[].text", f.text, set(f.citations)) for f in result.findings),
    ):
        _validate_prose(prose, field)
        if not set(_INLINE_CITATION.findall(prose)) <= cited:
            raise ResponseValidationError("UNKNOWN_INLINE_CITATION")
        if not set(_INLINE_HYPOTHESIS.findall(prose)) <= hypotheses:
            raise ResponseValidationError("UNKNOWN_HYPOTHESIS")
    if allowed and not used:
        raise ResponseValidationError("MISSING_CITATION")
    return result, used
