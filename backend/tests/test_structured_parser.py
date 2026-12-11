from copy import deepcopy

import pytest
from test_parser_config import structured, text_config, write_config
from test_parser_foundation import adapted_result, assert_failure

from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
    load_parser_config,
)
from soc_graphrag.modules.normalization.parsers.config_models import (
    StructuredParserConfig,
)
from soc_graphrag.modules.normalization.parsers.handlers.structured_parser import (
    StructuredParser,
)
from soc_graphrag.modules.normalization.parsers.models import (
    ParseErrorCode,
    ParserFailure,
    ParseStatus,
    RecordKind,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry


def config(*, required=(), equals=(), event_type=None, rule_id="fixture.rules"):
    return StructuredParserConfig.model_validate(
        structured(
            record_kind="logical_event",
            rules={
                "rule_id": rule_id,
                "required_paths": [
                    {"pointer": path, "value_type": kind} for path, kind in required
                ],
                "equals": [{"pointer": path, "value": value} for path, value in equals],
                "original_event_type": event_type,
            },
        )
    )


@pytest.mark.parametrize(
    ("type_name", "value"),
    [
        ("object", {}),
        ("array", []),
        ("string", ""),
        ("integer", 0),
        ("boolean", False),
        ("null", None),
        ("number", 1),
        ("number", 1.25),
    ],
)
def test_strict_types_and_preservation_of_nested_shape(type_name, value):
    document = {"wrapper": [{"other/key": value}], "preserve": {"fields": [1, None]}}
    pointer = "/wrapper/0/other~1key"
    output = StructuredParser().parse(
        document, config=config(required=[(pointer, type_name)])
    )
    assert output.data == document
    assert output.kind is RecordKind.LOGICAL_EVENT
    assert output.original_event_type is None
    assert output.evidence.matched_rules == ("fixture.rules",)
    assert output.evidence.field_refs == (pointer,)


@pytest.mark.parametrize(
    ("required", "payload"),
    [
        (("/a", "null"), {}),
        (("/a", "integer"), {"a": True}),
        (("/a", "integer"), {"a": 1.0}),
        (("/a", "number"), {"a": False}),
        (("/a", "object"), {"a": []}),
        (("/a", "array"), {"a": {}}),
        (("/a/01", "string"), {"a": ["a", "b"]}),
    ],
)
def test_required_pointer_and_type_failures(required, payload):
    result = StructuredParser().parse(payload, config=config(required=[required]))
    assert result == ParserFailure(ParseErrorCode.INVALID_RECORD_STRUCTURE)


@pytest.mark.parametrize(
    ("expected", "payload"),
    [
        (None, {}),
        (1, {"value": True}),
        (True, {"value": 1}),
        (1.0, {"value": 1}),
        ("x", {"value": "X"}),
        (2, {"value": [2]}),
    ],
)
def test_equality_rejects_false_matches(expected, payload):
    output = StructuredParser().parse(
        payload, config=config(equals=[("/value", expected)])
    )
    assert output == ParserFailure(ParseErrorCode.UNSUPPORTED_RECORD_TYPE)


def test_conditions_are_and_and_only_a_match_establishes_event_type():
    parser = StructuredParser()
    settings = config(
        required=[("", "object"), ("/value", "null")],
        equals=[("/value", None), ("/kind", "observed")],
        event_type="fixture-event",
    )
    payload = {"value": None, "kind": "observed", "outside": [False, 0]}
    output = parser.parse(payload, config=settings)
    assert output.data == payload
    assert output.original_event_type == "fixture-event"
    assert output.evidence.original_event_type_rule == "fixture.rules"
    assert output.evidence.field_refs == ("", "/value", "/kind")
    assert parser.parse(
        {"value": None, "kind": "wrong"}, config=settings
    ) == ParserFailure(ParseErrorCode.UNSUPPORTED_RECORD_TYPE)
    assert parser.parse({"kind": "observed"}, config=settings) == ParserFailure(
        ParseErrorCode.INVALID_RECORD_STRUCTURE
    )


def test_same_handler_uses_multiple_fixture_configs():
    parser = StructuredParser()
    first = config(equals=[("/kind", "one")], event_type="first", rule_id="fixture.one")
    second = config(
        equals=[("/kind", "two")], event_type="second", rule_id="fixture.two"
    )
    assert parser.parse({"kind": "one"}, config=first).original_event_type == "first"
    assert parser.parse({"kind": "two"}, config=second).original_event_type == "second"
    assert parser.parse({"kind": "one"}, config=second) == ParserFailure(
        ParseErrorCode.UNSUPPORTED_RECORD_TYPE
    )


def test_default_registry_preserves_provenance_and_dispatches_config(tmp_path):
    adapted = adapted_result(tmp_path, config_id="fixture.structured")
    profiles = ProfileRegistry.from_directory(tmp_path)
    configs = tmp_path / "configs"
    configs.mkdir()
    loaded = load_parser_config(
        write_config(
            configs,
            structured(
                rules={
                    "rule_id": "fixture.nested",
                    "required_paths": [
                        {"pointer": "/nested/items/0", "value_type": "integer"}
                    ],
                }
            ),
        )
    )
    registry = ParserRegistry.defaults()
    service = ParserService(registry, ParserConfigRegistry([loaded]))
    before = deepcopy(adapted.adapted_record.payload)
    assert service.preflight(profiles) == ()

    outcome = service.parse(adapted)
    assert outcome.status is ParseStatus.PARSED
    assert outcome == service.parse(adapted)
    parsed = outcome.parsed_record
    assert parsed.data == before
    assert parsed.parser_reference is registry.get("structured").reference
    assert parsed.parser_config_reference is loaded.reference
    assert parsed.adapted is adapted.adapted_record
    assert parsed.raw_record is adapted.adapted_record.raw_record
    assert parsed.profile_reference is adapted.adapted_record.profile_reference
    assert parsed.provenance.payload_pointer == "/wrapper"
    assert parsed.issues == adapted.adapted_record.issues
    assert parsed.producer_candidate == adapted.adapted_record.producer_candidate
    parsed.data["nested"]["items"].append(2)
    assert adapted.adapted_record.payload == before


def test_default_parser_needs_config_in_both_parse_and_preflight(tmp_path):
    adaptation = adapted_result(tmp_path)
    service = ParserService(ParserRegistry.defaults())
    assert_failure(
        service.parse(adaptation),
        ParseStatus.CONFIGURATION_ERROR,
        ParseErrorCode.PARSER_CONFIG_NOT_FOUND,
    )
    issues = service.preflight(ProfileRegistry.from_directory(tmp_path))
    assert [
        (issue.family, issue.parser_config_id, issue.error_code) for issue in issues
    ] == [("structured", None, ParseErrorCode.PARSER_CONFIG_NOT_FOUND)]


def test_preflight_and_parse_reject_config_for_wrong_family(tmp_path):
    adaptation = adapted_result(tmp_path, config_id="fixture.structured")
    profiles = ProfileRegistry.from_directory(tmp_path)
    text = load_parser_config(
        write_config(
            tmp_path, text_config(config_id="fixture.structured"), "config.json"
        )
    )
    service = ParserService(ParserRegistry.defaults(), ParserConfigRegistry([text]))
    assert_failure(
        service.parse(adaptation),
        ParseStatus.CONFIGURATION_ERROR,
        ParseErrorCode.PARSER_CONFIG_FAMILY_MISMATCH,
    )
    assert [issue.error_code for issue in service.preflight(profiles)] == [
        ParseErrorCode.PARSER_CONFIG_FAMILY_MISMATCH
    ]
