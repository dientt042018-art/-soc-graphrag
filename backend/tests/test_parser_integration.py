import json
import runpy
from copy import deepcopy
from pathlib import Path

import pytest
from test_parser_foundation import fixture_route
from test_payload_decoder import raw_record
from test_source_profiles import write_profile

from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
)
from soc_graphrag.modules.normalization.parsers.models import (
    ParseErrorCode,
    ParseStatus,
)
from soc_graphrag.modules.normalization.source_adapter import SourceAdapterService
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry

ROOT = Path(__file__).resolve().parents[2]
VERIFY = runpy.run_path(str(ROOT / "scripts/verify-parsers.py"))


@pytest.fixture(scope="module")
def setup():
    profiles = ProfileRegistry.from_directory(ROOT / "resources/source_profiles")
    configs = ParserConfigRegistry.from_directory(ROOT / "resources/parser_configs")
    return profiles, configs, ParserService(ParserRegistry.defaults(), configs)


def adapt(profiles, raw, content_type, producer, source_type):
    record = raw_record(raw, content_type)
    source = record.source.model_copy(
        update={"producer_hint": producer, "source_type_hint": source_type}
    )
    hints = {
        "suricata": "flow",
        "openssh": "ssh_login_accepted",
        "ansible": "host_facts_snapshot",
    }
    record = record.model_copy(
        update={
            "source": source,
            "log_type_hint": hints.get(producer, "fixture-observed"),
        }
    )
    return SourceAdapterService(profiles).adapt(PayloadDecoder().decode(record))


def assert_error(result, status, code):
    assert result.status is status
    assert result.error_code is code
    assert result.parsed_record is None


def test_preflight_resolves_all_versioned_routes(setup):
    profiles, configs, parser = setup
    assert parser.preflight() == ()
    assert {entry.reference.profile_id for entry in profiles.profiles} == {
        "openssh.collector"
    }
    assert {entry.reference.config_id for entry in configs.configs} == {
        "ansible.facts.host",
        "apache.access.request",
        "linux.audit.pam",
        "openssh.auth.accepted",
        "suricata.eve.alert",
        "suricata.eve.dns",
        "suricata.eve.flow",
    }


def test_real_pack_stage_counts_and_raw_provenance(tmp_path, russell_sample):
    sample = russell_sample
    fixtures, digest = VERIFY["ADAPTER_VERIFIER"]["read_sample"](sample)
    assert digest == "2830ab19389ea8c4bc483f91aaafb1c974c6271376ef819e743a7713ec5b10cd"
    result = VERIFY["verify_records"](fixtures, tmp_path / "sample.sqlite3")
    assert result["unchanged_pending"] == 135
    for source, count, accepted in (
        ("suricata-01", 100, 100),
        ("linux-auth-01", 29, 29),
        ("ansible-01", 6, 0),
    ):
        assert result["sources"][source] == {
            "ARCHIVED": count,
            "DECODED": count,
            "BYPASSED": count,
            "ADAPTED": 0,
            "PARSED": accepted,
            "REJECTED": count - accepted,
            "CONFIGURATION_ERROR": 0,
            "errors": {"INVALID_RECORD_STRUCTURE": 6} if source == "ansible-01" else {},
        }


def test_bounded_archive_facts_use_exact_provenance_and_parse(
    tmp_path, russell_archive
):
    archive = russell_archive
    snapshots = VERIFY["read_host_snapshots"](archive)
    assert [
        (item.member, item.start, item.end, item.sha256, item.member_sha256)
        for item in snapshots
    ] == [
        (
            "gather/inet-dns/facts.json",
            23929,
            267137,
            "83c6bfabd0f4cc3eebf43996d1ba8bdf388caa9520a0987a457e2cdac9cdafa9",
            "99ffc0b21312e642f1ab7123d1ac8993b99a7eb8152161d060ed64c503e32104",
        ),
        (
            "gather/davey_mail/facts.json",
            25073,
            284140,
            "6c43780fe2d3a30374ec49fbe968c0760576806d66cd8870fa40402f72b83d7c",
            "1fdbbd9f0fc6b50cbeaf49cf1218d261c2cf405e36028f0c054101425be88213",
        ),
    ]
    fixtures = [
        VERIFY["FixtureRecord"](
            "ansible-01", "application/json", "ansible-facts", item.raw
        )
        for item in snapshots
    ]
    assert VERIFY["verify_records"](fixtures, tmp_path / "facts.sqlite3") == {
        "sources": {
            "ansible-01": {
                "ARCHIVED": 2,
                "DECODED": 2,
                "ADAPTED": 2,
                "PARSED": 2,
                "REJECTED": 0,
                "CONFIGURATION_ERROR": 0,
                "errors": {},
            }
        },
        "unchanged_pending": 2,
    }


@pytest.fixture
def flow():
    return {
        "event_type": "flow",
        "timestamp": "2022-01-21T00:00:00+0000",
        "src_ip": "2001:db8::1",
        "dest_ip": "2001:db8::2",
        "proto": "IPv6-ICMP",
        "flow_id": 1,
        "flow": {
            "start": "2022-01-21T00:00:00+0000",
            "end": "2022-01-21T00:00:01+0000",
            "bytes_toserver": 2,
            "bytes_toclient": 3,
            "pkts_toserver": 4,
            "pkts_toclient": 5,
        },
    }


@pytest.mark.parametrize("fault", ["missing_field", "wrong_type", "bad_flow"])
def test_flow_config_rejects_missing_or_wrong_types(setup, flow, fault):
    profiles, _, parser = setup
    if fault == "missing_field":
        del flow["timestamp"]
    elif fault == "wrong_type":
        flow["flow"]["pkts_toserver"] = True
    else:
        flow["flow"] = []
    result = parser.parse(
        adapt(
            profiles,
            json.dumps(flow).encode(),
            "application/json",
            "suricata",
            "network-flow",
        )
    )
    assert_error(result, ParseStatus.REJECTED, ParseErrorCode.INVALID_RECORD_STRUCTURE)


def test_flow_preserves_portless_eve_and_input(setup, flow):
    profiles, configs, parser = setup
    adapted = adapt(
        profiles,
        json.dumps(flow).encode(),
        "application/json",
        "suricata",
        "network-flow",
    )
    original = adapted.decoded
    record_before = original.raw_record.model_dump()
    parsed = parser.parse(adapted).parsed_record
    assert parsed.data == original.payload.value == flow
    assert parsed.original_event_type == "flow"
    assert parsed.parser_config_reference is configs.get("suricata.eve.flow").reference
    assert parsed.adaptation_reference is None
    assert parsed.raw_record is original.raw_record and parsed.adapted is None
    assert parsed.provenance.payload_sha256 == original.raw_record.payload_sha256
    parsed.data["flow"]["pkts_toserver"] = 8
    assert original.payload.value == flow
    assert original.raw_record.model_dump() == record_before
    assert (
        "src_port" not in original.payload.value
        and "dest_port" not in original.payload.value
    )


@pytest.mark.parametrize(
    ("method", "address", "ending", "suffix"),
    [
        ("publickey", "192.0.2.7", "\n", ": RSA SHA256:fixture"),
        ("publickey", "2001:db8::2", "\r\n", ": ED25519 SHA256:fixture"),
        ("password", "::ffff:192.0.2.10", "", ""),
    ],
)
def test_ssh_accepts_documented_shapes_without_inventing_time(
    setup, method, address, ending, suffix
):
    profiles, _, parser = setup
    wire = f"Jan  7 13:02:09 fixture-host sshd[1]: Accepted {method} for fixture from {address} port 12345 ssh2{suffix}{ending}".encode()
    result = parser.parse(
        adapt(profiles, wire, "text/plain", "openssh", "authentication")
    )
    assert result.status is ParseStatus.PARSED
    assert result.parsed_record.data == {
        "timestamp_text": "Jan  7 13:02:09",
        "hostname": "fixture-host",
        "pid": 1,
        "program": "sshd",
        "result": "Accepted",
        "method": method,
        "user": "fixture",
        "address": address,
        "port": 12345,
    }
    assert result.parsed_record.original_event_type == "ssh_login_accepted"
    assert result.parsed_record.raw_record.raw_payload == wire


@pytest.mark.parametrize(
    ("message", "code"),
    [
        (
            "Accepted publickey for fixture without peer",
            ParseErrorCode.UNSUPPORTED_RECORD_TYPE,
        ),
        (
            "Failed password for fixture from 192.0.2.1 port 12 ssh2",
            ParseErrorCode.UNSUPPORTED_RECORD_TYPE,
        ),
        (
            "Accepted hostbased for fixture from 192.0.2.1 port 12 ssh2",
            ParseErrorCode.UNSUPPORTED_RECORD_TYPE,
        ),
        (
            "Accepted publickey for fixture from 192.0.2.1 port 9223372036854775808 ssh2",
            ParseErrorCode.INVALID_CAPTURE_VALUE,
        ),
        (
            "Accepted publickey for fixture from 192.0.2.1 port 12 ssh2\ntrailing",
            ParseErrorCode.UNSUPPORTED_RECORD_TYPE,
        ),
    ],
)
def test_ssh_rejects_bad_syntax_other_types_and_invalid_capture(setup, message, code):
    profiles, _, parser = setup
    raw = f"Jan 21 13:02:09 fixture-host sshd[123]: {message}\n".encode()
    assert_error(
        parser.parse(adapt(profiles, raw, "text/plain", "openssh", "authentication")),
        ParseStatus.REJECTED,
        code,
    )


@pytest.mark.parametrize(
    "data", [{"codename": "fixture"}, {"real": {}, "swap": {}}, {"arbitrary": "object"}]
)
def test_ansible_rejects_fragments_and_unrelated_objects(setup, data):
    profiles, _, parser = setup
    assert_error(
        parser.parse(
            adapt(
                profiles,
                json.dumps(data).encode(),
                "application/json",
                "ansible",
                "host-inventory",
            )
        ),
        ParseStatus.REJECTED,
        ParseErrorCode.INVALID_RECORD_STRUCTURE,
    )


@pytest.mark.parametrize(
    ("family", "config_id", "code"),
    [
        ("structured", "absent", ParseErrorCode.PARSER_CONFIG_NOT_FOUND),
        ("structured", None, ParseErrorCode.PARSER_CONFIG_NOT_FOUND),
        (
            "structured",
            "openssh.auth.accepted",
            ParseErrorCode.PARSER_CONFIG_FAMILY_MISMATCH,
        ),
        ("unregistered", None, ParseErrorCode.PARSER_NOT_FOUND),
    ],
)
def test_invalid_route_is_visible_in_preflight_and_parse(
    setup, tmp_path, family, config_id, code
):
    _, configs, _ = setup
    profiles = ProfileRegistry()
    parser = ParserService(
        ParserRegistry.defaults(), configs, routes=(fixture_route(family, config_id),)
    )
    assert [issue.error_code for issue in parser.preflight()] == [code]
    adapted = adapt(
        profiles, b"{}", "application/json", "fixture-producer", "fixture-type"
    )
    assert_error(parser.parse(adapted), ParseStatus.CONFIGURATION_ERROR, code)


def test_wrong_kind_route_is_visible_in_preflight_and_parse(setup, tmp_path):
    _, configs, _ = setup
    profiles = ProfileRegistry()
    parser = ParserService(
        ParserRegistry.defaults(),
        configs,
        routes=(fixture_route("text", "openssh.auth.accepted"),),
    )
    assert [issue.error_code for issue in parser.preflight()] == [
        ParseErrorCode.PAYLOAD_KIND_MISMATCH
    ]
    adapted = adapt(
        profiles, b"{}", "application/json", "fixture-producer", "fixture-type"
    )
    assert_error(
        parser.parse(adapted),
        ParseStatus.REJECTED,
        ParseErrorCode.PAYLOAD_KIND_MISMATCH,
    )


def test_new_source_reuses_registered_handler_using_config_only(setup, tmp_path):
    _, configs, _ = setup
    test_config = tmp_path / "config.json"
    test_config.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "config_id": "fixture.inbox",
                "version": "1.0.0",
                "family": "structured",
                "record_kind": "physical_record",
                "rules": {
                    "rule_id": "fixture.inbox.stored",
                    "required_paths": [
                        {"pointer": "/details/count", "value_type": "integer"}
                    ],
                    "equals": [{"pointer": "/state", "value": "stored"}],
                    "original_event_type": "fixture-observed",
                },
            }
        ),
        encoding="utf-8",
    )
    fixture_configs = ParserConfigRegistry.from_directory(tmp_path)
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    write_profile(
        profiles_dir,
        adaptation={"payload_pointer": "/item", "output_kind": "JSON_OBJECT"},
    )
    profiles = ProfileRegistry.from_directory(profiles_dir)
    service = ParserService(
        ParserRegistry.defaults(),
        ParserConfigRegistry((*configs.configs, *fixture_configs.configs)),
        routes=(fixture_route(config_id="fixture.inbox"),),
    )
    assert service.preflight() == ()
    wire = b'{"item":{"details":{"count":2},"state":"stored"},"wrapper":true}'
    adapted = adapt(
        profiles, wire, "application/json", "fixture-producer", "fixture-type"
    )
    before = deepcopy(adapted.adapted_record.decoded.payload.value)
    parsed = service.parse(adapted).parsed_record
    assert parsed.data == {"details": {"count": 2}, "state": "stored"}
    assert parsed.original_event_type == "fixture-observed"
    assert parsed.evidence.original_event_type_rule == "fixture.inbox.stored"
    assert parsed.provenance.payload_pointer == "/item"
    assert (
        parsed.parser_config_reference is fixture_configs.get("fixture.inbox").reference
    )
    assert parsed.raw_record.raw_payload == wire
    parsed.data["details"]["count"] = 3
    assert adapted.adapted_record.decoded.payload.value == before
