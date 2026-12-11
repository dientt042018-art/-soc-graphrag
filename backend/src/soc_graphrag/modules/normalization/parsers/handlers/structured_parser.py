from pydantic import JsonValue

from ...source_adapter.json_pointer import InvalidArrayIndex, resolve_pointer
from ..config_models import JsonType, ParserConfig, StructuredParserConfig
from ..models import ParseErrorCode, ParserFailure, ParserOutput, ParsingEvidence

_JSON_TYPES = {
    JsonType.OBJECT: (dict,),
    JsonType.ARRAY: (list,),
    JsonType.STRING: (str,),
    JsonType.INTEGER: (int,),
    JsonType.NUMBER: (int, float),
    JsonType.BOOLEAN: (bool,),
    JsonType.NULL: (type(None),),
}


class StructuredParser:
    def parse(
        self, payload: dict[str, JsonValue] | str, *, config: ParserConfig | None
    ) -> ParserOutput | ParserFailure:
        if not isinstance(config, StructuredParserConfig):
            raise TypeError("Structured parser requires a structured config")
        if not isinstance(payload, dict):
            return ParserFailure(ParseErrorCode.INVALID_RECORD_STRUCTURE)

        rules = config.rules
        try:
            for rule in rules.required_paths:
                value = resolve_pointer(payload, rule.pointer)
                if type(value) not in _JSON_TYPES[rule.value_type]:
                    return ParserFailure(ParseErrorCode.INVALID_RECORD_STRUCTURE)
            for rule in rules.equals:
                value = resolve_pointer(payload, rule.pointer)
                if type(value) is not type(rule.value) or value != rule.value:
                    return ParserFailure(ParseErrorCode.UNSUPPORTED_RECORD_TYPE)
        except InvalidArrayIndex:
            return ParserFailure(ParseErrorCode.INVALID_RECORD_STRUCTURE)

        event_type = rules.original_event_type
        return ParserOutput(
            payload,
            kind=config.record_kind,
            original_event_type=event_type,
            evidence=ParsingEvidence(
                matched_rules=(rules.rule_id,),
                original_event_type_rule=rules.rule_id
                if event_type is not None
                else None,
                field_refs=tuple(
                    dict.fromkeys(
                        rule.pointer for rule in (*rules.required_paths, *rules.equals)
                    )
                ),
            ),
        )
