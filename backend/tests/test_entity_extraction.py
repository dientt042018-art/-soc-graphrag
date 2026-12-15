"""Synthetic normalized handoffs covering the two INT.08B extraction profiles."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from ipaddress import ip_address
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from soc_graphrag.cdm_core.contracts import MappingReference
from soc_graphrag.cdm_core.resources import (
    SCHEMA_COMPILE_VERSION,
    SCHEMA_SHA256,
    SCHEMA_VERSION,
)
from soc_graphrag.modules.knowledge_graph.extraction import (
    ExtractionStatus,
    extract_entities,
)
from soc_graphrag.modules.knowledge_graph.extraction.models import (
    DiagnosticCode,
    HintKind,
)
from soc_graphrag.modules.knowledge_graph.schema import (
    EntityKind,
    GraphNode,
    NodeLabel,
    ParticipantRole,
    entity_ref_id,
    validate_node,
)
from soc_graphrag.modules.normalized_storage.models import (
    GraphHandoffItem,
    NormalizedEvent,
    NormalizedRawReference,
)

_ROOT = Path(__file__).resolve().parents[2]
_ENV = UUID("0e94a8d0-f33d-4732-a903-000000000001")
_SOURCE = UUID("0e94a8d0-f33d-4732-a903-000000000003")
_EVENT = UUID("9dadc206-dcca-593a-85c8-beac4bb1f242")
_LATER_EVENT = UUID("3f58c750-fb66-5b46-adc3-dc2c3f590e92")
_RAW = UUID("b142fbe5-bbb1-421b-9378-4df97cd47491")
_TIME = 1_643_093_724_001
_NOW = datetime(2026, 12, 1, tzinfo=UTC)


def mapping(inventory=False):
    class_uid, activity_id, mapping_id, version, file = (
        (5001, 2, "ansible.host_facts", "0.1.1", "ansible/host_facts.yaml")
        if inventory
        else (4001, 6, "suricata.flow", "0.2.0", "suricata/flow.yaml")
    )
    digest = sha256(
        (_ROOT / "resources/mapping_configs" / file).read_bytes()
    ).hexdigest()
    return MappingReference(
        mapping_id=mapping_id,
        mapping_version=version,
        config_format_version=1,
        schema_version=SCHEMA_VERSION,
        config_sha256=digest,
        class_uid=class_uid,
        activity_id=activity_id,
        type_uid=class_uid * 100 + activity_id,
    )


def handoff(*, inventory=False, source=_SOURCE, record_id=_EVENT, reference=None):
    ref = reference or mapping(inventory)
    data = {
        "class_uid": ref.class_uid,
        "activity_id": ref.activity_id,
        "type_uid": ref.type_uid,
        "time": _TIME,
        "metadata": {"version": SCHEMA_VERSION},
    }
    if inventory:
        data["device"] = {
            "hostname": "fixture-host",
            "ip": "192.0.2.20",
            "mac": "00:11:22:33:44:55",
            "os": {"name": "Debian", "version": "9.11", "type_id": 200},
        }
    else:
        data.update(
            {
                "src_endpoint": {"ip": "192.0.2.8", "port": 46401},
                "dst_endpoint": {"ip": "198.51.100.20", "port": 53},
                "connection_info": {"protocol_num": 17},
            }
        )
    payload = json.dumps(data)
    raw_reference = json.dumps(
        {
            "kind": "cdm.raw.record.v1",
            "raw_record_id": str(_RAW),
            "sha256": "f" * 64,
            "environment_id": str(_ENV),
            "source_id": str(source),
            "adaptation_pointer": "",
        }
    )
    return GraphHandoffItem(
        NormalizedEvent(
            event_id=record_id,
            processing_run_id="fixture-run",
            processing_unit_id="fixture-unit",
            environment_id=_ENV,
            source_id=source,
            class_uid=ref.class_uid,
            event_time=_TIME,
            payload_json=payload,
            payload_sha256=sha256(payload.encode()).hexdigest(),
            mapping_ref=ref,
            schema_version=SCHEMA_VERSION,
            schema_compile_version=SCHEMA_COMPILE_VERSION,
            schema_sha256=SCHEMA_SHA256,
            transform_revisions=(),
            validation_report=b"synthetic",
            validation_report_sha256="a" * 64,
            validation_correlation_id="fixture",
            validation_status="VALID",
            toolkit_version="v0.9.0",
            evidence_quality_status="SATISFIED",
            evidence_policy_id="fixture",
            evidence_policy_version="1",
            decision_policy_version="1",
            graph_eligible=True,
            stored_at=_NOW,
        ),
        (NormalizedRawReference(_RAW, 0, raw_reference),),
    )


def with_event(item, **changes):
    return replace(item, event=replace(item.event, **changes))


def with_payload(item, **changes):
    data = json.loads(item.event.payload_json)
    text = json.dumps({**data, **changes})
    return with_event(
        item, payload_json=text, payload_sha256=sha256(text.encode()).hexdigest()
    )


def hint_map(candidate):
    return {hint.kind: hint for hint in candidate.identity_hints}


def diagnostics(result):
    return {(item.code, item.path) for item in result.diagnostics}


def check_ref_shape(result):
    for candidate in result.candidates:
        hints = hint_map(candidate)
        props = {
            "ref_id": candidate.ref_id,
            "environment_id": str(result.environment_id),
            "source_id": str(result.source_id),
            "record_id": result.record_id,
            "object_path": candidate.object_path,
            "occurrence_index": candidate.occurrence_index,
            "candidate_kind": candidate.candidate_kind,
            "resolution_status": "UNRESOLVED",
        }
        if candidate.candidate_kind in (EntityKind.IP_ADDRESS, EntityKind.ENDPOINT):
            props["ip_value"] = hints[HintKind.IP].value
            if HintKind.PROTOCOL_NUM in hints:
                props["protocol_num"] = hints[HintKind.PROTOCOL_NUM].value
            if candidate.candidate_kind is EntityKind.ENDPOINT:
                props["port"] = hints[HintKind.PORT].value
        assert (
            validate_node(GraphNode(frozenset({NodeLabel.ENTITY_REF}), props))
            == candidate.ref_id
        )


@pytest.mark.parametrize("protocol", [6, 17, 132])
def test_flow_transport_profile_retains_roles_zero_and_locator(protocol):
    item = with_payload(
        handoff(),
        connection_info={"protocol_num": protocol},
        src_endpoint={
            "ip": "192.0.2.8",
            "port": 0,
            "hostname": "fixture",
            "network_scope_id": 0,
            "network_scope": "Unknown",
        },
        is_src_dst_assignment_known=False,
    )
    result = extract_entities(item)
    assert result.status is ExtractionStatus.EXTRACTED
    assert result.diagnostics == () and result.observation is None
    assert result.profile_ref.profile_id == "ocsf.network_activity.traffic"
    assert result.profile_ref.version == "1.1.0"
    assert result.payload_sha256 == item.event.payload_sha256
    assert result.source_destination_assignment.known is False
    assert result.source_destination_assignment.path == "/is_src_dst_assignment_known"
    source, destination = result.candidates
    assert (source.role, destination.role) == (
        ParticipantRole.SOURCE_ENDPOINT,
        ParticipantRole.DESTINATION_ENDPOINT,
    )
    assert [candidate.object_path for candidate in result.candidates] == [
        "/src_endpoint",
        "/dst_endpoint",
    ]
    assert all(
        candidate.candidate_kind is EntityKind.ENDPOINT
        for candidate in result.candidates
    )
    assert hint_map(source)[HintKind.PORT].value == 0
    assert hint_map(source)[HintKind.HOSTNAME].path == "/src_endpoint/hostname"
    scope = hint_map(source)[HintKind.OCSF_NETWORK_SCOPE_ID]
    assert (scope.value, scope.path, type(scope.value)) == (
        0,
        "/src_endpoint/network_scope_id",
        int,
    )
    assert (
        hint_map(source)[HintKind.OCSF_NETWORK_SCOPE].path
        == "/src_endpoint/network_scope"
    )
    for candidate in result.candidates:
        assert candidate.occurrence_index == 0
        hints = hint_map(candidate)
        assert hints[HintKind.PROTOCOL_NUM].path == "/connection_info/protocol_num"
        assert hints[HintKind.PORT].path == candidate.object_path + "/port"
        assert {
            kind for kind, hint in hints.items() if hint.endpoint_tuple_component
        } == {"ip", "port", "protocol_num"}
    check_ref_shape(result)


@pytest.mark.parametrize("protocol", [1, 58])
def test_icmp_without_port_is_complete_and_port_if_present_is_unused(protocol):
    item = with_payload(
        handoff(),
        connection_info={"protocol_num": protocol},
        src_endpoint={"ip": "192.0.2.8", "port": 0},
        dst_endpoint={"ip": "198.51.100.20"},
    )
    result = extract_entities(item)
    assert result.status is ExtractionStatus.EXTRACTED
    source, destination = result.candidates
    assert source.candidate_kind is destination.candidate_kind is EntityKind.IP_ADDRESS
    assert hint_map(source)[HintKind.PORT].value == 0
    assert not hint_map(source)[HintKind.PORT].endpoint_tuple_component
    assert HintKind.PORT not in hint_map(destination)
    assert result.source_destination_assignment is None
    check_ref_shape(result)


@pytest.mark.parametrize(
    ("fields", "diagnostic"),
    [
        ({}, DiagnosticCode.MISSING_FIELD),
        ({"port": None}, DiagnosticCode.INVALID_FIELD),
        ({"port": "0"}, DiagnosticCode.INVALID_FIELD),
        ({"port": True}, DiagnosticCode.INVALID_FIELD),
        ({"port": -1}, DiagnosticCode.INVALID_FIELD),
        ({"port": 65536}, DiagnosticCode.INVALID_FIELD),
    ],
)
def test_invalid_or_missing_transport_port_keeps_ip_with_diagnostic(fields, diagnostic):
    result = extract_entities(
        with_payload(handoff(), src_endpoint={"ip": "192.0.2.8", **fields})
    )
    assert result.status is ExtractionStatus.PARTIAL
    assert (diagnostic, "/src_endpoint/port") in diagnostics(result)
    assert result.candidates[0].candidate_kind is EntityKind.IP_ADDRESS
    assert HintKind.PORT not in hint_map(result.candidates[0])
    check_ref_shape(result)


@pytest.mark.parametrize(
    ("connection", "diagnostic"),
    [
        ({}, DiagnosticCode.MISSING_FIELD),
        ({"protocol_num": None}, DiagnosticCode.INVALID_FIELD),
        ({"protocol_num": "17"}, DiagnosticCode.INVALID_FIELD),
        ({"protocol_num": False}, DiagnosticCode.INVALID_FIELD),
        ({"protocol_num": 256}, DiagnosticCode.INVALID_FIELD),
    ],
)
def test_protocol_missing_or_invalid_retains_observed_port_as_hint(
    connection, diagnostic
):
    result = extract_entities(with_payload(handoff(), connection_info=connection))
    assert result.status is ExtractionStatus.PARTIAL
    assert (diagnostic, "/connection_info/protocol_num") in diagnostics(result)
    assert len(result.candidates) == 2
    for candidate in result.candidates:
        assert candidate.candidate_kind is EntityKind.IP_ADDRESS
        assert HintKind.PROTOCOL_NUM not in hint_map(candidate)
        assert not hint_map(candidate)[HintKind.PORT].endpoint_tuple_component
    check_ref_shape(result)


def test_canonicalization_preserves_address_family_and_payload():
    item = with_payload(
        handoff(),
        src_endpoint={"ip": "::FFFF:192.0.2.8", "port": 53},
        dst_endpoint={"ip": "192.0.2.8", "port": 53},
    )
    before = item.event.payload_json
    result = extract_entities(item)
    assert result.status is ExtractionStatus.EXTRACTED
    observed = [hint_map(c)[HintKind.IP].value for c in result.candidates]
    assert observed == [str(ip_address("::FFFF:192.0.2.8")), "192.0.2.8"]
    assert [ip_address(value).version for value in observed] == [6, 4]
    assert json.loads(before)["src_endpoint"]["ip"] == "::FFFF:192.0.2.8"
    assert item.event.payload_json == before
    assert extract_entities(item) == result
    check_ref_shape(result)


def test_ipv6_literal_is_compressed_for_graph_schema():
    result = extract_entities(
        with_payload(
            handoff(),
            src_endpoint={"ip": "2001:0DB8:0000:0000:0000:0000:0000:0001", "port": 53},
        )
    )
    assert result.status is ExtractionStatus.EXTRACTED
    assert hint_map(result.candidates[0])[HintKind.IP].value == "2001:db8::1"
    check_ref_shape(result)


@pytest.mark.parametrize(
    "endpoint", [None, [], {"ip": "fe80::1%eth0", "port": 53}, {"ip": 192, "port": 53}]
)
def test_malformed_endpoint_keeps_valid_peer(endpoint):
    result = extract_entities(with_payload(handoff(), src_endpoint=endpoint))
    assert result.status is ExtractionStatus.PARTIAL
    assert [candidate.role for candidate in result.candidates] == [
        ParticipantRole.DESTINATION_ENDPOINT
    ]
    expected = (
        (DiagnosticCode.INVALID_FIELD, "/src_endpoint/ip")
        if isinstance(endpoint, dict)
        else (DiagnosticCode.INVALID_PARTICIPANT, "/src_endpoint")
    )
    assert expected in diagnostics(result)


def test_missing_required_participants_are_partial_even_if_output_is_empty():
    item = handoff()
    payload = json.loads(item.event.payload_json)
    for field in ("src_endpoint", "dst_endpoint"):
        del payload[field]
    text = json.dumps(payload)
    result = extract_entities(
        with_event(
            item, payload_json=text, payload_sha256=sha256(text.encode()).hexdigest()
        )
    )
    assert result.candidates == ()
    assert result.status is ExtractionStatus.PARTIAL
    assert diagnostics(result) == {
        (DiagnosticCode.MISSING_PARTICIPANT, "/src_endpoint"),
        (DiagnosticCode.MISSING_PARTICIPANT, "/dst_endpoint"),
    }


def test_occurrence_stays_independent_across_roles_records_and_sources():
    def same_address(item):
        return with_payload(
            item,
            src_endpoint={"ip": "192.0.2.8", "port": 53},
            dst_endpoint={"ip": "192.0.2.8", "port": 53},
        )

    first = extract_entities(same_address(handoff()))
    second = extract_entities(
        same_address(handoff(source=uuid4(), record_id=_LATER_EVENT))
    )
    assert first.status is second.status is ExtractionStatus.EXTRACTED
    assert first.profile_ref == second.profile_ref
    assert first.source_id != second.source_id
    ids = set()
    for result in (first, second):
        for candidate in result.candidates:
            assert candidate.ref_id == entity_ref_id(
                str(_ENV), result.record_id, candidate.object_path, 0
            )
            ids.add(candidate.ref_id)
    assert len(ids) == 4


def test_inventory_subject_and_observation_without_uid():
    result = extract_entities(handoff(inventory=True))
    assert result.status is ExtractionStatus.EXTRACTED
    assert result.profile_ref.profile_id == "ocsf.device_inventory.collect"
    assert result.profile_ref.version == "1.1.0"
    candidate, address = result.candidates
    assert candidate.candidate_kind is EntityKind.DEVICE
    assert candidate.role is ParticipantRole.INVENTORY_SUBJECT
    assert (candidate.object_path, candidate.occurrence_index) == ("/device", 0)
    hints = hint_map(candidate)
    assert HintKind.UID not in hints
    assert hints[HintKind.IP].path == "/device/ip"
    assert (
        address.role,
        address.candidate_kind,
        address.object_path,
        address.occurrence_index,
    ) == (
        ParticipantRole.INVENTORY_ADDRESS,
        EntityKind.IP_ADDRESS,
        "/device/ip",
        0,
    )
    assert address.identity_hints == (hints[HintKind.IP],)
    assert address.ref_id != candidate.ref_id
    assert address.ref_id == entity_ref_id(str(_ENV), result.record_id, "/device/ip", 0)
    observation = result.observation
    assert observation.subject_ref_id == candidate.ref_id
    assert observation.observed_at == datetime(2022, 1, 25, 6, 55, 24, 1000, UTC)
    assert observation.time_path == "/time"
    assert observation.observed_hostname == "fixture-host"
    assert observation.observed_ip == "192.0.2.20"
    assert observation.observed_mac == "00:11:22:33:44:55"
    assert (observation.os_name, observation.os_version, observation.os_type_id) == (
        "Debian",
        "9.11",
        200,
    )
    assert "/device/os/type_id" in observation.attribute_locators
    assert observation.origin_kind == "source_reported"
    check_ref_shape(result)
    assert (
        validate_node(
            GraphNode(
                frozenset({NodeLabel.OBSERVATION}),
                {
                    "observation_id": observation.observation_id,
                    "environment_id": str(_ENV),
                    "source_id": str(_SOURCE),
                    "record_id": result.record_id,
                    "observation_kind": "device_inventory",
                    "object_path": observation.object_path,
                    "occurrence_index": observation.occurrence_index,
                    "observed_at": observation.observed_at,
                    "origin_kind": observation.origin_kind,
                    "observed_hostname": observation.observed_hostname,
                    "observed_ip": observation.observed_ip,
                    "observed_mac": observation.observed_mac,
                    "os_name": observation.os_name,
                    "os_version": observation.os_version,
                    "os_type_id": observation.os_type_id,
                },
            )
        )
        == observation.observation_id
    )


def test_inventory_preserves_uid_domain_interface_and_reports_invalid_os_field():
    item = with_payload(
        handoff(inventory=True),
        device={
            "uid": "device-fixture",
            "domain": "example.invalid",
            "interface_uid": "nic-1",
            "hostname": "fixture-host",
            "os": {"type_id": True},
        },
    )
    result = extract_entities(item)
    assert result.status is ExtractionStatus.PARTIAL
    assert (DiagnosticCode.INVALID_FIELD, "/device/os/type_id") in diagnostics(result)
    hints = hint_map(result.candidates[0])
    assert hints[HintKind.UID].value == "device-fixture"
    assert hints[HintKind.DOMAIN].path == "/device/domain"
    assert hints[HintKind.INTERFACE_UID].path == "/device/interface_uid"
    assert result.observation.os_type_id is None
    assert len(result.candidates) == 1


@pytest.mark.parametrize(
    ("scope_fields", "status", "enum", "caption"),
    [
        ({}, ExtractionStatus.EXTRACTED, None, None),
        (
            {"network_scope_id": 1, "network_scope": "Internal"},
            ExtractionStatus.EXTRACTED,
            1,
            "Internal",
        ),
        ({"network_scope_id": 2}, ExtractionStatus.EXTRACTED, 2, None),
        (
            {"network_scope_id": 99, "network_scope": "source-local"},
            ExtractionStatus.EXTRACTED,
            99,
            "source-local",
        ),
        (
            {"network_scope_id": 1, "network_scope": "External"},
            ExtractionStatus.PARTIAL,
            1,
            "External",
        ),
        ({"network_scope_id": None}, ExtractionStatus.PARTIAL, None, None),
        ({"network_scope_id": False}, ExtractionStatus.PARTIAL, None, None),
        ({"network_scope_id": "0"}, ExtractionStatus.PARTIAL, None, None),
        ({"network_scope_id": 3}, ExtractionStatus.PARTIAL, None, None),
        ({"network_scope": 1}, ExtractionStatus.PARTIAL, None, None),
    ],
)
def test_observed_scope_values_preserve_types_and_provenance(
    scope_fields, status, enum, caption
):
    result = extract_entities(
        with_payload(
            handoff(), src_endpoint={"ip": "192.0.2.8", "port": 0, **scope_fields}
        )
    )
    assert result.status is status
    assert len(result.candidates) == 2
    hints = hint_map(result.candidates[0])
    for kind, value, path in (
        (HintKind.OCSF_NETWORK_SCOPE_ID, enum, "/src_endpoint/network_scope_id"),
        (HintKind.OCSF_NETWORK_SCOPE, caption, "/src_endpoint/network_scope"),
    ):
        if value is None:
            assert kind not in hints
        else:
            assert (
                hints[kind].value,
                hints[kind].path,
                hints[kind].endpoint_tuple_component,
            ) == (value, path, False)
    if status is ExtractionStatus.PARTIAL:
        bad_field = (
            "network_scope" if "network_scope" in scope_fields else "network_scope_id"
        )
        assert diagnostics(result) == {
            (DiagnosticCode.INVALID_FIELD, "/src_endpoint/" + bad_field)
        }


@pytest.mark.parametrize(
    ("device", "code", "candidates"),
    [
        ({"os": {"name": "Debian"}}, DiagnosticCode.NO_IDENTITY_HINTS, 0),
        ({"uid": "fixture-uid"}, DiagnosticCode.NO_OBSERVATION_DATA, 1),
        (None, DiagnosticCode.INVALID_PARTICIPANT, 0),
    ],
)
def test_inventory_empty_subject_or_observation_is_never_complete(
    device, code, candidates
):
    result = extract_entities(with_payload(handoff(inventory=True), device=device))
    assert result.status is ExtractionStatus.PARTIAL
    assert len(result.candidates) == candidates
    assert result.observation is None
    assert (code, "/device") in diagnostics(result)


@pytest.mark.parametrize(
    "changes",
    [
        {"config_sha256": "a" * 64},
        {"mapping_id": "fixture.unreviewed"},
        {"activity_id": 7, "type_uid": 400107},
        {"class_uid": 3002, "activity_id": 1, "type_uid": 300201},
    ],
)
def test_profile_rejects_unreviewed_mapping_class_or_activity(changes):
    item = handoff(reference=mapping().model_copy(update=changes))
    result = extract_entities(item)
    assert result.status is ExtractionStatus.UNSUPPORTED_PROFILE
    assert result.profile_ref is None and result.candidates == ()
    assert diagnostics(result) == {(DiagnosticCode.UNSUPPORTED_PROFILE, None)}


@pytest.mark.parametrize(
    ("inventory", "file"),
    [
        (False, "suricata/flow.yaml"),
        (True, "ansible/host_facts.yaml"),
    ],
)
def test_reviewed_mapping_references_are_stable_across_checkout_line_endings(
    inventory, file
):
    content = (
        (_ROOT / "resources/mapping_configs" / file)
        .read_bytes()
        .replace(b"\r\n", b"\n")
    )
    base_ref = mapping(inventory)
    references = [
        base_ref.model_copy(update={"config_sha256": sha256(raw).hexdigest()})
        for raw in (content, content.replace(b"\n", b"\r\n"))
    ]
    first, second = (
        extract_entities(handoff(inventory=inventory, reference=reference))
        for reference in references
    )
    assert first.status is second.status is ExtractionStatus.EXTRACTED
    assert (
        first.candidates == second.candidates
        and first.profile_ref == second.profile_ref
    )


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"graph_eligible": False}, DiagnosticCode.GRAPH_INELIGIBLE),
        ({"event_id": _RAW}, DiagnosticCode.INVALID_RECORD_IDENTITY),
        ({"processing_unit_id": ""}, DiagnosticCode.INVALID_RECORD_IDENTITY),
        ({"environment_id": _EVENT}, DiagnosticCode.INVALID_SCOPE),
        ({"schema_sha256": "0" * 64}, DiagnosticCode.INVALID_SCHEMA_REFERENCE),
        ({"schema_version": "1.8.0"}, DiagnosticCode.INVALID_SCHEMA_REFERENCE),
        ({"mapping_ref": None}, DiagnosticCode.INVALID_MAPPING_REFERENCE),
        ({"class_uid": 5001}, DiagnosticCode.INVALID_MAPPING_REFERENCE),
        ({"payload_sha256": "0" * 64}, DiagnosticCode.PAYLOAD_DIGEST_MISMATCH),
        ({"event_time": _TIME + 1}, DiagnosticCode.INVALID_PAYLOAD),
    ],
)
def test_invalid_handoff_metadata_is_rejected_without_candidates(change, code):
    result = extract_entities(with_event(handoff(), **change))
    assert result.status is ExtractionStatus.INVALID_INPUT
    assert result.diagnostics[0].code is code
    assert result.candidates == () and result.observation is None


def test_invalid_payload_metadata_and_duplicate_json_are_rejected():
    item = handoff()
    for changes, expected in (
        (
            {"activity_id": True},
            (DiagnosticCode.INVALID_MAPPING_REFERENCE, "/activity_id"),
        ),
        (
            {"metadata": {"version": "1.8.0"}},
            (DiagnosticCode.INVALID_SCHEMA_REFERENCE, "/metadata/version"),
        ),
        ({"time": None}, (DiagnosticCode.INVALID_PAYLOAD, "/time")),
    ):
        result = extract_entities(with_payload(item, **changes))
        assert result.status is ExtractionStatus.INVALID_INPUT
        assert expected in diagnostics(result)
    duplicate = item.event.payload_json[:-1] + ', "class_uid": 4001}'
    result = extract_entities(
        with_event(
            item,
            payload_json=duplicate,
            payload_sha256=sha256(duplicate.encode()).hexdigest(),
        )
    )
    assert diagnostics(result) == {(DiagnosticCode.INVALID_PAYLOAD, None)}


@pytest.mark.parametrize("mode", ["missing", "ordinal", "scope", "pointer", "digest"])
def test_inconsistent_ordered_raw_reference_rejected(mode):
    item = handoff()
    (original,) = item.raw_references
    wire = json.loads(original.reference_json)
    if mode == "scope":
        wire["source_id"] = str(uuid4())
    elif mode == "pointer":
        wire["adaptation_pointer"] = "~"
    elif mode == "digest":
        wire["sha256"] = "0"
    link = replace(
        original, ordinal=1 if mode == "ordinal" else 0, reference_json=json.dumps(wire)
    )
    result = extract_entities(
        replace(item, raw_references=() if mode == "missing" else (link,))
    )
    assert result.status is ExtractionStatus.INVALID_INPUT
    assert diagnostics(result) == {(DiagnosticCode.INVALID_PROVENANCE, None)}
