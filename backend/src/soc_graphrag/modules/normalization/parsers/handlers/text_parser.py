from time import monotonic

import regex
from pydantic import JsonValue

from ..config_models import ParserConfig, TextParserConfig, TextRule
from ..models import ParseErrorCode, ParserFailure, ParserOutput, ParsingEvidence

MAX_TEXT_CHARS = 16_384
MATCH_BUDGET_SECONDS = 0.100
_MIN_INTEGER = -(2**63)
_MAX_INTEGER = 2**63 - 1


def _capture_integer(text: str) -> int:
    digits = text[1:] if text.startswith(("+", "-")) else text
    if not (1 <= len(digits) <= 19 and digits.isascii() and digits.isdecimal()):
        raise ValueError("Capture is not a bounded decimal integer")
    value = int(text)
    if not _MIN_INTEGER <= value <= _MAX_INTEGER:
        raise ValueError("Capture is outside the signed 64-bit range")
    return value


def _extract(
    rule: TextRule, match: regex.Match[str], config: TextParserConfig
) -> ParserOutput | ParserFailure:
    captures = match.groupdict()
    if any(captures[group] is None for group in rule.required_groups):
        return ParserFailure(ParseErrorCode.INVALID_RECORD_STRUCTURE)

    data: dict[str, JsonValue] = {}
    field_refs: list[str] = []
    for capture in rule.captures:
        value = captures[capture.group]
        if value is None:
            continue
        field_refs.append(capture.group)
        if capture.value_type == "integer":
            try:
                data[capture.output_field] = _capture_integer(value)
            except ValueError:
                return ParserFailure(ParseErrorCode.INVALID_CAPTURE_VALUE)
        else:
            data[capture.output_field] = value
    for constant in rule.constants:
        data[constant.output_field] = constant.value

    event_type = rule.original_event_type
    return ParserOutput(
        data,
        kind=config.record_kind,
        original_event_type=event_type,
        evidence=ParsingEvidence(
            matched_rules=(rule.rule_id,),
            original_event_type_rule=rule.rule_id if event_type is not None else None,
            field_refs=tuple(field_refs),
        ),
    )


class TextParser:
    def parse(
        self, payload: dict[str, JsonValue] | str, *, config: ParserConfig | None
    ) -> ParserOutput | ParserFailure:
        if not isinstance(config, TextParserConfig):
            raise TypeError("Text parser requires a text config")
        if not isinstance(payload, str):
            return ParserFailure(ParseErrorCode.INVALID_RECORD_STRUCTURE)
        if len(payload) > MAX_TEXT_CHARS:
            return ParserFailure(ParseErrorCode.TEXT_TOO_LARGE)

        deadline = monotonic() + MATCH_BUDGET_SECONDS
        selected: tuple[TextRule, regex.Match[str]] | None = None
        for rule in config.rules:
            remaining = deadline - monotonic()
            if remaining <= 0:
                return ParserFailure(ParseErrorCode.PARSE_TIMEOUT)
            try:
                match = rule.compiled_pattern.fullmatch(payload, timeout=remaining)
            except TimeoutError:
                return ParserFailure(ParseErrorCode.PARSE_TIMEOUT)
            if monotonic() >= deadline:
                return ParserFailure(ParseErrorCode.PARSE_TIMEOUT)
            if match is not None:
                if selected is not None:
                    return ParserFailure(ParseErrorCode.AMBIGUOUS_PARSE_RULE)
                selected = rule, match

        if selected is None:
            return ParserFailure(ParseErrorCode.UNSUPPORTED_RECORD_TYPE)
        return _extract(*selected, config)
