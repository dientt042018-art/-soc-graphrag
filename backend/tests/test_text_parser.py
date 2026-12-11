import json
import subprocess
import sys
from pathlib import Path

import pytest
import regex
from test_parser_config import assert_config_error, text_config, text_rule, write_config
from test_parser_foundation import assert_failure
from test_payload_decoder import raw_record
from test_source_profiles import write_profile

from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
    load_parser_config,
)
from soc_graphrag.modules.normalization.parsers.config_loader import (
    ParserConfigErrorCode,
)
from soc_graphrag.modules.normalization.parsers.config_models import (
    TextParserConfig,
    TextRule,
)
from soc_graphrag.modules.normalization.parsers.handlers import text_parser
from soc_graphrag.modules.normalization.parsers.handlers.text_parser import (
    MAX_TEXT_CHARS,
    TextParser,
)
from soc_graphrag.modules.normalization.parsers.models import (
    ParseErrorCode,
    ParserFailure,
    ParseStatus,
    RecordKind,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry
from soc_graphrag.modules.normalization.source_adapter.service import (
    SourceAdapterService,
)


def config(*rules):
    return TextParserConfig.model_validate(text_config(rules=rules or [text_rule()]))


def literal_rule(rule_id, pattern):
    return {"rule_id": rule_id, "pattern": pattern}


def test_rejects_incompatible_regex_version_during_config_load(tmp_path):
    path = write_config(
        tmp_path, text_config(rules=[literal_rule("fixture", "(?V1)a")])
    )
    assert_config_error(path, ParserConfigErrorCode.INVALID_CONFIG)


def test_fullmatch_captures_constants_optional_absence_and_evidence():
    parser = TextParser()
    rules = config(
        text_rule(pattern=r" (?P<user>[A-Za-z]+)(?: (?P<port>[0-9]+))?\r?\n")
    )
    matched = parser.parse(" Alice 042\r\n", config=rules)
    assert matched.data == {"account": "Alice", "port": 42, "result": "fixture"}
    assert matched.kind is RecordKind.PHYSICAL_RECORD
    assert matched.original_event_type == "fixture-line"
    assert matched.evidence.matched_rules == ("fixture.line",)
    assert matched.evidence.original_event_type_rule == "fixture.line"
    assert matched.evidence.field_refs == ("user", "port")
    optional = parser.parse(" Alice\n", config=rules)
    assert optional.data == {"account": "Alice", "result": "fixture"}
    assert optional.evidence.field_refs == ("user",)
    for line in ("prefix Alice\n", " Alice\njunk", "Alice\n", " Alice"):
        assert parser.parse(line, config=rules) == ParserFailure(
            ParseErrorCode.UNSUPPORTED_RECORD_TYPE
        )


def test_missing_required_capture_is_data_failure():
    settings = config(text_rule(required_groups=["user", "port"]))
    assert TextParser().parse("alice", config=settings) == ParserFailure(
        ParseErrorCode.INVALID_RECORD_STRUCTURE
    )


@pytest.mark.parametrize(
    ("captured", "expected"),
    [
        ("9223372036854775807", 2**63 - 1),
        ("-9223372036854775808", -(2**63)),
        ("+008", 8),
        ("9223372036854775808", None),
        ("-9223372036854775809", None),
        ("0" * 20, None),
        ("8.0", None),
        ("١٢", None),
        ("", None),
    ],
)
def test_bounded_integer_capture(captured, expected):
    rules = config(
        {
            "rule_id": "value",
            "pattern": r"value=(?P<digits>.*)",
            "captures": [
                {"group": "digits", "output_field": "number", "value_type": "integer"}
            ],
        }
    )
    result = TextParser().parse("value=" + captured, config=rules)
    if expected is None:
        assert result == ParserFailure(ParseErrorCode.INVALID_CAPTURE_VALUE)
    else:
        assert result.data == {"number": expected}


def test_string_capture_keeps_whitespace_case_and_empty_presence():
    rules = config(
        {
            "rule_id": "string",
            "pattern": r"\[(?P<value>[^]]*)\]",
            "captures": [
                {"group": "value", "output_field": "value", "value_type": "string"}
            ],
        }
    )
    parser = TextParser()
    assert parser.parse("[  MiXeD \t]", config=rules).data == {"value": "  MiXeD \t"}
    assert parser.parse("[]", config=rules).data == {"value": ""}


def test_multiple_patterns_and_ambiguity_are_about_syntax():
    parser = TextParser()
    first = text_rule()
    second = {
        **literal_rule("second", "other"),
        "constants": [{"output_field": "result", "value": "other"}],
    }
    assert parser.parse("other", config=config(second)).data == {"result": "other"}
    settings = config(first, {**second, "pattern": "alice"})
    assert parser.parse("alice", config=settings) == ParserFailure(
        ParseErrorCode.AMBIGUOUS_PARSE_RULE
    )
    assert parser.parse("bob", config=settings).data == {
        "account": "bob",
        "result": "fixture",
    }
    assert parser.parse("!", config=settings) == ParserFailure(
        ParseErrorCode.UNSUPPORTED_RECORD_TYPE
    )
    requires_port = text_rule(required_groups=["user", "port"])
    assert parser.parse(
        "alice", config=config(requires_port, literal_rule("other-rule", "alice"))
    ) == ParserFailure(ParseErrorCode.AMBIGUOUS_PARSE_RULE)


def test_input_character_limit():
    parser = TextParser()
    settings = config(literal_rule("fixture", r"é+"))
    assert parser.parse("é" * MAX_TEXT_CHARS, config=settings).data == {}
    assert parser.parse("é" * (MAX_TEXT_CHARS + 1), config=settings) == ParserFailure(
        ParseErrorCode.TEXT_TOO_LARGE
    )


def test_all_patterns_share_one_monotonic_budget(monkeypatch):
    settings = config(
        literal_rule("first", "a"),
        literal_rule("second", "b"),
        literal_rule("third", "c"),
    )
    timeouts = []
    now = 4.0

    class Matcher:
        def fullmatch(self, payload, *, timeout):
            nonlocal now
            timeouts.append(timeout)
            now += min(timeout, 0.055)
            return None

    matcher = Matcher()
    monkeypatch.setattr(TextRule, "compiled_pattern", property(lambda _rule: matcher))
    monkeypatch.setattr(text_parser, "monotonic", lambda: now)
    assert TextParser().parse("test", config=settings) == ParserFailure(
        ParseErrorCode.PARSE_TIMEOUT
    )
    assert timeouts == pytest.approx([0.100, 0.045])


def test_real_regex_native_timeout_with_process_watchdog(tmp_path):
    # Isolate the intentionally slow, synthetic match. The watchdog also detects a hung regression.
    settings = config(literal_rule("slow-fixture", r"(?:a|aa)+Z"))
    code = """
import sys
from soc_graphrag.modules.normalization.parsers.config_models import TextParserConfig
from soc_graphrag.modules.normalization.parsers.handlers.text_parser import TextParser
from soc_graphrag.modules.normalization.parsers.models import ParseErrorCode, ParserFailure
config = TextParserConfig.model_validate_json(sys.argv[1])
result = TextParser().parse("a" * 12000 + "Y", config=config)
if result != ParserFailure(ParseErrorCode.PARSE_TIMEOUT):
    raise SystemExit(f"Expected native timeout, got {result!r}")
"""
    process = subprocess.run(
        [sys.executable, "-B", "-c", code, settings.model_dump_json()],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=8,
        check=False,
    )
    assert process.returncode == 0, process.stderr


def test_snapshot_uses_same_compiled_engine_and_never_rereads(tmp_path, monkeypatch):
    write_profile(
        tmp_path,
        selector={"producer_hint": "fixture-producer", "payload_kind": "TEXT"},
        detection={},
        adaptation={"payload_pointer": "", "output_kind": "TEXT"},
        parser={"family": "text", "parser_config_id": "fixture.text"},
    )
    profiles = ProfileRegistry.from_directory(tmp_path)
    raw = raw_record(b"alice\r\n", "text/plain")
    adapted = SourceAdapterService(profiles).adapt(PayloadDecoder().decode(raw))

    path = write_config(
        tmp_path,
        text_config(
            rules=[
                {
                    "rule_id": "fixture.unicode",
                    "pattern": r"(?P<user>\p{Letter}+)\r\n",
                    "captures": [
                        {
                            "group": "user",
                            "output_field": "name",
                            "value_type": "string",
                        }
                    ],
                },
            ]
        ),
    )
    loaded = load_parser_config(path)
    path.unlink()
    compiled = loaded.config.rules[0].compiled_pattern
    assert isinstance(compiled, regex.Pattern)
    assert (
        "compiled_pattern"
        not in json.loads(loaded.config.model_dump_json())["rules"][0]
    )

    def unexpected(*_args, **_kwargs):
        pytest.fail("Parsing recompiled patterns or accessed files")

    monkeypatch.setattr(regex, "compile", unexpected)
    monkeypatch.setattr(Path, "open", unexpected)
    monkeypatch.setattr(Path, "iterdir", unexpected)
    service = ParserService(ParserRegistry.defaults(), ParserConfigRegistry([loaded]))
    assert service.preflight(profiles) == ()
    result = service.parse(adapted)
    assert result.status is ParseStatus.PARSED and result == service.parse(adapted)
    assert result.parsed_record.data == {"name": "alice"}
    assert result.parsed_record.parser_config_reference is loaded.reference
    assert result.parsed_record.raw_record is raw
    assert raw.raw_payload == b"alice\r\n"
    assert loaded.config.rules[0].compiled_pattern is compiled


def test_timeout_has_no_partial_record_even_after_earlier_match(tmp_path, monkeypatch):
    write_profile(
        tmp_path,
        selector={"producer_hint": "fixture-producer", "payload_kind": "TEXT"},
        detection={},
        adaptation={"payload_pointer": "", "output_kind": "TEXT"},
        parser={"family": "text", "parser_config_id": "fixture.text"},
    )
    adapted = SourceAdapterService(ProfileRegistry.from_directory(tmp_path)).adapt(
        PayloadDecoder().decode(raw_record(b"line", "text/plain"))
    )
    loaded = load_parser_config(
        write_config(
            tmp_path,
            text_config(
                rules=[literal_rule("first", "line"), literal_rule("second", "other")],
            ),
        )
    )
    get_compiled = TextRule.compiled_pattern.fget

    class TimeoutMatcher:
        def fullmatch(self, payload, *, timeout):
            raise TimeoutError("private fixture detail")

    monkeypatch.setattr(
        TextRule,
        "compiled_pattern",
        property(
            lambda rule: (
                TimeoutMatcher() if rule.rule_id == "second" else get_compiled(rule)
            )
        ),
    )
    service = ParserService(ParserRegistry.defaults(), ParserConfigRegistry([loaded]))
    result = service.parse(adapted)
    assert_failure(result, ParseStatus.REJECTED, ParseErrorCode.PARSE_TIMEOUT)
    assert "private fixture detail" not in repr(result)
