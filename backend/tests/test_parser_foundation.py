from copy import deepcopy
from pathlib import Path

import pytest
from test_payload_decoder import raw_record
from test_source_profiles import write_profile

from soc_graphrag.modules.normalization.decoder.models import DecodeWarning, PayloadKind
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.parsers import ParserConfigRegistry
from soc_graphrag.modules.normalization.parsers.models import (
    ParsedRecord,
    ParseErrorCode,
    ParseIssue,
    ParseResult,
    ParserFailure,
    ParserOutput,
    ParserRoute,
    ParseStatus,
    ParsingEvidence,
    RecordKind,
)
from soc_graphrag.modules.normalization.parsers.registry import ParserRegistry
from soc_graphrag.modules.normalization.parsers.service import ParserService
from soc_graphrag.modules.normalization.source_adapter import SourceAdapterService
from soc_graphrag.modules.normalization.source_adapter.profile_loader import (
    ProfileConfigError,
    ProfileConfigErrorCode,
    load_profile,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry

ROOT = Path(__file__).resolve().parents[2]


class FixtureParser:
    def __init__(self, outcome=None):
        self.outcome = outcome
        self.inputs = []

    def parse(self, payload, *, config):
        assert config is None
        self.inputs.append(payload)
        if self.outcome is not None:
            return self.outcome
        data = payload if isinstance(payload, dict) else {"line": payload}
        return ParserOutput(data)


def register(registry, family, handler, kind=PayloadKind.JSON_OBJECT):
    registry.register(
        family,
        handler,
        implementation_id="fixture.parser",
        version="1.0",
        payload_kinds=[kind],
    )


def fixture_route(
    family="structured",
    config_id=None,
    kind=PayloadKind.JSON_OBJECT,
    log_type="fixture-observed",
):
    return ParserRoute(
        "fixture-producer", log_type, kind, family, config_id, "fixture-type"
    )


def fixture_raw(payload, content_type="application/json"):
    return raw_record(payload, content_type).model_copy(
        update={"log_type_hint": "fixture-observed"}
    )


def adapted_result(tmp_path):
    write_profile(
        tmp_path,
        adaptation={"payload_pointer": "/wrapper", "output_kind": "JSON_OBJECT"},
    )
    raw = fixture_raw(
        b'\xef\xbb\xbf{"wrapper":{"nested":{"items":[1]}},"outside":"fixture"}'
    )
    return SourceAdapterService(ProfileRegistry.from_directory(tmp_path)).adapt(
        PayloadDecoder().decode(raw)
    )


def assert_failure(result, status, code):
    assert result.status is status
    assert result.error_code is code
    assert result.parsed_record is None


def test_dispatches_only_requested_family_and_keeps_provenance(tmp_path):
    adapted = adapted_result(tmp_path)
    original = adapted.adapted_record
    registry = ParserRegistry()
    unused = FixtureParser()
    evidence = ParsingEvidence(
        ("fixture.event",), original_event_type_rule="fixture.event"
    )
    issue = ParseIssue(code="fixture.observed-field")
    parser = FixtureParser(
        ParserOutput(
            {"source": "fixture"},
            original_event_type="fixture-observed",
            evidence=evidence,
            issues=(issue,),
        )
    )
    register(registry, "text", unused)
    register(registry, "structured", parser)

    result = ParserService(registry, routes=(fixture_route(),)).parse(adapted)
    assert result.status is ParseStatus.PARSED and result.error_code is None
    parsed = result.parsed_record
    assert parser.inputs == [original.payload]
    assert unused.inputs == []
    assert parsed.adapted is original
    assert parsed.raw_record is original.raw_record
    assert parsed.raw_record.source is original.raw_record.source
    assert parsed.raw_record_id == original.raw_record_id
    assert parsed.adaptation_reference is original.profile_reference
    assert parsed.parser_reference is registry.get("structured").reference
    assert (
        parsed.parser_reference.implementation_id,
        parsed.parser_reference.version,
    ) == ("fixture.parser", "1.0")
    assert parsed.parser_config_reference is None
    assert parsed.provenance.raw_record_id == original.raw_record_id
    assert parsed.provenance.payload_pointer == "/wrapper"
    assert parsed.provenance.payload_sha256 == original.raw_record.payload_sha256
    assert parsed.kind is RecordKind.PHYSICAL_RECORD
    assert parsed.data == {"source": "fixture"}
    assert parsed.original_event_type == "fixture-observed"
    assert parsed.evidence == evidence
    assert parsed.issues == (DecodeWarning.UTF8_BOM_REMOVED, issue)
    assert parsed.raw_record.source.producer_hint == "fixture-producer"
    assert not hasattr(parsed, "producer_type")
    assert not hasattr(parsed, "processing_unit_id")
    assert not hasattr(parsed, "quality_status")
    assert "fixture-observed" not in repr(result)


def test_upstream_failure_does_not_lookup_registry_or_dispatch(tmp_path, monkeypatch):
    registry = ParserRegistry()
    handler = FixtureParser()
    register(registry, "structured", handler)
    write_profile(tmp_path)
    failed_decode = PayloadDecoder().decode(raw_record(b"{invalid"))
    adapted = SourceAdapterService(ProfileRegistry.from_directory(tmp_path)).adapt(
        failed_decode
    )

    def unexpected_lookup(*_args):
        pytest.fail("Parser registry queried after upstream failure")

    monkeypatch.setattr(registry, "get", unexpected_lookup)
    assert_failure(
        ParserService(registry, routes=(fixture_route(),)).parse(adapted),
        ParseStatus.REJECTED,
        ParseErrorCode.UPSTREAM_ADAPTATION_FAILED,
    )
    assert handler.inputs == []


@pytest.mark.parametrize(
    ("family", "config_id", "status", "error_code"),
    [
        (
            "unregistered",
            None,
            ParseStatus.CONFIGURATION_ERROR,
            ParseErrorCode.PARSER_NOT_FOUND,
        ),
        (
            "fixture-text",
            None,
            ParseStatus.REJECTED,
            ParseErrorCode.PAYLOAD_KIND_MISMATCH,
        ),
        (
            "fixture-json",
            "fixture-config",
            ParseStatus.CONFIGURATION_ERROR,
            ParseErrorCode.PARSER_CONFIG_NOT_FOUND,
        ),
    ],
)
def test_rejects_unavailable_route_before_dispatch(
    tmp_path, family, config_id, status, error_code
):
    adapted = adapted_result(tmp_path)
    registry = ParserRegistry()
    text = FixtureParser()
    structured = FixtureParser()
    register(registry, "fixture-text", text, PayloadKind.TEXT)
    register(registry, "fixture-json", structured)

    assert_failure(
        ParserService(registry, routes=(fixture_route(family, config_id),)).parse(
            adapted
        ),
        status,
        error_code,
    )
    assert text.inputs == []
    assert structured.inputs == []


@pytest.mark.parametrize("family", ["", " invalid", "Upper", "a/b", "a" * 129, "a\n"])
def test_invalid_family_rejected_by_registry_and_profile_loader(tmp_path, family):
    registry = ParserRegistry()
    with pytest.raises(ValueError):
        register(registry, family, FixtureParser())
    assert registry.get(family) is None

    path = write_profile(tmp_path, parser={"family": family})
    with pytest.raises(ProfileConfigError) as caught:
        load_profile(path)
    assert caught.value.code is ProfileConfigErrorCode.INVALID_PROFILE


def test_duplicate_registration_preserves_original_parser():
    registry = ParserRegistry()
    original = FixtureParser()
    register(registry, "fixture.json-v2", original)
    with pytest.raises(ValueError, match="already registered"):
        register(registry, "fixture.json-v2", FixtureParser())
    assert registry.get("fixture.json-v2").handler is original


@pytest.mark.parametrize("kinds", [[], ["JSON_OBJECT"]])
def test_registration_requires_payload_kind_enums(kinds):
    registry = ParserRegistry()
    with pytest.raises(ValueError, match="valid payload kinds"):
        registry.register(
            "fixture",
            FixtureParser(),
            implementation_id="fixture",
            version="1.0",
            payload_kinds=kinds,
        )
    assert registry.get("fixture") is None


def test_registering_new_family_dispatches_without_service_change(tmp_path):
    family = "fixture.custom-v2"
    adapted = adapted_result(tmp_path)
    registry = ParserRegistry()
    service = ParserService(registry, routes=(fixture_route(family),))
    assert_failure(
        service.parse(adapted),
        ParseStatus.CONFIGURATION_ERROR,
        ParseErrorCode.PARSER_NOT_FOUND,
    )
    handler = FixtureParser(
        ParserOutput({"kind": "fixture"}, kind=RecordKind.LOGICAL_EVENT)
    )
    register(registry, family, handler)

    result = service.parse(adapted)
    assert result.status is ParseStatus.PARSED
    assert result.parsed_record.kind.value == "logical_event"
    assert result.parsed_record.parser_reference.family == family
    assert result.parsed_record.original_event_type == "fixture-observed"
    assert len(handler.inputs) == 1


def test_parsing_is_deterministic_and_isolated_from_nested_input(tmp_path):
    class MutatingFixture:
        def parse(self, payload, *, config):
            assert config is None
            payload["nested"]["items"].append(2)
            return ParserOutput(payload)

    adapted = adapted_result(tmp_path)
    original = adapted.adapted_record
    before_payload = deepcopy(original.payload)
    before_decoded = deepcopy(original.decoded.payload.value)
    before_raw = original.raw_record.model_dump()
    registry = ParserRegistry()
    register(registry, "structured", MutatingFixture())
    service = ParserService(registry, routes=(fixture_route(),))

    result = service.parse(adapted)
    assert result == service.parse(adapted)
    assert result.parsed_record.data == {"nested": {"items": [1, 2]}}
    result.parsed_record.data["nested"]["items"].append(3)
    assert original.payload == before_payload
    assert original.decoded.payload.value == before_decoded
    assert original.raw_record.model_dump() == before_raw
    assert service.parse(adapted).parsed_record.data == {"nested": {"items": [1, 2]}}


@pytest.mark.parametrize(
    "code",
    [
        ParseErrorCode.INVALID_RECORD_STRUCTURE,
        ParseErrorCode.UNSUPPORTED_RECORD_TYPE,
        ParseErrorCode.PARSE_FAILED,
    ],
)
def test_data_failure_returns_no_partial_record_or_fallback(tmp_path, code, caplog):
    adapted = adapted_result(tmp_path)
    registry = ParserRegistry()
    handler = FixtureParser(ParserFailure(code))
    fallback = FixtureParser()
    register(registry, "structured", handler)
    register(registry, "fixture-fallback", fallback)
    result = ParserService(registry, routes=(fixture_route(),)).parse(adapted)
    assert_failure(result, ParseStatus.REJECTED, code)
    assert len(handler.inputs) == 1 and fallback.inputs == []
    assert "fixture" not in repr(result)
    assert not caplog.records


def test_programming_failure_is_not_converted_to_parse_failed(tmp_path):
    class BrokenFixture:
        def parse(self, payload, *, config):
            assert config is None
            raise RuntimeError("fixture bug")

    registry = ParserRegistry()
    register(registry, "structured", BrokenFixture())
    with pytest.raises(RuntimeError, match="fixture bug"):
        ParserService(registry, routes=(fixture_route(),)).parse(
            adapted_result(tmp_path)
        )


@pytest.mark.parametrize("data", [[], {"hidden": object()}, {"number": float("inf")}])
def test_parser_returning_non_json_object_is_programming_error(tmp_path, data):
    registry = ParserRegistry()
    register(registry, "structured", FixtureParser(ParserOutput(data)))
    with pytest.raises(ValueError, match="^Parser output must contain a JSON object$"):
        ParserService(registry, routes=(fixture_route(),)).parse(
            adapted_result(tmp_path)
        )


def test_event_type_requires_a_matched_rule():
    with pytest.raises(ValueError, match="requires a matched rule"):
        ParserOutput({}, original_event_type="claimed")
    with pytest.raises(ValueError, match="requires a matched rule"):
        ParserOutput(
            {},
            original_event_type="claimed",
            evidence=ParsingEvidence(
                ("different",), original_event_type_rule="claimed-rule"
            ),
        )


def test_handler_failures_cannot_use_configuration_codes():
    with pytest.raises(ValueError, match="requires a data error code"):
        ParserFailure(ParseErrorCode.PARSER_CONFIG_NOT_FOUND)


def test_parse_result_rejects_partial_or_contradictory_state(tmp_path):
    adapted = adapted_result(tmp_path)
    registry = ParserRegistry()
    register(registry, "structured", FixtureParser())
    parsed = (
        ParserService(registry, routes=(fixture_route(),)).parse(adapted).parsed_record
    )
    assert isinstance(parsed, ParsedRecord)
    with pytest.raises(ValueError, match="requires a complete record"):
        ParseResult(ParseStatus.PARSED)
    with pytest.raises(ValueError, match="requires an error code and no record"):
        ParseResult(ParseStatus.REJECTED, parsed, ParseErrorCode.PARSE_FAILED)


@pytest.mark.parametrize(
    ("producer", "hint", "content_type", "raw", "expected_config_id", "kind", "family"),
    [
        (
            "suricata",
            "network-flow",
            "application/json",
            b'{"event_type":"flow","flow":{}}',
            "suricata.eve.flow",
            PayloadKind.JSON_OBJECT,
            "structured",
        ),
        (
            "openssh",
            "authentication",
            "text/plain",
            b"fixture opaque line",
            "openssh.auth.accepted",
            PayloadKind.TEXT,
            "text",
        ),
        (
            "ansible",
            "host-inventory",
            "application/json",
            b'{"fixture":true}',
            "ansible.facts.host",
            PayloadKind.JSON_OBJECT,
            "structured",
        ),
    ],
)
def test_production_profile_routes_dispatch_to_fixtures(
    producer, hint, content_type, raw, expected_config_id, kind, family
):
    profiles = ProfileRegistry.from_directory(ROOT / "resources/source_profiles")
    record = raw_record(raw, content_type)
    source = record.source.model_copy(
        update={"producer_hint": producer, "source_type_hint": hint}
    )
    event_type = {
        "suricata": "flow",
        "openssh": "ssh_login_accepted",
        "ansible": "host_facts_snapshot",
    }[producer]
    record = record.model_copy(update={"source": source, "log_type_hint": event_type})
    adapted = SourceAdapterService(profiles).adapt(PayloadDecoder().decode(record))
    registry = ParserRegistry()

    class ConfiguredFixture(FixtureParser):
        def parse(self, payload, *, config):
            self.config = config
            return super().parse(payload, config=None)

    handler = ConfiguredFixture()
    register(registry, family, handler, kind)

    configs = ParserConfigRegistry.from_directory(ROOT / "resources/parser_configs")
    result = ParserService(registry, configs).parse(adapted)
    assert result.status is ParseStatus.PARSED
    parsed = result.parsed_record
    assert parsed.adaptation_reference is None
    assert parsed.parser_reference.family == family
    assert handler.config is configs.get(expected_config_id).config
    assert (
        parsed.parser_config_reference
        is configs.get(handler.config.config_id).reference
    )
    assert parsed.raw_record is record and len(handler.inputs) == 1
    assert parsed.raw_record.source.producer_hint == producer
    assert parsed.original_event_type == event_type
