import hashlib
import json
from copy import deepcopy
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Literal

import pytest
from pydantic import ValidationError
from test_parser_foundation import adapted_result, assert_failure, register
from test_payload_decoder import raw_record
from test_source_profiles import write_profile

from soc_graphrag.modules.normalization.decoder.models import PayloadKind
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.parsers import (
    ConfigValidators,
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
    load_parser_config,
)
from soc_graphrag.modules.normalization.parsers.config_loader import (
    MAX_CONFIG_BYTES,
    ParserConfigError,
    ParserConfigErrorCode,
)
from soc_graphrag.modules.normalization.parsers.config_models import (
    MAX_CAPTURES,
    MAX_PATTERN_CHARS,
    MAX_STRUCTURED_CHECKS,
    MAX_TEXT_RULES,
    JsonType,
    ParserConfig,
    StructuredParserConfig,
    TextParserConfig,
)
from soc_graphrag.modules.normalization.parsers.config_registry import (
    MAX_PARSER_CONFIGS,
)
from soc_graphrag.modules.normalization.parsers.models import (
    ParseErrorCode,
    ParserOutput,
    ParseStatus,
    RecordKind,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry
from soc_graphrag.modules.normalization.source_adapter.service import (
    SourceAdapterService,
)


def structured(**changes):
    return {
        "schema_version": 1,
        "config_id": "fixture.structured",
        "version": "1.0.0",
        "family": "structured",
        "record_kind": "physical_record",
        "rules": {
            "rule_id": "fixture.flow",
            "required_paths": [
                {"pointer": "/wrapper/a~1b", "value_type": "object"},
                {"pointer": "/count", "value_type": "number"},
            ],
            "equals": [
                {"pointer": "/count", "value": 1},
                {"pointer": "/flag", "value": True},
                {"pointer": "/missing-or-null", "value": None},
            ],
            "original_event_type": "fixture-flow",
        },
        **changes,
    }


def text_rule(**changes):
    return {
        "rule_id": "fixture.line",
        "pattern": r"(?P<user>[a-z]+)(?: (?P<port>[0-9]+))?",
        "captures": [
            {"group": "user", "output_field": "account", "value_type": "string"},
            {"group": "port", "output_field": "port", "value_type": "integer"},
        ],
        "required_groups": ["user"],
        "constants": [{"output_field": "result", "value": "fixture"}],
        "original_event_type": "fixture-line",
        **changes,
    }


def text_config(**changes):
    return {
        **structured(config_id="fixture.text", family="text", rules=[text_rule()]),
        **changes,
    }


def write_config(directory, document, name="config.json"):
    path = directory / name
    path.write_bytes((json.dumps(document, indent=2) + "\r\n").encode("utf-8"))
    return path


def assert_config_error(path, code, validators=None):
    with pytest.raises(ParserConfigError) as caught:
        load_parser_config(path, validators)
    assert caught.value.code is code
    assert caught.value.path == path
    assert str(caught.value) == code.value


def test_loads_structured_and_text_models_with_exact_byte_hash(tmp_path):
    structured_path = write_config(tmp_path, structured(), "structured.json")
    text_path = write_config(tmp_path, text_config(), "text.json")
    first = load_parser_config(structured_path)
    second = load_parser_config(text_path)
    assert isinstance(first.config, StructuredParserConfig)
    assert first.config.rules.required_paths[0].value_type is JsonType.OBJECT
    values = [item.value for item in first.config.rules.equals]
    assert [type(value) for value in values] == [int, bool, type(None)]
    assert first.config.rules.original_event_type == "fixture-flow"
    assert isinstance(second.config, TextParserConfig)
    assert second.config.rules[0].required_groups == ("user",)
    assert second.config.rules[0].captures[1].value_type == "integer"
    assert second.config.rules[0].constants[0].value == "fixture"
    for loaded, path in ((first, structured_path), (second, text_path)):
        assert loaded.reference.config_id == loaded.config.config_id
        assert loaded.reference.version == "1.0.0"
        assert loaded.reference.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    structured_path.write_bytes(structured_path.read_bytes() + b" ")
    assert (
        load_parser_config(structured_path).reference.sha256 != first.reference.sha256
    )


@pytest.mark.parametrize(
    ("wire", "code"),
    [
        (b"\xff", ParserConfigErrorCode.INVALID_ENCODING),
        (b"\xef\xbb\xbf{}", ParserConfigErrorCode.INVALID_JSON),
        (b'{"x":', ParserConfigErrorCode.INVALID_JSON),
        (b"{}{}", ParserConfigErrorCode.INVALID_JSON),
        (b"[]", ParserConfigErrorCode.INVALID_CONFIG),
        (rb'{"rules":{"x":1,"\u0078":2}}', ParserConfigErrorCode.DUPLICATE_JSON_KEY),
        (
            b'{"schema_version":1,"schema_version":1}',
            ParserConfigErrorCode.DUPLICATE_JSON_KEY,
        ),
        (b'{"n":NaN}', ParserConfigErrorCode.INVALID_JSON),
        (b'{"n":Infinity}', ParserConfigErrorCode.INVALID_JSON),
        (b'{"n":-Infinity}', ParserConfigErrorCode.INVALID_JSON),
        (b'{"n":1e400}', ParserConfigErrorCode.INVALID_JSON),
    ],
)
def test_strict_config_json(tmp_path, wire, code):
    path = tmp_path / "test.json"
    path.write_bytes(wire)
    assert_config_error(path, code)


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"schema_version": 2}, ParserConfigErrorCode.UNSUPPORTED_SCHEMA_VERSION),
        ({"schema_version": True}, ParserConfigErrorCode.UNSUPPORTED_SCHEMA_VERSION),
        ({"schema_version": 1.0}, ParserConfigErrorCode.UNSUPPORTED_SCHEMA_VERSION),
        ({"schema_version": "1"}, ParserConfigErrorCode.UNSUPPORTED_SCHEMA_VERSION),
        ({"config_id": "../unsafe"}, ParserConfigErrorCode.INVALID_CONFIG),
        ({"version": "1.01"}, ParserConfigErrorCode.INVALID_CONFIG),
        ({"version": 1}, ParserConfigErrorCode.INVALID_CONFIG),
        ({"family": "unknown-family"}, ParserConfigErrorCode.UNKNOWN_CONFIG_FAMILY),
        ({"family": " invalid"}, ParserConfigErrorCode.INVALID_CONFIG),
        ({"record_kind": "event"}, ParserConfigErrorCode.INVALID_CONFIG),
        ({"unexpected": "fixture"}, ParserConfigErrorCode.INVALID_CONFIG),
    ],
)
def test_rejects_invalid_config_header(tmp_path, changes, code):
    assert_config_error(write_config(tmp_path, structured(**changes)), code)


@pytest.mark.parametrize(
    "rules",
    [
        {
            "rule_id": "fixture",
            "required_paths": [{"pointer": "/~2", "value_type": "string"}],
        },
        {
            "rule_id": "fixture",
            "required_paths": [{"pointer": "/" * 513, "value_type": "string"}],
        },
        {
            "rule_id": "fixture",
            "required_paths": [{"pointer": "/a", "value_type": "float"}],
        },
        {"rule_id": "fixture", "equals": [{"pointer": "/a", "value": {"nested": 1}}]},
        {
            "rule_id": "fixture",
            "equals": [{"pointer": "/a", "value": 1}, {"pointer": "/a", "value": 2}],
        },
        {
            "rule_id": "fixture",
            "required_paths": [
                {"pointer": "/a", "value_type": "integer"},
                {"pointer": "/a", "value_type": "integer"},
            ],
        },
        {
            "rule_id": "fixture",
            "required_paths": [{"pointer": "/a", "value_type": "string"}],
            "equals": [{"pointer": "/a", "value": False}],
        },
        {"rule_id": "fixture", "original_event_type": "fixture-event"},
        {
            "rule_id": "fixture",
            "required_paths": [
                {"pointer": "/" + str(i), "value_type": "boolean"}
                for i in range(MAX_STRUCTURED_CHECKS)
            ],
            "equals": [{"pointer": "/extra", "value": False}],
        },
        {"rule_id": "fixture", "extra": []},
    ],
)
def test_invalid_structured_rule_config(tmp_path, rules):
    assert_config_error(
        write_config(tmp_path, structured(rules=rules)),
        ParserConfigErrorCode.INVALID_CONFIG,
    )


@pytest.mark.parametrize(
    "rules",
    [
        [],
        [text_rule(pattern="(")],
        [text_rule(pattern="x" * (MAX_PATTERN_CHARS + 1))],
        [
            text_rule(
                pattern=r"(?P<user>\w+)([0-9]+)",
                captures=[
                    {
                        "group": "user",
                        "output_field": "account",
                        "value_type": "string",
                    },
                ],
            )
        ],
        [text_rule(pattern=r"(?P<user>x)(?P<user>y)")],
        [
            text_rule(
                pattern="".join(f"(?P<g{i}>x)" for i in range(MAX_CAPTURES + 1)),
                captures=[],
                required_groups=[],
            )
        ],
        [
            text_rule(
                captures=[
                    {"group": "port", "output_field": "port", "value_type": "integer"}
                ]
            )
        ],
        [
            text_rule(
                captures=[
                    {
                        "group": "user",
                        "output_field": "account",
                        "value_type": "string",
                    },
                    {"group": "user", "output_field": "again", "value_type": "string"},
                ]
            )
        ],
        [
            text_rule(
                captures=[
                    {
                        "group": "user",
                        "output_field": "account",
                        "value_type": "string",
                    },
                    {"group": "port", "output_field": "port", "value_type": "number"},
                ]
            )
        ],
        [text_rule(required_groups=["user", "unknown"])],
        [text_rule(required_groups=["user", "user"])],
        [text_rule(constants=[{"output_field": "account", "value": "collision"}])],
        [
            text_rule(
                constants=[
                    {"output_field": "result", "value": 1},
                    {"output_field": "result", "value": 2},
                ]
            )
        ],
        [text_rule(constants=[{"output_field": "result", "value": []}])],
        [text_rule(constants=[{"output_field": "bad.field", "value": 1}])],
        [
            text_rule(
                constants=[{"output_field": f"c{i}", "value": 1} for i in range(33)]
            )
        ],
        [
            text_rule(
                captures=[
                    {"group": "user", "output_field": "out", "value_type": "string"},
                    {"group": "port", "output_field": "out", "value_type": "integer"},
                ]
            )
        ],
        [text_rule(), text_rule()],
        [text_rule(rule_id=f"fixture.{i}") for i in range(MAX_TEXT_RULES + 1)],
    ],
)
def test_invalid_text_rule_config(tmp_path, rules):
    document = text_config()
    document["rules"] = rules
    assert_config_error(
        write_config(tmp_path, document), ParserConfigErrorCode.INVALID_CONFIG
    )


def test_loader_and_registry_resource_limits(tmp_path):
    missing = tmp_path / "missing.json"
    assert_config_error(missing, ParserConfigErrorCode.IO_ERROR)
    path = write_config(tmp_path, structured())
    valid = path.read_bytes().ljust(MAX_CONFIG_BYTES, b" ")
    path.write_bytes(valid)
    assert (
        load_parser_config(path).reference.sha256 == hashlib.sha256(valid).hexdigest()
    )
    path.write_bytes(valid + b" ")
    assert_config_error(path, ParserConfigErrorCode.LIMIT_EXCEEDED)
    for index in range(MAX_PARSER_CONFIGS):
        (tmp_path / f"{index}.json").touch()
    with pytest.raises(ParserConfigError) as caught:
        ParserConfigRegistry.from_directory(tmp_path)
    assert caught.value.code is ParserConfigErrorCode.LIMIT_EXCEEDED


def test_registry_publishes_only_valid_unique_ids_and_immutable_snapshot(tmp_path):
    path = write_config(tmp_path, structured(), "a.json")
    second = write_config(tmp_path, text_config(), "b.JSON")
    published = ParserConfigRegistry.from_directory(tmp_path)
    found = published.get("fixture.structured")
    assert found is published.configs[0]
    assert published.get("missing") is None
    with pytest.raises(FrozenInstanceError):
        published.configs = ()
    with pytest.raises(TypeError):
        published._by_id["other"] = found
    with pytest.raises(ValidationError):
        found.config.rules.required_paths[0].pointer = "/changed"
    found.config.model_dump()["rules"]["required_paths"][0]["pointer"] = "/changed"
    assert found.config.rules.required_paths[0].pointer == "/wrapper/a~1b"

    write_config(tmp_path, structured(version="2.0"), second.name)
    with pytest.raises(ParserConfigError) as caught:
        ParserConfigRegistry.from_directory(tmp_path)
    assert caught.value.code is ParserConfigErrorCode.DUPLICATE_CONFIG_ID
    second.write_bytes(b"{invalid")
    with pytest.raises(ParserConfigError) as caught:
        ParserConfigRegistry.from_directory(tmp_path)
    assert (
        caught.value.path == second
        and caught.value.code is ParserConfigErrorCode.INVALID_JSON
    )
    assert published.get("fixture.structured") is found and path.is_file()


class CaptureParser:
    def __init__(self):
        self.calls = []

    def parse(self, payload, *, config):
        self.calls.append((payload, config))
        if isinstance(payload, dict):
            payload["nested"]["items"].append(3)
        data = payload if isinstance(payload, dict) else {"line": payload}
        return ParserOutput(data, kind=config.record_kind)


def test_parse_uses_validated_snapshot_without_reread_and_preserves_provenance(
    tmp_path, monkeypatch
):
    original = adapted_result(tmp_path, config_id="fixture.structured")
    directory = tmp_path / "configs"
    directory.mkdir()
    path = write_config(directory, structured(record_kind="logical_event"))
    configs = ParserConfigRegistry.from_directory(directory)
    loaded = configs.get("fixture.structured")
    path.unlink()

    def unexpected_file_access(*_args, **_kwargs):
        pytest.fail("Parse re-read parser config files")

    registry = ParserRegistry()
    handler = CaptureParser()
    register(registry, "structured", handler)
    service = ParserService(registry, configs)
    before = deepcopy(original.adapted_record.payload)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", unexpected_file_access)
        patch.setattr(Path, "iterdir", unexpected_file_access)
        first = service.parse(original)
        assert first == service.parse(original)

    assert first.status is ParseStatus.PARSED
    parsed = first.parsed_record
    assert parsed.parser_config_reference is loaded.reference
    assert parsed.kind is RecordKind.LOGICAL_EVENT
    assert len(handler.calls) == 2
    assert all(config is loaded.config for _, config in handler.calls)
    assert parsed.data == {"nested": {"items": [1, 3]}}
    assert parsed.adapted is original.adapted_record
    assert parsed.profile_reference is original.adapted_record.profile_reference
    assert parsed.raw_record is original.adapted_record.raw_record
    assert parsed.provenance.raw_record_id == original.adapted_record.raw_record_id
    assert parsed.provenance.payload_pointer == "/wrapper"
    assert parsed.provenance.payload_sha256 == parsed.raw_record.payload_sha256
    assert original.adapted_record.payload == before


@pytest.mark.parametrize(
    ("config_id", "code"),
    [
        ("missing", ParseErrorCode.PARSER_CONFIG_NOT_FOUND),
        ("fixture.text", ParseErrorCode.PARSER_CONFIG_FAMILY_MISMATCH),
    ],
)
def test_config_resolution_failures_do_not_dispatch(tmp_path, config_id, code):
    adapted = adapted_result(tmp_path, config_id=config_id)
    handler = CaptureParser()
    registry = ParserRegistry()
    register(registry, "structured", handler)
    configs = ParserConfigRegistry(
        [load_parser_config(write_config(tmp_path, text_config()))]
    )
    assert_failure(
        ParserService(registry, configs).parse(adapted),
        ParseStatus.CONFIGURATION_ERROR,
        code,
    )
    assert handler.calls == []


def test_configured_record_kind_mismatch_is_programming_error(tmp_path):
    class WrongKind:
        def parse(self, payload, *, config):
            return ParserOutput(payload)

    adapted = adapted_result(tmp_path, config_id="fixture.structured")
    registry = ParserRegistry()
    register(registry, "structured", WrongKind())
    configs = ParserConfigRegistry(
        [
            load_parser_config(
                write_config(tmp_path, structured(record_kind="logical_event"))
            )
        ]
    )
    with pytest.raises(ValueError, match="record kind does not match the config"):
        ParserService(registry, configs).parse(adapted)


def test_dispatch_passes_text_config_and_unchanged_line_to_fixture(tmp_path):
    write_profile(
        tmp_path,
        selector={"producer_hint": "fixture-producer", "payload_kind": "TEXT"},
        detection={},
        adaptation={"payload_pointer": "", "output_kind": "TEXT"},
        parser={"family": "text", "parser_config_id": "fixture.text"},
    )
    profiles = ProfileRegistry.from_directory(tmp_path)
    raw = raw_record(b"  fixture line\r\n", "text/plain")
    adapted = SourceAdapterService(profiles).adapt(PayloadDecoder().decode(raw))
    loaded = load_parser_config(write_config(tmp_path, text_config()))
    registry = ParserRegistry()
    handler = CaptureParser()
    register(registry, "text", handler, PayloadKind.TEXT)
    service = ParserService(registry, ParserConfigRegistry([loaded]))

    assert service.preflight(profiles) == ()
    result = service.parse(adapted)
    assert result.status is ParseStatus.PARSED
    assert result.parsed_record.parser_config_reference is loaded.reference
    assert result.parsed_record.raw_record is raw
    assert result.parsed_record.data == {"line": "  fixture line\r\n"}
    assert handler.calls == [("  fixture line\r\n", loaded.config)]


def test_new_validator_and_handler_family_do_not_require_dispatch_changes(tmp_path):
    class FixtureConfig(ParserConfig):
        family: Literal["fixture.custom"]
        rules: tuple[Literal["fixture"], ...]

    doc = structured(
        config_id="fixture.new", family="fixture.custom", rules=["fixture"]
    )
    path = write_config(tmp_path, doc)
    assert_config_error(path, ParserConfigErrorCode.UNKNOWN_CONFIG_FAMILY)
    validators = ConfigValidators.defaults()
    validators.register("fixture.custom", FixtureConfig)
    with pytest.raises(ValueError, match="already registered"):
        validators.register("fixture.custom", FixtureConfig)
    configs = ParserConfigRegistry.from_directory(tmp_path, validators)
    loaded = configs.get("fixture.new")
    assert isinstance(loaded.config, FixtureConfig) and loaded.config.rules == (
        "fixture",
    )
    profile_dir = tmp_path / "profiles"
    profile_dir.mkdir()
    adapted = adapted_result(
        profile_dir, family="fixture.custom", config_id="fixture.new"
    )
    registry = ParserRegistry()
    handler = CaptureParser()
    register(registry, "fixture.custom", handler)
    result = ParserService(registry, configs).parse(adapted)
    assert result.status is ParseStatus.PARSED
    assert result.parsed_record.parser_config_reference is loaded.reference
    assert handler.calls[0][1] is loaded.config


def test_rejects_validator_that_publishes_mutable_config_fields(tmp_path):
    class MutableRulesConfig(ParserConfig):
        family: Literal["fixture.mutable"]
        rules: list[str]

    validators = ConfigValidators()
    validators.register("fixture.mutable", MutableRulesConfig)
    path = write_config(
        tmp_path, structured(family="fixture.mutable", rules=["fixture"])
    )
    assert_config_error(path, ParserConfigErrorCode.INVALID_CONFIG, validators)


def test_preflight_checks_routes_against_adapter_output_kind(tmp_path):
    directory = tmp_path / "profiles"
    directory.mkdir()
    cases = [
        ("ok", "structured", "fixture.structured", "JSON_OBJECT"),
        ("no-config", "text", None, "TEXT"),
        ("unknown", "unregistered", None, "JSON_OBJECT"),
        ("wrong-kind", "text", None, "JSON_OBJECT"),
        ("missing", "structured", "missing", "JSON_OBJECT"),
        ("other-family", "structured", "fixture.text", "JSON_OBJECT"),
    ]
    for name, family, config_id, output in cases:
        write_profile(
            directory,
            f"{name}.json",
            profile_id=name,
            parser={"family": family, "parser_config_id": config_id},
            adaptation={"payload_pointer": "/wrapper", "output_kind": output},
        )
    profiles = ProfileRegistry.from_directory(directory)
    configs = ParserConfigRegistry(
        [
            load_parser_config(write_config(tmp_path, structured(), "structured.json")),
            load_parser_config(write_config(tmp_path, text_config(), "text.json")),
        ]
    )
    registry = ParserRegistry()
    handler = CaptureParser()
    register(registry, "structured", handler)
    register(registry, "text", handler, PayloadKind.TEXT)

    issues = ParserService(registry, configs).preflight(profiles)

    assert {
        issue.profile_reference.profile_id: issue.error_code for issue in issues
    } == {
        "unknown": ParseErrorCode.PARSER_NOT_FOUND,
        "wrong-kind": ParseErrorCode.PAYLOAD_KIND_MISMATCH,
        "missing": ParseErrorCode.PARSER_CONFIG_NOT_FOUND,
        "other-family": ParseErrorCode.PARSER_CONFIG_FAMILY_MISMATCH,
    }
    for issue in issues:
        profile = profiles.get(issue.profile_reference.profile_id)
        assert issue.profile_reference is profile.reference
        assert (issue.family, issue.parser_config_id) == (
            profile.profile.parser.family,
            profile.profile.parser.parser_config_id,
        )
    assert handler.calls == []
