import json
import runpy
from copy import deepcopy
from pathlib import Path

import pytest
from test_mapping_input_builder import (
    FACTS,
    FLOW,
    pipeline,
    time_evidence,
    without_parsed_fields,
)
from test_mapping_runtime_integration import built_for, config, save

from soc_graphrag.cdm_core.contracts import (
    ClassificationEngine,
    CoreEventBuildResult,
    MappingRuntime,
)
from soc_graphrag.cdm_core.resources import WORKSPACE_ROOT
from soc_graphrag.modules.normalization.event_builder import EventBuilderService
from soc_graphrag.modules.normalization.mapping import MappingRegistry, MappingService

parser_fixture = pipeline
VERIFY = runpy.run_path(str(WORKSPACE_ROOT / "scripts/verify-event-builder.py"))


@pytest.fixture(scope="module")
def snapshot():
    return MappingRegistry.from_directory(allow_draft=True)


@pytest.mark.parametrize(
    ("producer", "expected"),
    [
        (
            "suricata",
            {
                "class_uid": 4001,
                "category_uid": 4,
                "activity_id": 6,
                "type_uid": 400106,
                "metadata": {"version": "1.7.0", "product": {"name": "Suricata"}},
                "severity_id": 0,
                "time": 1642723200000,
                "start_time": 1642723200000,
                "end_time": 1642723201000,
                "src_endpoint": {"ip": "2001:db8::1"},
                "dst_endpoint": {"ip": "2001:db8::2"},
                "connection_info": {"direction_id": 0, "protocol_num": 58},
                "cumulative_traffic": {"bytes": 2, "packets": 1},
                "unmapped": {"suricata_flow_id": "1"},
            },
        ),
        (
            "openssh",
            {
                "class_uid": 3002,
                "category_uid": 3,
                "activity_id": 1,
                "type_uid": 300201,
                "metadata": {"version": "1.7.0", "product": {"name": "OpenSSH sshd"}},
                "time": 1641560529000,
                "severity_id": 0,
                "status_id": 1,
                "service": {"name": "sshd"},
                "user": {"name": "fixture"},
                "src_endpoint": {"ip": "192.0.2.5", "port": 1010},
                "unmapped": {
                    "openssh_auth_method": "password",
                    "openssh_sshd_pid": 1,
                    "openssh_observed_hostname": "fixture-host",
                },
            },
        ),
        (
            "ansible",
            {
                "class_uid": 5001,
                "category_uid": 5,
                "activity_id": 2,
                "type_uid": 500102,
                "metadata": {"version": "1.7.0", "product": {"name": "Ansible"}},
                "time": 1641560529000,
                "severity_id": 0,
                "device": {
                    "type_id": 0,
                    "hostname": "fixture",
                    "ip": "192.0.2.1",
                    "mac": "02:00:00:00:00:0a",
                    "os": {"name": "fixture-os", "type_id": 200, "version": "1"},
                },
            },
        ),
    ],
)
def test_three_candidate_classes_and_provenance(
    snapshot, parser_fixture, producer, expected
):
    raw = None
    if producer == "ansible":
        facts = json.loads(FACTS)
        facts["default_ipv4"].update(
            interface="fixture0", macaddress="02:00:00:00:00:0A"
        )
        raw = json.dumps(facts).encode()
    parsed = parser_fixture(producer, raw)
    attestation = (
        time_evidence(parsed.parsed_record, year=2022, utc_offset="+00:00")
        if producer == "openssh"
        else None
    )
    build = built_for(parsed, time=attestation)
    before = build.mapping_input.model_dump()
    mapped = MappingService(snapshot).map(build)
    result = EventBuilderService(snapshot).build(mapped)

    assert isinstance(result.native, CoreEventBuildResult)
    assert result.candidate_event == expected
    assert result.native.schema_validation_status == "NOT_RUN"
    assert result.native.evidence_quality_status == "NOT_ASSESSED"
    assert result.event_build_status == "BUILT"
    assert result.processing_status == "PENDING_VALIDATION"
    assert result.event_build_issues == ()
    execution = mapped.execution
    assert result.native.mapping_result is execution
    assert result.mapping.execution.rule_trace == execution.rule_trace
    assert result.mapping.source_evidence is build.source_evidence
    assert result.mapping.preparation is build.trace
    assert result.mapping.schema_sha256 == snapshot.schema.sha256
    assert result.provenance.mapping_ref == mapped.classification.selected_mapping_ref
    assert (
        result.provenance.config_sha256
        == mapped.prepared_mapping.reference.config_sha256
    )
    assert result.provenance.schema_version == "1.7.0"
    assert result.provenance.raw_refs == tuple(build.mapping_input.provenance.raw_refs)
    assert result.provenance.processing_run_id == "fixture-run"
    assert result.provenance.processing_unit_id == "fixture-unit"
    assert (
        result.provenance.transform_revisions
        == execution.provenance.transform_revisions
    )
    if producer == "ansible":
        assert build.mapping_input.parsed_record.data == parsed.parsed_record.data
    assert build.mapping_input.model_dump() == before


@pytest.mark.parametrize("status", ["MISSING_DATA", "INVALID_DATA", "CONFLICT"])
def test_actual_blocked_mapping_never_builds_candidate(
    snapshot, parser_fixture, tmp_path, status
):
    if status == "MISSING_DATA":
        parsed = without_parsed_fields(parser_fixture("openssh"), "user")
    elif status == "INVALID_DATA":
        raw = json.loads(FLOW)
        raw["src_ip"] = "not-an-ip"
        parsed = parser_fixture("suricata", json.dumps(raw).encode())
    else:
        doc = config()
        rule = next(item for item in doc["field_rules"] if item["id"] == "S8")
        rule["inputs"].append("record#/src_ip")
        rule["transforms"].insert(
            0, {"name": "coalesce", "params": {"mode": "require_equal"}}
        )
        doc["quality_policy"]["required_targets"].append("connection_info.protocol_num")
        save(tmp_path, doc)
        snapshot = MappingRegistry.from_directory(
            tmp_path, allow_draft=True, schema=snapshot.schema
        )
        parsed = parser_fixture("suricata")
    mapped = MappingService(snapshot).map(built_for(parsed))
    assert mapped.execution.status == status
    assert mapped.execution.staged_writes and mapped.execution.mapping_issues
    result = EventBuilderService(snapshot).build(mapped)
    assert result.processing_status == "HOLD"
    assert result.event_build_issues[0].code == "MAPPING_NOT_COMMITTABLE"
    assert result.mapping.execution is mapped.execution
    assert result.native is None and result.candidate_event is None


def test_arrays_detached_and_build_does_not_reexecute(
    snapshot, parser_fixture, tmp_path, monkeypatch
):
    doc = config()
    doc["field_rules"] += [
        {
            "id": "labels",
            "for_each": "record#/labels",
            "to": "metadata.labels",
            "fields": [{"id": "label", "inputs": ["item#"], "to": "."}],
        },
        {
            "id": "extensions",
            "for_each": "record#/extensions",
            "to": "metadata.extensions",
            "fields": [
                {"id": "version", "inputs": ["item#/version"], "to": "version"},
                {"id": "name", "inputs": ["item#/name"], "to": "name"},
            ],
        },
    ]
    path = save(tmp_path, doc)
    snapshot = MappingRegistry.from_directory(
        tmp_path, allow_draft=True, schema=snapshot.schema
    )
    fixture = json.loads(FLOW)
    fixture.update(
        labels=["b", "", "a"],
        extensions=[
            {"name": "fixture", "version": "1"},
            {"name": "fixture", "version": "2"},
        ],
    )
    build = built_for(parser_fixture("suricata", json.dumps(fixture).encode()))
    mapped = MappingService(snapshot).map(build)
    raw_event = build.mapping_input.model_dump()
    staged = deepcopy(mapped.execution.staged_writes)
    config_before = mapped.prepared_mapping.config.model_dump()
    service = EventBuilderService(snapshot)
    path.unlink()

    def forbidden(*args, **kwargs):
        pytest.fail("Building candidates must not load files, classify, or map")

    with monkeypatch.context() as guard:
        guard.setattr(ClassificationEngine, "classify", forbidden)
        guard.setattr(MappingRuntime, "execute", forbidden)
        guard.setattr(Path, "open", forbidden)
        first = service.build(mapped)
        second = service.build(mapped)

    assert (
        first.event_build_status == "BUILT"
        and first.candidate_event == second.candidate_event
    )
    metadata = first.candidate_event["metadata"]
    assert metadata["labels"] == ["b", "", "a"]
    assert metadata["extensions"] == fixture["extensions"]
    metadata["extensions"][0]["name"] = "changed"
    metadata["labels"].append("extra")
    assert second.candidate_event["metadata"]["extensions"] == fixture["extensions"]
    assert mapped.execution.staged_writes == staged
    assert build.mapping_input.model_dump() == raw_event
    assert mapped.prepared_mapping.config.model_dump() == config_before


@pytest.mark.parametrize("allow_attribution", [True, False])
def test_archive_verification_in_both_modes(
    tmp_path, allow_attribution, russell_sample, russell_archive
):
    sample, archive = russell_sample, russell_archive
    outcome = VERIFY["verify_candidates"](
        sample,
        archive,
        tmp_path / "candidate.sqlite3",
        allow_draft=True,
        allow_attribution=allow_attribution,
    )
    assert outcome["unchanged_pending"] == 137
    counts = {"suricata-01": 100, "linux-auth-01": 29, "ansible-01": 2}
    for source, row in outcome["sources"].items():
        count = counts[source]
        fragments = 6 if source == "ansible-01" else 0
        assert (
            row["pipeline"]["PARSED"] == row["pipeline"]["BUILT"] == count + fragments
        )
        evidence = (
            "ARCHIVE_SCOPED"
            if allow_attribution and source != "linux-auth-01"
            else "UNVERIFIED"
        )
        expected_attribution = {evidence: count}
        if fragments:
            expected_attribution["UNVERIFIED"] = (
                expected_attribution.get("UNVERIFIED", 0) + fragments
            )
        assert row["attribution"] == expected_attribution
        assert row["classification"] == {"CLASSIFIED": count + fragments}
        assert row["execution"] == {
            "MAPPED": count,
            **({"MISSING_DATA": fragments} if fragments else {}),
        }
        assert row["candidate"] == {
            "BUILT": count,
            **({"REJECTED": fragments} if fragments else {}),
        }
        assert row["candidate_issues"] == (
            {"MAPPING_NOT_COMMITTABLE": fragments} if fragments else {}
        )
