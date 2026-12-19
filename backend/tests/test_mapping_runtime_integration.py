import json
import runpy
from copy import deepcopy
from dataclasses import replace
from zoneinfo import ZoneInfo

import pytest
from test_mapping_input_builder import (
    FACTS,
    FLOW,
    context,
    pipeline,
    producer_evidence,
    scope,
    time_evidence,
    without_recognized_producer,
)

from soc_graphrag.cdm_core.contracts import MappingExecutionResult, RuleIndex
from soc_graphrag.cdm_core.resources import WORKSPACE_ROOT
from soc_graphrag.cdm_core.schema_snapshot import load_schema
from soc_graphrag.modules.normalization.decoder.models import PayloadKind
from soc_graphrag.modules.normalization.mapping import MappingRegistry, MappingService
from soc_graphrag.modules.normalization.mapping.registry import MAPPING_DIRECTORY
from soc_graphrag.modules.normalization.mapping_input import (
    BuildStatus,
    MappingInputBuilder,
)
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
)
from soc_graphrag.modules.normalization.parsers.models import ParserRoute

parser_fixture = pipeline
VERIFY = runpy.run_path(str(WORKSPACE_ROOT / "scripts/verify-mapping-runtime.py"))


@pytest.fixture(scope="module")
def registry():
    return MappingRegistry.from_directory(allow_draft=True, schema=load_schema())


def built_for(parsed, **values):
    build = MappingInputBuilder().build(parsed, context(**values))
    assert build.status is BuildStatus.BUILT
    return build


def writes(execution):
    return {write.target_path: write.value for write in execution.staged_writes}


def config(relative="suricata/flow.yaml"):
    return json.loads((MAPPING_DIRECTORY / relative).read_bytes())


def save(directory, doc, filename="fixture.yaml"):
    path = directory / filename
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("token", "protocol"), [("TCP", 6), ("UDP", 17), ("IPv6-ICMP", 58)]
)
def test_suricata_executes_native_rules_without_mutation(
    registry,
    parser_fixture,
    token,
    protocol,
):
    raw = json.loads(FLOW)
    raw.update(proto=token, src_ip="2001:0DB8:0:0::1", src_port=1800, dest_port=443)
    parsed = parser_fixture("suricata", json.dumps(raw).encode())
    built = built_for(parsed)
    wire = built.mapping_input.model_dump()
    source = deepcopy(parsed.parsed_record.data)
    service = MappingService(registry)
    first = service.map(built)
    second = service.map(built)
    assert first == second
    result = first.execution
    assert isinstance(result, MappingExecutionResult)
    assert result.status == "MAPPED" and result.committable
    assert first.classification.status == "CLASSIFIED"
    selected = first.classification.selected_mapping_ref
    assert result.mapping_ref == selected == registry.get_prepared(selected).reference
    assert selected.mapping_version == "0.2.0"
    assert (
        selected.config_sha256
        == "302ccf1bcb6234d5ed05a8ae22aebdacccbdd5188d6e8a3dfa3ba08c53a773c7"
    )
    expected = {
        "severity_id": 0,
        "connection_info.direction_id": 0,
        "time": 1642723200000,
        "start_time": 1642723200000,
        "end_time": 1642723201000,
        "src_endpoint.ip": "2001:db8::1",
        "dst_endpoint.ip": "2001:db8::2",
        "connection_info.protocol_num": protocol,
        "cumulative_traffic.bytes": 2,
        "cumulative_traffic.packets": 1,
    }
    if protocol != 58:
        expected.update({"src_endpoint.port": 1800, "dst_endpoint.port": 443})
    assert writes(result) == expected
    traces = {trace.rule_id: trace for trace in result.rule_trace}
    assert traces["S6"].outcome == ("SKIPPED" if protocol == 58 else "STAGED")
    assert traces["S8"].provenance[0].transform_id == "enum_lookup"
    assert traces["S9"].source_refs == (
        "record#/flow/bytes_toserver",
        "record#/flow/bytes_toclient",
    )
    assert result.mapping_issues == ()
    assert all(required.state == "PRESENT" for required in result.required_targets)
    assert result.provenance.raw_refs == tuple(built.mapping_input.provenance.raw_refs)
    assert result.provenance.processing_run_id == "fixture-run"
    assert result.provenance.processing_unit_id == "fixture-unit"
    assert (
        result.provenance.environment_id
        == built.mapping_input.source_context.environment_id
    )
    assert result.provenance.source_id == built.mapping_input.source_context.source_id
    assert first.schema_sha256 == registry.schema.sha256
    assert (
        "enum_lookup",
        traces["S8"].provenance[0].revision,
    ) in result.provenance.transform_revisions
    assert built.mapping_input.model_dump() == wire
    assert parsed.parsed_record.data == source


@pytest.mark.parametrize("trusted", [False, True])
def test_ssh_maps_attested_fields_and_never_guesses_time(
    registry,
    parser_fixture,
    trusted,
):
    parsed = parser_fixture("openssh")
    time = (
        time_evidence(parsed.parsed_record, year=2022, iana_zone="Europe/Vienna")
        if trusted
        else None
    )
    build = built_for(parsed, time=time)
    service = MappingService(
        registry, time_zones={"Europe/Vienna": ZoneInfo("Europe/Vienna")}
    )
    outcome = service.map(build)
    result = outcome.execution
    assert outcome.classification.status == "CLASSIFIED"
    expected = {
        "severity_id": 0,
        "status_id": 1,
        "service.name": "sshd",
        "user.name": "fixture",
        "src_endpoint.ip": "192.0.2.5",
        "src_endpoint.port": 1010,
    }
    if trusted:
        expected["time"] = 1641556929000
        assert result.status == "MAPPED"
        assert result.mapping_issues == ()
    else:
        assert result.status == "MISSING_DATA" and not result.committable
        assert {issue.code for issue in result.mapping_issues} == {
            "INPUT_MISSING",
            "REQUIRED_TARGET_MISSING",
        }
        assert {
            field.target_path: field.state for field in result.required_targets
        } == {
            "time": "MISSING",
            "user.name": "PRESENT",
            "src_endpoint.ip": "PRESENT",
        }
        assert any(
            issue.code == "TRUSTED_SYSLOG_TIME_MISSING"
            for issue in outcome.input_issues
        )
    assert writes(result) == expected
    assert [(entry.key, entry.value) for entry in result.unmapped_entries] == [
        ("openssh_auth_method", "password"),
        ("openssh_sshd_pid", 1),
        ("openssh_observed_hostname", "fixture-host"),
    ]
    assert build.mapping_input.parsed_record.data["timestamp_text"] == "Jan  7 13:02:09"


def test_ansible_maps_native_fields_and_stages_inventory(
    registry,
    parser_fixture,
):
    facts = json.loads(FACTS)
    facts["default_ipv4"].update(interface="fixture0", macaddress="02:00:00:00:00:0A")
    parsed = parser_fixture("ansible", json.dumps(facts).encode())
    built = built_for(parsed)
    outcome = MappingService(registry).map(built)
    result = outcome.execution
    assert result.status == "MAPPED"
    assert writes(result) == {
        "severity_id": 0,
        "device.type_id": 0,
        "time": 1641560529000,
        "device.hostname": "fixture",
        "device.ip": "192.0.2.1",
        "device.mac": "02:00:00:00:00:0a",
        "device.os.name": "fixture-os",
        "device.os.type_id": 200,
        "device.os.version": "1",
    }
    assert built.mapping_input.parsed_record.data == facts
    mac = next(trace for trace in result.rule_trace if trace.rule_id == "A4")
    assert "record#/default_ipv4/macaddress" in mac.source_refs
    assert parsed.parsed_record.data == facts


@pytest.mark.parametrize(
    ("mode", "status"),
    [
        ("no-evidence", "SOURCE_UNVERIFIED"),
        ("no-match", "NO_MATCH"),
        ("ambiguous", "RULE_CONFLICT"),
        ("bad-container", "INPUT_INVALID"),
    ],
)
def test_nonclassified_never_invokes_runtime(
    registry,
    parser_fixture,
    tmp_path,
    monkeypatch,
    mode,
    status,
):
    parsed = parser_fixture("suricata")
    built = built_for(parsed)
    doc = config()
    if mode == "no-evidence":
        built = MappingInputBuilder().build(
            without_recognized_producer(parsed), context()
        )
    elif mode == "no-match":
        doc["match"]["when"][0]["value"] = "other"
    elif mode == "ambiguous":
        save(tmp_path, doc)
        doc["identity"]["mapping_id"] = "fixture.overlap"
        doc["match"]["priority"] = 20
    else:
        doc["match"]["when"][0]["ref"] = "record#/proto/invalid"
    save(tmp_path, doc, "second.yaml")
    service = MappingService(
        MappingRegistry.from_directory(
            tmp_path, allow_draft=True, schema=registry.schema
        )
    )
    monkeypatch.setattr(
        service._runtime,
        "execute",
        lambda *_: pytest.fail("Unexpected mapping execution"),
    )
    result = service.map(built)
    assert result.classification.status == status
    assert result.execution is None and result.integration_issue is None


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("payload", "MAPPING_INPUT_CHANGED"),
        ("refs", "RAW_PROVENANCE_MISMATCH"),
        ("source-evidence", "SOURCE_EVIDENCE_MISMATCH"),
        ("producer", "PRODUCER_EVIDENCE_REQUIRED"),
        ("binding", "PRODUCER_EVIDENCE_MISMATCH"),
        ("digest", "PRODUCER_EVIDENCE_MISMATCH"),
        ("time", "TIME_EVIDENCE_MISMATCH"),
    ],
)
def test_mapping_service_blocks_tampered_build(
    registry,
    parser_fixture,
    change,
    code,
):
    parsed = parser_fixture("openssh")
    time = time_evidence(parsed.parsed_record, year=2022, utc_offset="+00:00")
    built = built_for(parsed, time=time)
    if change == "payload":
        built.mapping_input.parsed_record.data["user"] = "mutated"
    elif change == "refs":
        built.mapping_input.provenance.raw_refs[0]["source_id"] = "invalid"
    elif change == "source-evidence":
        built = replace(
            built,
            source_evidence=replace(
                built.source_evidence, input_issues=(*built.issues, object())
            ),
        )
    elif change == "producer":
        built = replace(built, trace=replace(built.trace, producer_attestation=None))
    elif change == "binding":
        built = replace(built, trace=replace(built.trace, source_binding_id=None))
    elif change == "digest":
        changed = producer_evidence(
            parsed.parsed_record,
            scope=scope(parsed.parsed_record, payload_sha256="a" * 64),
        )
        built = replace(built, trace=replace(built.trace, producer_attestation=changed))
    else:
        built = replace(
            built, source_evidence=replace(built.source_evidence, time=None)
        )
    output = MappingService(registry).map(built)
    assert output.classification.status == "INPUT_INVALID"
    assert output.classification.issues[0].code == code
    assert output.execution is None


def test_producer_requires_archived_binding(registry, parser_fixture):
    parsed = parser_fixture("suricata")
    proof = producer_evidence(
        parsed.parsed_record, scope=scope(parsed.parsed_record, binding_id=None)
    )
    built = MappingInputBuilder().build(parsed, context(producer=proof))
    assert built.status is BuildStatus.EVIDENCE_CONFLICT
    outcome = MappingService(registry).map(built)
    assert outcome.classification.issues[0].code == "BUILD_REQUIRED"
    assert outcome.execution is None


@pytest.mark.parametrize(
    ("producer", "class_uid"),
    [("suricata", 4001), ("openssh", 3002), ("ansible", 5001)],
)
def test_maps_recognized_source_without_independent_attestation(
    registry, parser_fixture, producer, class_uid
):
    built = MappingInputBuilder().build(parser_fixture(producer), context())
    result = MappingService(registry).map(built)
    assert result.classification.status == "CLASSIFIED"
    assert result.execution.mapping_ref.class_uid == class_uid
    assert result.execution.committable == (producer != "openssh")
    assert (
        result.preparation.producer_attestation is None
        and result.source_evidence.attribution_refs == ()
    )
    if producer == "openssh":
        assert "time" not in writes(result.execution)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("parser", "PRODUCER_EVIDENCE_REQUIRED"),
        ("semantic", "PRODUCER_EVIDENCE_REQUIRED"),
        ("raw-ref", "RAW_PROVENANCE_MISMATCH"),
        ("digest", "MAPPING_INPUT_CHANGED"),
    ],
)
def test_recognized_source_keeps_integrity_guards(
    registry, parser_fixture, change, expected
):
    built = MappingInputBuilder().build(parser_fixture("openssh"), context())
    trace = built.trace
    if change == "parser":
        trace = replace(
            trace,
            parser_reference=trace.parser_reference.model_copy(
                update={"implementation_id": "fixture.other"}
            ),
        )
    elif change == "semantic":
        trace = replace(
            trace, parsing_evidence=replace(trace.parsing_evidence, matched_rules=())
        )
    elif change == "raw-ref":
        trace = replace(
            trace, raw_reference={**trace.raw_reference, "sha256": "0" * 64}
        )
    else:
        built.mapping_input.parsed_record.data["user"] = "changed"
    result = MappingService(registry).map(replace(built, trace=trace))
    assert result.classification.status == "INPUT_INVALID"
    assert result.classification.issues[0].code == expected
    assert result.execution is None


def test_missing_run_reference_keeps_classification_and_never_falls_back(
    registry,
    parser_fixture,
    monkeypatch,
):
    service = MappingService(registry)
    parsed = parser_fixture("suricata")
    real = service._classifier.classify

    def disagree(wire):
        decision = real(wire)
        forged = decision.selected_mapping_ref.model_copy(
            update={"config_sha256": "0" * 64}
        )
        return decision.model_copy(update={"selected_mapping_ref": forged})

    monkeypatch.setattr(service._classifier, "classify", disagree)
    monkeypatch.setattr(
        service._runtime,
        "execute",
        lambda *_: pytest.fail("Unknown revision was executed"),
    )
    result = service.map(built_for(parsed))
    assert result.classification.status == "CLASSIFIED"
    assert result.integration_issue.code == "MAPPING_REFERENCE_MISMATCH"
    assert result.execution is None


def test_native_invalid_transform_data_and_configuration_errors(
    registry,
    parser_fixture,
):
    broken = json.loads(FLOW)
    broken["src_ip"] = "not-an-ip"
    result = MappingService(registry).map(
        built_for(parser_fixture("suricata", json.dumps(broken).encode()))
    )
    assert result.execution.status == "INVALID_DATA"
    assert any(issue.rule_id == "S4" for issue in result.execution.mapping_issues)
    assert not result.execution.committable
    original = next(
        item for item in registry.mappings if item.producer_type == "suricata"
    )
    bad_prepared = replace(original, _config_snapshot="{}")
    invalid = MappingRegistry(
        registry.schema, (bad_prepared,), RuleIndex((bad_prepared,))
    )
    result = MappingService(invalid).map(built_for(parser_fixture("suricata")))
    assert result.execution.status == "ERROR"
    assert result.execution.mapping_issues[0].code == "INVALID_PREPARED_MAPPING"


def test_transform_conflict_survives_staging_and_file_removal(
    registry,
    parser_fixture,
    tmp_path,
):
    doc = config()
    rule = next(item for item in doc["field_rules"] if item["id"] == "S8")
    rule["inputs"].append("record#/src_ip")
    rule["transforms"].insert(
        0, {"name": "coalesce", "params": {"mode": "require_equal"}}
    )
    doc["quality_policy"]["required_targets"].append("connection_info.protocol_num")
    path = save(tmp_path, doc)
    snapshot = MappingRegistry.from_directory(
        tmp_path, allow_draft=True, schema=registry.schema
    )
    path.unlink()
    result = (
        MappingService(snapshot).map(built_for(parser_fixture("suricata"))).execution
    )
    assert result.status == "CONFLICT"
    assert any(issue.code == "COALESCE_CONFLICT" for issue in result.mapping_issues)
    assert "connection_info.protocol_num" not in writes(result)
    assert writes(result)["src_endpoint.ip"] == "2001:db8::1"


def test_one_producer_selects_two_event_mappings(
    registry,
    parser_fixture,
    tmp_path,
):
    first = parser_fixture("suricata")
    ordinary = built_for(first)
    mapping = config()
    save(tmp_path, mapping)
    mapping["identity"]["mapping_id"] = "fixture.flow_summary"
    mapping["match"]["original_event_type"] = "flow_summary"
    save(tmp_path, mapping, "summary.yaml")
    snapshot = MappingRegistry.from_directory(
        tmp_path, schema=registry.schema, allow_draft=True
    )

    parser = ParserService(
        ParserRegistry.defaults(),
        ParserConfigRegistry.from_directory(
            WORKSPACE_ROOT / "resources/parser_configs"
        ),
        routes=(
            ParserRoute(
                "suricata",
                "flow_summary",
                PayloadKind.JSON_OBJECT,
                "structured",
                "suricata.eve.flow",
                "eve_json",
            ),
        ),
    )
    decoded = first.parsed_record.decoded
    declared = decoded.raw_record.model_copy(update={"log_type_hint": "flow_summary"})
    summary = parser.parse(replace(decoded, raw_record=declared))
    service = MappingService(snapshot)
    results = [service.map(built) for built in (ordinary, built_for(summary))]
    assert [result.classification.producer_type for result in results] == [
        "suricata",
        "suricata",
    ]
    assert [result.execution.mapping_ref.mapping_id for result in results] == [
        "suricata.flow",
        "fixture.flow_summary",
    ]
    assert all(result.execution.status == "MAPPED" for result in results)


def test_two_producers_can_map_to_same_ocsf_class(
    registry,
    parser_fixture,
    tmp_path,
):
    flow = config()
    save(tmp_path, flow)
    facts = config("ansible/host_facts.yaml")
    flow["identity"]["mapping_id"] = "fixture.facts_network"
    flow["match"] = facts["match"]
    flow["field_rules"] = [
        facts["field_rules"][0],
        {
            "id": "F1",
            "inputs": ["record#/fixture_network/source"],
            "to": "src_endpoint.ip",
            "transforms": [{"name": "normalize_ip"}],
        },
        {
            "id": "F2",
            "inputs": ["record#/fixture_network/destination"],
            "to": "dst_endpoint.ip",
            "transforms": [{"name": "normalize_ip"}],
        },
    ]
    flow["unmapped_policy"]["allow"] = []
    save(tmp_path, flow, "alternate.yaml")
    snapshot = MappingRegistry.from_directory(
        tmp_path, schema=registry.schema, allow_draft=True
    )
    sample = json.loads(FACTS)
    sample["fixture_network"] = {"source": "192.0.2.1", "destination": "192.0.2.2"}
    service = MappingService(snapshot)
    results = [
        service.map(built_for(parsed))
        for parsed in (
            parser_fixture("suricata"),
            parser_fixture("ansible", json.dumps(sample).encode()),
        )
    ]
    assert [result.classification.producer_type for result in results] == [
        "suricata",
        "ansible",
    ]
    assert [result.execution.mapping_ref.class_uid for result in results] == [
        4001,
        4001,
    ]
    assert [result.execution.mapping_ref.mapping_id for result in results] == [
        "suricata.flow",
        "fixture.facts_network",
    ]
    assert all(result.execution.status == "MAPPED" for result in results)


def test_verified_real_archive_preserves_attribution_boundary(
    tmp_path, russell_sample, russell_archive
):
    sample, archive = russell_sample, russell_archive
    fixtures, spans = VERIFY["load_verified_archive"](sample, archive)
    result = VERIFY["verify_records"](
        fixtures,
        spans,
        tmp_path / "archive.sqlite3",
        allow_draft=True,
        allow_attribution=True,
    )
    assert result["unchanged_pending"] == 137
    sources = result["sources"]
    assert sources["suricata-01"]["classification"] == {"CLASSIFIED": 100}
    assert sources["suricata-01"]["pipeline"]["BASELINE_CLASSIFIED"] == 100
    assert sum(sources["suricata-01"]["execution"].values()) == 100
    assert sources["ansible-01"]["classification"] == {"CLASSIFIED": 2}
    assert sources["ansible-01"]["issues"]["INVALID_RECORD_STRUCTURE"] == 6
    assert sum(sources["ansible-01"]["execution"].values()) == 2
    assert sources["linux-auth-01"]["classification"] == {"CLASSIFIED": 29}
    assert sources["linux-auth-01"]["execution"] == {"MAPPED": 29}
    assert sources["linux-auth-01"]["attribution"] == {"UNVERIFIED": 29}
    assert sources["linux-auth-01"]["issues"]["TRUSTED_SYSLOG_TIME_MISSING"] == 29
