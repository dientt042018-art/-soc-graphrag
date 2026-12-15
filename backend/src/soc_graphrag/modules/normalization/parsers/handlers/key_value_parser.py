"""Parse a Linux Audit PAM physical record, without changing its semantics."""

import re

from pydantic import JsonValue

from ..config_models import KeyValueParserConfig, ParserConfig
from ..models import ParseErrorCode, ParserFailure, ParserOutput, ParsingEvidence
from .text_parser import MAX_TEXT_CHARS

_HEADER = re.compile(
    r"type=(?P<type>[A-Z][A-Z0-9_]*)[ \t]+"
    r"msg=audit\((?P<timestamp>[0-9]+(?:\.[0-9]+)?):(?P<serial>[0-9]+)\):"
    r"[ \t]+"
)
_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*=")


def _pairs(text: str) -> dict[str, str]:
    """Scan key=value fields, retaining escapes and rejecting ambiguous keys."""
    out: dict[str, str] = {}
    pos = 0
    while pos < len(text):
        while pos < len(text) and text[pos] in " \t":
            pos += 1
        if pos == len(text):
            break
        match = _KEY.match(text, pos)
        if match is None:
            raise ValueError("Expected key=value")
        key = match.group()[:-1]
        if key in out:
            raise ValueError("Duplicate key")
        pos = match.end()
        if pos == len(text) or text[pos] in " \t":
            raise ValueError("Missing value")
        if text[pos] in "\"'":
            quote = text[pos]
            pos += 1
            start = pos
            while pos < len(text) and text[pos] != quote:
                pos += 2 if text[pos] == "\\" else 1
            if pos >= len(text):
                raise ValueError("Unclosed quoted value")
            value = text[start:pos]
            pos += 1
            if pos < len(text) and text[pos] not in " \t":
                raise ValueError("Missing field separator")
        else:
            start = pos
            while pos < len(text) and text[pos] not in " \t":
                pos += 1
            value = text[start:pos]
            if '"' in value or "'" in value:
                raise ValueError("Unexpected quote in unquoted value")
        out[key] = value
    return out


class KeyValueParser:
    def parse(
        self, payload: dict[str, JsonValue] | str, *, config: ParserConfig | None
    ) -> ParserOutput | ParserFailure:
        if not isinstance(config, KeyValueParserConfig):
            raise TypeError("Key-value parser requires a key-value config")
        if not isinstance(payload, str):
            return ParserFailure(ParseErrorCode.INVALID_RECORD_STRUCTURE)
        if len(payload) > MAX_TEXT_CHARS:
            return ParserFailure(ParseErrorCode.TEXT_TOO_LARGE)
        line = payload.removesuffix("\n").removesuffix("\r")
        if any(ch in line for ch in ("\r", "\n", "\x00")):
            return ParserFailure(ParseErrorCode.INVALID_RECORD_STRUCTURE)
        header = _HEADER.match(line)
        if header is None:
            return ParserFailure(ParseErrorCode.INVALID_RECORD_STRUCTURE)
        event_type = header["type"].lower()
        if event_type not in config.event_types:
            return ParserFailure(ParseErrorCode.UNSUPPORTED_RECORD_TYPE)
        try:
            fields = _pairs(line[header.end() :])
            message = _pairs(fields.pop("msg"))
            if not message:
                raise ValueError("Empty nested message")
            if {"type", "timestamp_text", "serial", "message"} & fields.keys():
                raise ValueError("Outer fields conflict with parsed header")
        except (KeyError, ValueError):
            return ParserFailure(ParseErrorCode.INVALID_RECORD_STRUCTURE)
        # Keep raw numeric tokens, unknown sentinels, UID, and account distinct.
        # Mapping will interpret timestamps, sentinel values, and event semantics.
        data: dict[str, JsonValue] = {
            "type": header["type"],
            "timestamp_text": header["timestamp"],
            "serial": header["serial"],
            **fields,
            "message": dict(message),
        }
        return ParserOutput(
            data,
            kind=config.record_kind,
            original_event_type=event_type,
            evidence=ParsingEvidence(
                matched_rules=(config.rule_id,),
                original_event_type_rule=config.rule_id,
                field_refs=(
                    "type",
                    "timestamp_text",
                    "serial",
                    *fields,
                    *(f"message.{key}" for key in message),
                ),
            ),
        )
