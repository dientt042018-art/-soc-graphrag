from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_parser_integration import adapt

from soc_graphrag.cdm_core.mapping_engine.evidence_quality import SourceEvidence
from soc_graphrag.cdm_core.mapping_engine.models import MappingInput
from soc_graphrag.modules.normalization.mapping_input import (
    BuildContext,
    BuildStatus,
    MappingInputBuilder,
)
from soc_graphrag.modules.normalization.mapping_input.models import (
    EvidenceScope,
    ProducerAttestation,
    TemporalAttestation,
)
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
)
from soc_graphrag.modules.normalization.parsers.models import (
    ParseErrorCode,
    ParseIssue,
    ParseResult,
    ParseStatus,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry

ROOT = Path(__file__).resolve().parents[2]
FLOW = b'{"event_type":"flow","timestamp":"2022-01-21T00:00:00Z","src_ip":"2001:db8::1","dest_ip":"2001:db8::2","proto":"IPv6-ICMP","flow_id":1,"flow":{"start":"2022-01-21T00:00:00Z","end":"2022-01-21T00:00:01Z","bytes_toserver":0,"bytes_toclient":2,"pkts_toserver":0,"pkts_toclient":1},"extra":[null,false,0]}'
FACTS = b'{"hostname":"fixture","date_time":{"iso8601":"2022-01-07T13:02:09Z","epoch":"unused"},"default_ipv4":{"address":"192.0.2.1","interface":null,"ignore":"private"},"distribution":"fixture-os","distribution_version":"1","system":"Linux"}'


def ssh(timestamp="Jan  7 13:02:09"):
    return (
        timestamp
        + " fixture-host sshd[1]: Accepted password for fixture from 192.0.2.5 port 1010 ssh2\n"
    ).encode()


@pytest.fixture(scope="module")
def pipeline():
    profiles = ProfileRegistry.from_directory(ROOT / "resources/source_profiles")
    configs = ParserConfigRegistry.from_directory(ROOT / "resources/parser_configs")
    parser = ParserService(ParserRegistry.defaults(), configs)

    def parse(producer, raw=None):
        fallback, media, hint = {
            "suricata": (FLOW, "application/json", "network-flow"),
            "openssh": (ssh(), "text/plain", "authentication"),
            "ansible": (FACTS, "application/json", "host-inventory"),
        }[producer]
        result = parser.parse(
            adapt(profiles, raw if raw is not None else fallback, media, producer, hint)
        )
        assert result.status is ParseStatus.PARSED
        return result

    return parse


@pytest.fixture(scope="module")
def builder():
    return MappingInputBuilder()


def context(**values):
    return BuildContext(
        processing_run_id="fixture-run", processing_unit_id="fixture-unit", **values
    )


def scope(parsed, **overrides):
    source = parsed.raw_record.source
    return EvidenceScope(
        **{
            "environment_id": source.environment_id,
            "source_id": source.source_id,
            "binding_id": source.binding_id,
            "raw_record_id": parsed.raw_record_id,
            "payload_sha256": parsed.raw_record.payload_sha256,
            "valid_from": source.received_at - timedelta(seconds=1),
            "valid_until": source.received_at + timedelta(seconds=1),
            **overrides,
        }
    )


def producer_evidence(parsed, **overrides):
    return ProducerAttestation(
        **{
            "scope": scope(parsed),
            "origin": "trusted_internal_caller",
            "producer_type": parsed.producer_candidate,
            "original_event_type": parsed.original_event_type,
            "parser_config_reference": parsed.parser_config_reference,
            "semantic_rule": parsed.evidence.original_event_type_rule,
            "references": ("fixture:producer-claim",),
            **overrides,
        }
    )


def time_evidence(parsed, **overrides):
    return TemporalAttestation(
        **{
            "scope": scope(parsed),
            "origin": "manifest",
            "references": ("fixture:time-claim",),
            **overrides,
        }
    )


def test_builds_real_contract_keep_sidecar_and_input_separate(builder, pipeline):
    parsed = pipeline("suricata")
    record = parsed.parsed_record
    raw_before = record.raw_record.model_dump()
    data_before = deepcopy(record.data)
    result = builder.build(parsed, context())
    assert result.status is BuildStatus.BUILT
    value = result.mapping_input
    evidence = result.source_evidence
    assert isinstance(value, MappingInput)
    assert isinstance(evidence, SourceEvidence)
    assert evidence.context is value.source_context
    assert evidence.provenance is value.provenance
    assert evidence.input_issues == result.issues
    assert value.parsed_record.data == data_before
    assert value.parsed_record.data["proto"] == "IPv6-ICMP"
    assert value.parsed_record.data["extra"] == [None, False, 0]
    assert "src_port" not in value.parsed_record.data
    assert value.source_context.source_type == "eve_json"
    assert value.source_context.source_type != record.raw_record.source.source_type_hint
    assert value.source_context.original_event_type == "flow"
    assert "producer_type" not in value.source_context.model_fields_set
    assert value.provenance.processing_run_id == "fixture-run"
    assert value.provenance.processing_unit_id == "fixture-unit"
    expected_ref = {
        "kind": "cdm.raw.record.v1",
        "raw_record_id": str(record.raw_record_id),
        "environment_id": str(record.raw_record.source.environment_id),
        "source_id": str(record.raw_record.source.source_id),
        "sha256": record.raw_record.payload_sha256,
        "adaptation_pointer": "",
    }
    assert value.provenance.raw_refs == [result.trace.raw_reference] == [expected_ref]
    assert result.trace.profile_reference is record.profile_reference
    assert result.trace.parser_reference is record.parser_reference
    assert result.trace.parser_config_reference is record.parser_config_reference
    assert result.trace.parsing_evidence is record.evidence
    assert result.issues[0].code == "PRODUCER_EVIDENCE_MISSING"
    value.parsed_record.data["flow"]["pkts_toserver"] = 21
    assert record.data == data_before
    assert record.raw_record.model_dump() == raw_before


@pytest.mark.parametrize(
    ("producer", "source_type"),
    [
        ("suricata", "eve_json"),
        ("openssh", "syslog_text"),
        ("ansible", "gathered_facts_json"),
    ],
)
def test_accepts_only_deliberate_scoped_attribution(
    builder, pipeline, producer, source_type
):
    parsed = pipeline(producer)
    attestation = producer_evidence(parsed.parsed_record)
    result = builder.build(parsed, context(producer=attestation))
    assert result.status is BuildStatus.BUILT
    assert result.mapping_input.source_context.producer_type == producer
    assert result.mapping_input.source_context.source_type == source_type
    assert result.source_evidence.attribution_refs == attestation.references
    assert all(issue.code != "PRODUCER_EVIDENCE_MISSING" for issue in result.issues)


@pytest.mark.parametrize(
    "field",
    [
        "environment_id",
        "source_id",
        "binding_id",
        "raw_record_id",
        "payload_sha256",
        "expired",
        "starts_later",
        "semantic",
        "config",
        "producer",
        "event_type",
    ],
)
def test_mismatched_attribution_blocks_without_partial_output(builder, pipeline, field):
    parsed = pipeline("suricata")
    record = parsed.parsed_record
    if field == "semantic":
        claim = producer_evidence(record, semantic_rule="fixture.invalid")
    elif field == "config":
        config = record.parser_config_reference.model_copy(update={"sha256": "0" * 64})
        claim = producer_evidence(record, parser_config_reference=config)
    elif field == "producer":
        claim = producer_evidence(record, producer_type="openssh")
    elif field == "event_type":
        claim = producer_evidence(record, original_event_type="ssh_login_accepted")
    elif field == "expired":
        claim = producer_evidence(
            record,
            scope=scope(record, valid_until=record.raw_record.source.received_at),
        )
    elif field == "starts_later":
        start = record.raw_record.source.received_at + timedelta(seconds=1)
        claim = producer_evidence(
            record,
            scope=scope(
                record, valid_from=start, valid_until=start + timedelta(seconds=1)
            ),
        )
    else:
        claim = producer_evidence(
            record,
            scope=scope(
                record, **{field: "0" * 64 if field == "payload_sha256" else uuid4()}
            ),
        )
    result = builder.build(parsed, context(producer=claim))
    assert result.status is BuildStatus.EVIDENCE_CONFLICT
    assert result.mapping_input is result.source_evidence is result.trace is None
    assert [(issue.code, issue.kind) for issue in result.issues] == [
        ("PRODUCER_EVIDENCE_CONFLICT", "CONFLICT")
    ]


def test_required_context_and_evidence_references(pipeline):
    parsed = pipeline("suricata").parsed_record
    with pytest.raises(ValidationError):
        context(producer=producer_evidence(parsed, references=()))
    with pytest.raises(ValidationError):
        producer_evidence(parsed, references=(" ",))
    with pytest.raises(ValidationError):
        BuildContext(processing_run_id=" ", processing_unit_id="fixture")
    with pytest.raises(ValidationError):
        time_evidence(parsed, year=True)


def test_missing_semantic_evidence_cannot_emit_event_type(builder, pipeline):
    parsed = pipeline("suricata")
    record = parsed.parsed_record
    weak = replace(
        parsed,
        parsed_record=replace(record, evidence=replace(record.evidence, field_refs=())),
    )
    result = builder.build(weak, context())
    assert result.status is BuildStatus.BUILT
    assert result.mapping_input.source_context.original_event_type is None
    assert {issue.code for issue in result.issues} == {
        "EVENT_TYPE_EVIDENCE_MISSING",
        "PRODUCER_EVIDENCE_MISSING",
    }


def test_ssh_without_time_preserves_text_and_records_gap(builder, pipeline):
    result = builder.build(pipeline("openssh"), context())
    assert result.status is BuildStatus.BUILT
    assert (
        result.mapping_input.parsed_record.data["timestamp_text"] == "Jan  7 13:02:09"
    )
    assert result.mapping_input.source_context.trusted_time_context is None
    assert result.source_evidence.time is None
    assert {issue.code for issue in result.issues} == {
        "PRODUCER_EVIDENCE_MISSING",
        "TRUSTED_SYSLOG_TIME_MISSING",
    }


@pytest.mark.parametrize(
    ("timestamp", "parameters", "wanted"),
    [
        ("Jan  7 13:02:09", {"year": 2022, "utc_offset": "+07:00"}, BuildStatus.BUILT),
        (
            "Nov  3 01:30:00",
            {
                "year": 2024,
                "iana_zone": "America/New_York",
                "fold": 1,
                "fold_references": ("fixture:fold",),
            },
            BuildStatus.BUILT,
        ),
        (
            "Nov  3 01:30:00",
            {"year": 2024, "iana_zone": "America/New_York"},
            BuildStatus.INVALID_INPUT,
        ),
        (
            "Mar 10 02:30:00",
            {"year": 2024, "iana_zone": "America/New_York"},
            BuildStatus.EVIDENCE_CONFLICT,
        ),
        (
            "Jan  7 13:02:09",
            {"year": 2022, "utc_offset": "+99:00"},
            BuildStatus.INVALID_INPUT,
        ),
        (
            "Jan  7 13:02:09",
            {"year": 2022, "utc_offset": "+00:00", "iana_zone": "UTC"},
            BuildStatus.INVALID_INPUT,
        ),
        (
            "Jan  7 13:02:09",
            {"year": 2022, "utc_offset": "Z", "fold": 0},
            BuildStatus.INVALID_INPUT,
        ),
        ("Jan  7 13:02:09", {"utc_offset": "Z"}, BuildStatus.INVALID_INPUT),
        (
            "Jan  7 13:02:09",
            {"year": 2022, "iana_zone": "Invalid/Zone"},
            BuildStatus.INVALID_INPUT,
        ),
    ],
)
def test_ssh_time_scope_offset_zone_and_fold(
    builder, pipeline, timestamp, parameters, wanted
):
    parsed = pipeline("openssh", ssh(timestamp))
    result = builder.build(
        parsed, context(time=time_evidence(parsed.parsed_record, **parameters))
    )
    assert result.status is wanted
    if wanted is BuildStatus.BUILT:
        assert (
            result.source_evidence.time.context
            == result.mapping_input.source_context.trusted_time_context
        )
        assert result.source_evidence.time.ambiguous_local_time == (
            "fold" in parameters
        )
        assert result.mapping_input.parsed_record.data["timestamp_text"] == timestamp
    else:
        assert result.mapping_input is result.source_evidence is None


def test_time_scope_and_snapshot_consistency(builder, pipeline):
    parsed = pipeline("ansible")
    record = parsed.parsed_record
    valid = time_evidence(
        record,
        origin="collection_system",
        snapshot_time_iso8601="2022-01-07T20:02:09+07:00",
    )
    result = builder.build(parsed, context(time=valid))
    assert result.status is BuildStatus.BUILT
    assert result.source_evidence.time.origin == "collection_system"
    bad_time = time_evidence(
        record,
        origin="collection_system",
        snapshot_time_iso8601="2022-01-07T14:41:09+00:98",
    )
    invalid = builder.build(parsed, context(time=bad_time))
    assert invalid.status is BuildStatus.INVALID_INPUT
    assert invalid.issues[-1].code == "INVALID_TIME_EVIDENCE"
    for evidence in (
        time_evidence(
            record,
            origin="collection_system",
            snapshot_time_iso8601="2022-01-07T13:02:10Z",
        ),
        time_evidence(
            record,
            origin="collection_system",
            snapshot_time_iso8601="2022-01-07T13:02:09Z",
            scope=scope(record, binding_id=uuid4()),
        ),
    ):
        result = builder.build(parsed, context(time=evidence))
        assert result.status is BuildStatus.EVIDENCE_CONFLICT
        assert result.issues[-1].code == "TIME_EVIDENCE_CONFLICT"


def test_ansible_aliases_are_minimal_preserve_null_and_keep_trace(builder, pipeline):
    parsed = pipeline("ansible")
    native = parsed.parsed_record.data
    result = builder.build(parsed, context())
    assert result.status is BuildStatus.BUILT
    projected = result.mapping_input.parsed_record.data
    assert projected["ansible_hostname"] == "fixture"
    assert projected["ansible_date_time"] == {"iso8601": "2022-01-07T13:02:09Z"}
    assert projected["ansible_default_ipv4"] == {
        "address": "192.0.2.1",
        "interface": None,
    }
    assert "macaddress" not in projected["ansible_default_ipv4"]
    assert "ansible_default_ipv4" not in native
    traces = result.trace.aliases
    assert len(traces) == 7
    assert all(trace.raw_reference == result.trace.raw_reference for trace in traces)
    assert all(
        trace.alias_reference == result.trace.alias_reference for trace in traces
    )
    assert any(
        trace.source_pointer == "/default_ipv4/interface"
        and trace.destination_pointer == "/ansible_default_ipv4/interface"
        for trace in traces
    )


@pytest.mark.parametrize(
    "alias",
    [
        b',"ansible_hostname":null',
        b',"ansible_default_ipv4":false',
        b',"ansible_default_ipv4":{"interface":false}',
    ],
)
def test_alias_conflict_never_overwrites_or_publishes(builder, pipeline, alias):
    parsed = pipeline("ansible", FACTS[:-1] + alias + b"}")
    before = deepcopy(parsed.parsed_record.data)
    result = builder.build(parsed, context())
    assert result.status is BuildStatus.EVIDENCE_CONFLICT
    assert result.mapping_input is result.source_evidence is result.trace is None
    assert result.issues[-1].code == "ANSIBLE_FACT_ALIAS_CONFLICT"
    assert result.issues[-1].kind == "CONFLICT"
    assert parsed.parsed_record.data == before


def test_existing_matching_alias_traces_without_overwrite(builder, pipeline):
    parsed = pipeline("ansible", FACTS[:-1] + b',"ansible_hostname":"fixture"}')
    result = builder.build(parsed, context())
    assert result.status is BuildStatus.BUILT
    assert (
        next(
            trace
            for trace in result.trace.aliases
            if trace.source_pointer == "/hostname"
        ).action
        == "matched"
    )


def test_upstream_failure_and_unknown_route(builder, pipeline):
    failed = ParseResult(
        ParseStatus.REJECTED, error_code=ParseErrorCode.INVALID_RECORD_STRUCTURE
    )
    result = builder.build(failed, context())
    assert result.status is BuildStatus.UPSTREAM_FAILED
    assert result.mapping_input is None
    parsed = pipeline("suricata")
    record = replace(parsed.parsed_record, parser_config_reference=None)
    result = builder.build(replace(parsed, parsed_record=record), context())
    assert result.status is BuildStatus.CONFIGURATION_ERROR
    assert result.issues[-1].code == "SOURCE_CHANNEL_NOT_CONFIGURED"


def test_upstream_issue_and_invalid_cdm_input(builder, pipeline):
    parsed = pipeline("suricata")
    record = parsed.parsed_record
    with_issue = replace(
        parsed, parsed_record=replace(record, issues=(ParseIssue(code="fixture.note"),))
    )
    result = builder.build(with_issue, context())
    assert result.source_evidence.input_issues[0].code == "PARSER_FIXTURE_NOTE"
    assert result.source_evidence.input_issues[0].kind == "WARNING"
    invalid = replace(
        parsed, parsed_record=replace(record, data={"invalid": float("inf")})
    )
    failed = builder.build(invalid, context())
    assert failed.status is BuildStatus.INVALID_INPUT
    assert failed.issues[-1].code == "INVALID_MAPPING_INPUT"
