"""Synthetic resolution fixtures with explicit provenance and independent oracles."""

import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from test_entity_extraction import handoff, with_event, with_payload

from soc_graphrag.modules.knowledge_graph.extraction import (
    ExtractionStatus,
    extract_entities,
)
from soc_graphrag.modules.knowledge_graph.resolution import (
    DeviceIdentity,
    EndpointIdentity,
    EvidenceIntegrityError,
    IPAddressIdentity,
    PolicyError,
    ResolutionContractError,
    ResolutionReason,
    load_policy_snapshot,
    prepare_policy_context,
    resolve_entities,
)
from soc_graphrag.modules.knowledge_graph.schema import ResolutionStatus
from soc_graphrag.modules.normalized_storage.models import NormalizedRawReference
from soc_graphrag.modules.raw_ingestion.errors import RawStorageUnavailable
from soc_graphrag.modules.raw_ingestion.models import RawRecord, SourceSnapshot

_SOURCE_REGISTRY = (
    Path(__file__).resolve().parents[2] / "resources/source_registry/development.json"
)
_REGISTRY = json.loads(_SOURCE_REGISTRY.read_bytes())
_ENV = UUID(_REGISTRY["environment"]["environment_id"])
_OTHER_ENV = UUID("10263918-67a1-42c8-b374-7ba09c148e47")
_AS_OF = "2025-01-01T00:00:00Z"
_TIME = "2022-01-25T06:55:24.001Z"
_REPLAY = datetime(2026, 12, 13, tzinfo=UTC)
_IP = "192.0.2.20"
_SCOPE = "lab:segment-a"
_NAMESPACE = "lab:network-authority"
_ARTIFACT = b'{"topology":"synthetic segments","link":"synthetic verified L2 link","issuer":"synthetic asset issuer","occurrence":"synthetic matched record"}'


def wire(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def digest(data):
    return sha256(data).hexdigest()


def registry(env):
    data = json.loads(wire(_REGISTRY))
    if env != _ENV:
        objects = [
            data["environment"],
            data["client"],
            *data["sources"],
            *data["bindings"],
        ]
        reassigned = {}
        for obj in objects:
            for key, value in obj.items():
                if key in {"environment_id", "client_id", "source_id", "binding_id"}:
                    if key == "environment_id":
                        obj[key] = str(env)
                    else:
                        obj[key] = reassigned.setdefault(value, str(uuid4()))
    return data


def fixture(
    label,
    provisioned=None,
    *,
    inventory=False,
    protocol=6,
    ip=_IP,
    port=0,
    uid=None,
    interface=None,
):
    provisioned = provisioned or _REGISTRY
    binding = provisioned["bindings"][2 if inventory else 0]
    raw_bytes = wire({"label": label, "fixture": True})
    raw = RawRecord(
        raw_record_id=uuid4(),
        message_id=label,
        contract_version="1.0",
        content_type="application/json",
        log_type_hint=None,
        payload_encoding="base64",
        raw_payload=raw_bytes,
        payload_size_bytes=len(raw_bytes),
        payload_sha256=digest(raw_bytes),
        source=SourceSnapshot(
            **binding,
            credential_id=uuid4(),
            producer_hint="fixture",
            source_type_hint=None,
            source_config={"producer_attribution": {"fixture": True}},
            received_at=_REPLAY,
            authorized_at=_REPLAY,
        ),
        archived_at=_REPLAY,
    )
    item = handoff(
        inventory=inventory,
        source=raw.source.source_id,
        record_id=uuid5(NAMESPACE_URL, label),
    )
    item = with_event(item, environment_id=raw.source.environment_id)
    fields = {"ip": ip}
    if interface is not None:
        fields["interface_uid"] = interface
    if inventory:
        fields["hostname"] = "synthetic-host"
        if uid is not None:
            fields["uid"] = uid
        item = with_payload(item, device=fields)
    else:
        if port is not None:
            fields["port"] = port
        item = with_payload(
            item, src_endpoint=fields, connection_info={"protocol_num": protocol}
        )
    return replace(item, raw_references=(raw_ref(raw, 0),)), raw


def raw_ref(raw, ordinal):
    return NormalizedRawReference(
        raw.raw_record_id,
        ordinal,
        wire(
            {
                "kind": "cdm.raw.record.v1",
                "raw_record_id": str(raw.raw_record_id),
                "sha256": raw.payload_sha256,
                "environment_id": str(raw.source.environment_id),
                "source_id": str(raw.source.source_id),
                "adaptation_pointer": "",
            }
        ).decode(),
    )


def entry(name, pair, *, scope=_SCOPE, namespace=_NAMESPACE, index=None, **updates):
    item, raw = pair
    extraction = extract_entities(item)
    candidate = extraction.candidates[
        index if index is not None else int(item.event.class_uid == 5001)
    ]
    device = candidate.candidate_kind == "device"
    assertion = "issuer" if device else "topology"
    return {
        "schema_version": 1,
        "policy_id": name,
        "revision": 1,
        **raw.source.model_dump(
            mode="json",
            include={
                "environment_id",
                "source_id",
                "client_id",
                "binding_id",
                "external_source_id",
            },
        ),
        "profile_ref": {
            "profile_id": extraction.profile_ref.profile_id,
            "version": extraction.profile_ref.version,
        },
        "mapping_ref": item.event.mapping_ref.model_dump(),
        "role": candidate.role,
        "object_path": candidate.object_path,
        "candidate_kind": candidate.candidate_kind,
        "identity_namespace": namespace,
        "network_scope_id": None if device else scope,
        "issuer_ref": namespace if device else None,
        "evidence_mode": "verified_domain",
        "conditions": {"vantage_id": "fixture:observer"},
        "valid_from": "2022-01-25T00:00:00Z",
        "valid_until": "2022-01-26T00:00:00Z",
        "approved_at": "2024-06-01T00:00:00Z",
        "approval_ref": f"fixture:{name}",
        "evidence_refs": [
            {
                "artifact_id": "fixture",
                "assertion": assertion,
                "pointer": f"/{assertion}",
            }
        ],
        **updates,
    }


def bundle(*policies, registries=(_REGISTRY,), as_of=_AS_OF):
    policy_bytes = [wire(doc) for doc in policies]
    registries = {digest(wire(doc)): wire(doc) for doc in registries}
    manifest = wire(
        {
            "schema_version": 1,
            "as_of": as_of,
            "policies": [
                {
                    "policy_id": doc["policy_id"],
                    "revision": doc["revision"],
                    "sha256": digest(data),
                }
                for doc, data in zip(policies, policy_bytes, strict=True)
            ],
            "registry_sha256": list(registries),
            "artifacts": [{"artifact_id": "fixture", "sha256": digest(_ARTIFACT)}],
        }
    )
    return manifest, {
        "approved_sha256": digest(manifest),
        "policy_documents": {digest(doc): doc for doc in policy_bytes},
        "registry_documents": registries,
        "evidence_artifacts": {"fixture": _ARTIFACT},
    }


def snapshot(*policies, **kwargs):
    manifest, inputs = bundle(*policies, **kwargs)
    return load_policy_snapshot(manifest, **inputs)


def evaluate(pair, approved, *, extra=()):
    item, raw = pair
    records = {record.raw_record_id: record for record in (raw, *extra)}
    context = prepare_policy_context(item, approved, records.get)
    return resolve_entities(item, extract_entities(item), context)


def test_synthetic_cross_source_scope_shares_ip_while_device_is_unresolved():
    flow = fixture("cross-flow")
    inventory = fixture("cross-inventory", inventory=True)
    flow_policy = entry("flow", flow)
    inventory_policy = entry("inventory", inventory)
    approved = snapshot(flow_policy, inventory_policy)
    endpoint, destination = evaluate(flow, approved).decisions
    subject, address = evaluate(inventory, approved).decisions
    assert endpoint.status is address.status is ResolutionStatus.RESOLVED
    assert isinstance(endpoint.canonical_identity, EndpointIdentity)
    assert endpoint.canonical_identity.port == 0
    assert endpoint.canonical_identity.protocol_num == 6
    assert isinstance(address.canonical_identity, IPAddressIdentity)
    assert endpoint.companion_address == address.canonical_identity
    independent_id = digest(
        wire([1, "IPAddress", str(_ENV), _NAMESPACE, _SCOPE, 4, _IP])
    )
    assert address.canonical_id == independent_id
    assert (
        endpoint.verified_namespace == _NAMESPACE and endpoint.verified_scope == _SCOPE
    )
    assert address.ref_id != endpoint.ref_id
    assert subject.diagnostics == (ResolutionReason.DEVICE_UID_MISSING,)
    assert destination.status is ResolutionStatus.UNRESOLVED
    assert address.evidence[0].normalized_field == "/device/ip"
    assert address.evidence[0].locators[0].artifact_sha256 == digest(_ARTIFACT)
    assert address.policy_references[0].policy_id == "inventory"

    separate = snapshot(
        flow_policy, {**inventory_policy, "network_scope_id": "lab:other"}
    )
    assert evaluate(inventory, separate).decisions[1].canonical_id != independent_id
    no_evidence = evaluate(inventory, snapshot(flow_policy)).decisions[1]
    assert (
        no_evidence.status is ResolutionStatus.UNRESOLVED
        and no_evidence.canonical_id is None
    )


@pytest.mark.parametrize(
    ("port", "protocol", "equal"),
    [(0, 6, True), (1, 6, False), (0, 17, False), (0, 132, False)],
)
def test_endpoint_tuple_keys_separate_port_and_transport(port, protocol, equal):
    left = fixture("tuple-left")
    right = fixture("tuple-right", port=port, protocol=protocol)
    approved = snapshot(entry("tuple", left))
    a, b = (evaluate(item, approved).decisions[0] for item in (left, right))
    assert (a.canonical_id == b.canonical_id) is equal
    assert a.companion_address == b.companion_address
    assert b.canonical_id == digest(
        wire([1, "Endpoint", str(_ENV), _NAMESPACE, _SCOPE, _IP, port, protocol])
    )


def test_missing_port_keeps_source_ip_kind_and_partial_diagnostic():
    item = fixture("missing-port", port=None)
    result = evaluate(item, snapshot(entry("address", item)))
    assert result.extraction_status is ExtractionStatus.PARTIAL
    assert result.upstream_diagnostics[0].path == "/src_endpoint/port"
    assert isinstance(result.decisions[0].canonical_identity, IPAddressIdentity)


def test_scope_and_issuer_namespace_have_independent_keys_and_preserve_uid_case():
    left = fixture("uid-left", inventory=True, uid="Asset-AbC")
    right = fixture("uid-right", inventory=True, uid="Asset-AbC")
    same_issuer = snapshot(entry("issuer", left, namespace="issuer:one", index=0))
    other_issuer = snapshot(entry("issuer", right, namespace="issuer:two", index=0))
    a = evaluate(left, same_issuer).decisions[0]
    assert isinstance(a.canonical_identity, DeviceIdentity)
    assert a.canonical_identity.device_uid == "Asset-AbC"
    assert a.canonical_id == digest(
        wire(
            [1, "Entity", str(_ENV), "device", "issuer:one", "device_uid", "Asset-AbC"]
        )
    )
    assert a.canonical_id == evaluate(right, same_issuer).decisions[0].canonical_id
    assert a.canonical_id != evaluate(right, other_issuer).decisions[0].canonical_id
    assert a.verified_scope is None and a.evidence[0].issuer_ref == "issuer:one"
    assert evaluate(left, snapshot()).decisions[0].diagnostics == (
        ResolutionReason.ISSUER_UNVERIFIED,
    )


@pytest.mark.parametrize(
    "placeholder", ["unknown", "N/A", "00000000-0000-0000-0000-000000000000", "0"]
)
def test_device_placeholders_never_resolve(placeholder):
    pair = fixture("placeholder", inventory=True, uid=placeholder)
    assert evaluate(pair, snapshot(entry("issuer", pair, index=0))).decisions[
        0
    ].diagnostics == (ResolutionReason.PLACEHOLDER_IDENTITY,)


@pytest.mark.parametrize(
    "ip",
    [
        "0.0.0.0",
        "::",
        "127.0.0.1",
        "::1",
        "224.0.0.1",
        "ff02::2",
        "255.255.255.255",
        "::ffff:127.0.0.1",
    ],
)
def test_special_addresses_never_resolve_with_an_ordinary_scope(ip):
    pair = fixture("special-address", ip=ip)
    decision = evaluate(pair, snapshot(entry("domain", pair))).decisions[0]
    assert decision.diagnostics == (ResolutionReason.SPECIAL_ADDRESS,)
    assert decision.canonical_id is None


@pytest.mark.parametrize("ip", ["fe80::1234", "169.254.1.2"])
def test_link_local_requires_explicit_link_evidence_and_matching_interface(ip):
    pair = fixture("link-local", ip=ip, interface="tap-a")
    ordinary = entry("ordinary", pair)
    assert evaluate(pair, snapshot(ordinary)).decisions[0].diagnostics == (
        ResolutionReason.SCOPE_EVIDENCE_MISSING,
    )
    linkage = {"artifact_id": "fixture", "assertion": "link", "pointer": "/link"}
    valid = entry(
        "valid",
        pair,
        conditions={"vantage_id": "fixture:link", "interface_uid": "tap-a"},
        evidence_refs=[linkage],
    )
    accepted = evaluate(pair, snapshot(valid)).decisions[0]
    assert accepted.status is ResolutionStatus.RESOLVED
    assert accepted.evidence[0].interface_field == "/src_endpoint/interface_uid"
    wrong = {
        **valid,
        "conditions": {"vantage_id": "fixture:link", "interface_uid": "tap-b"},
    }
    assert (
        evaluate(pair, snapshot(wrong)).decisions[0].status
        is ResolutionStatus.UNRESOLVED
    )


def test_directed_broadcast_uses_approved_subnet_and_mapped_ipv6_keeps_family():
    broadcast = fixture("broadcast", ip="192.0.2.255")
    policy = entry(
        "broadcast",
        broadcast,
        conditions={"vantage_id": "fixture:tap", "broadcast_subnet": "192.0.2.0/24"},
    )
    assert evaluate(broadcast, snapshot(policy)).decisions[0].diagnostics == (
        ResolutionReason.SPECIAL_ADDRESS,
    )
    left = fixture("v4")
    right = fixture("v6-mapped", ip="::ffff:192.0.2.20")
    approved = snapshot(entry("domain", left))
    a, b = (
        evaluate(pair, approved).decisions[0].companion_address
        for pair in (left, right)
    )
    assert (a.ip_family, b.ip_family) == (4, 6)
    assert a.entity_id != b.entity_id


def test_policy_overlap_deduplicates_same_key_and_preserves_conflicting_keys():
    pair = fixture("overlap")
    a, b = entry("a", pair), entry("b", pair)
    same = evaluate(pair, snapshot(a, b)).decisions[0]
    assert same.status is ResolutionStatus.RESOLVED and len(same.support) == 1
    assert [ref.policy_id for ref in same.policy_references] == ["a", "b"]
    competing = {
        **b,
        "identity_namespace": "provider:b",
        "conditions": {"vantage_id": "fixture:tap", "cidr": "192.0.2.0/24"},
    }
    forward = evaluate(pair, snapshot(a, competing)).decisions[0]
    back = evaluate(pair, snapshot(competing, a)).decisions[0]
    assert forward == back
    assert forward.status is ResolutionStatus.AMBIGUOUS and len(forward.support) == 2
    assert (
        forward.canonical_id
        is forward.verified_scope
        is forward.verified_namespace
        is None
    )
    assert forward.diagnostics == (ResolutionReason.CONFLICTING_CANONICAL_KEYS,)


def test_time_uses_event_and_full_interval_with_historical_approval():
    pair = fixture("temporal")
    item, raw = pair
    entry_point = entry("starts", pair, valid_from=_TIME)
    assert (
        evaluate(pair, snapshot(entry_point)).decisions[0].status
        is ResolutionStatus.RESOLVED
    )
    entry_end = entry(
        "ends", pair, valid_from="2022-01-25T00:00:00Z", valid_until=_TIME
    )
    assert evaluate(pair, snapshot(entry_end)).decisions[0].diagnostics == (
        ResolutionReason.EVIDENCE_OUT_OF_INTERVAL,
    )
    not_approved = snapshot(entry_point, as_of="2024-01-01T00:00:00Z")
    assert evaluate(pair, not_approved).decisions[0].diagnostics == (
        ResolutionReason.APPROVAL_NOT_EFFECTIVE,
    )

    at = item.event.event_time
    longer = (with_payload(item, start_time=at - 1, end_time=at), raw)
    assert evaluate(longer, snapshot(entry_point)).decisions[0].diagnostics == (
        ResolutionReason.EVIDENCE_OUT_OF_INTERVAL,
    )
    missing = (with_payload(item, start_time=at), raw)
    assert evaluate(missing, snapshot(entry_point)).decisions[0].diagnostics == (
        ResolutionReason.TIME_EVIDENCE_MISSING,
    )
    for invalid in (
        {"start_time": at + 1, "end_time": at},
        {"start_time": True, "end_time": at},
        {"start_time": 10**40},
    ):
        with pytest.raises(ResolutionContractError, match="interval"):
            evaluate((with_payload(item, **invalid), raw), snapshot(entry_point))


def exact_entry(name, pair):
    item, raw = pair
    base = entry(name, pair)
    return {
        **base,
        "evidence_mode": "occurrence_binding",
        "conditions": {
            "raw_record_id": str(raw.raw_record_id),
            "raw_sha256": raw.payload_sha256,
            "payload_sha256": item.event.payload_sha256,
            "normalized_field": "/src_endpoint/ip",
            "value": _IP,
        },
        "evidence_refs": [
            *base["evidence_refs"],
            {
                "artifact_id": "fixture",
                "assertion": "occurrence",
                "pointer": "/occurrence",
            },
        ],
    }


def test_exact_binding_covers_every_raw_reference_with_no_replay_uuid_assumption():
    item, raw = fixture("coverage-1")
    _, second = fixture("coverage-2")
    multi = replace(item, raw_references=(raw_ref(raw, 0), raw_ref(second, 1)))
    one, two = exact_entry("one", (multi, raw)), exact_entry("two", (multi, second))
    pending = evaluate((multi, raw), snapshot(one), extra=(second,)).decisions[0]
    assert (
        pending.status is ResolutionStatus.UNRESOLVED
        and pending.canonical_identity is None
    )
    assert pending.diagnostics == (ResolutionReason.INSUFFICIENT_RAW_COVERAGE,)
    assert pending.incomplete_evidence[0].raw_ref.ordinal == 0 and not pending.support
    both = evaluate((multi, raw), snapshot(two, one), extra=(second,))
    assert both.decisions[0].status is ResolutionStatus.RESOLVED
    assert tuple(pin.raw_record_id for pin in both.raw_references) == (
        raw.raw_record_id,
        second.raw_record_id,
    )
    assert [e.raw_ref.ordinal for e in both.decisions[0].evidence] == [0, 1]
    conflict = evaluate(
        (multi, raw),
        snapshot(one, {**two, "network_scope_id": "different-scope"}),
        extra=(second,),
    )
    assert conflict.decisions[0].status is ResolutionStatus.AMBIGUOUS
    replay = raw.model_copy(update={"raw_record_id": uuid4()})
    replay_item = replace(item, raw_references=(raw_ref(replay, 0),))
    assert (
        evaluate((replay_item, replay), snapshot(one)).decisions[0].status
        is ResolutionStatus.UNRESOLVED
    )
    changed_payload = with_payload(item, traffic={"bytes": 100})
    assert (
        evaluate((changed_payload, raw), snapshot(one)).decisions[0].status
        is ResolutionStatus.UNRESOLVED
    )


def test_adapter_rejects_bad_bytes_and_missing_raw_and_propagates_storage_failure():
    item, raw = fixture("integrity")
    approved = snapshot()
    for invalid in (
        None,
        raw.model_copy(update={"raw_payload": b"tampered"}),
        raw.model_copy(update={"raw_record_id": uuid4()}),
        raw.model_copy(
            update={"source": raw.source.model_copy(update={"source_id": uuid4()})}
        ),
    ):
        with pytest.raises(EvidenceIntegrityError):
            prepare_policy_context(item, approved, lambda _: invalid)

    def unavailable(_):
        raise RawStorageUnavailable()

    with pytest.raises(RawStorageUnavailable):
        prepare_policy_context(item, approved, unavailable)


def test_input_cannot_mix_payload_profile_occurrence_or_raw_lineage():
    pair = fixture("extract-integrity")
    item, raw = pair
    approved = snapshot(entry("domain", pair))
    context = prepare_policy_context(item, approved, {raw.raw_record_id: raw}.get)
    result = extract_entities(item)
    bad_hint = replace(result.candidates[0].identity_hints[1], value=False)
    source = replace(
        result.candidates[0],
        identity_hints=(
            result.candidates[0].identity_hints[0],
            bad_hint,
            *result.candidates[0].identity_hints[2:],
        ),
    )
    for invalid in (
        replace(result, payload_sha256="f" * 64),
        replace(result, profile_ref=replace(result.profile_ref, version="1.0.0")),
        replace(result, candidates=(source, *result.candidates[1:])),
        replace(result, source_id=uuid4()),
    ):
        with pytest.raises(ResolutionContractError, match="Extraction"):
            resolve_entities(item, invalid, context)
    with pytest.raises(EvidenceIntegrityError, match="Prepared evidence"):
        resolve_entities(item, result, replace(context, raw_evidence=()))
    with pytest.raises(ResolutionContractError, match="Invalid normalized"):
        resolve_entities(with_event(item, graph_eligible=False), result, context)


def test_unsupported_profile_preserves_upstream_diagnostics_with_no_decisions():
    item, raw = fixture("unsupported")
    item = with_event(
        item,
        mapping_ref=item.event.mapping_ref.model_copy(
            update={"mapping_id": "unreviewed.flow"}
        ),
    )
    result = evaluate((item, raw), snapshot())
    assert result.extraction_status is ExtractionStatus.UNSUPPORTED_PROFILE
    assert result.decisions == () and result.profile_ref is None
    assert result.upstream_diagnostics[0].code == "UNSUPPORTED_PROFILE"


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": True},
        {"surprise": 1},
        {"revision": False},
        {"binding_id": "broken"},
        {"network_scope_id": "Internal"},
        {"network_scope_id": "unknown"},
        {"network_scope_id": None},
        {"identity_namespace": " "},
        {"valid_until": "2022-01-24T00:00:00Z"},
        {"approved_at": "2024-01-01T00:00:00+01:00"},
        {"object_path": "/dst_endpoint"},
        {
            "profile_ref": {
                "profile_id": "ocsf.network_activity.traffic",
                "version": "1.0.0",
            }
        },
        {"conditions": {"cidr": "192.0.2.1/24", "vantage_id": "fixture:tap"}},
        {
            "evidence_refs": [
                {
                    "artifact_id": "fixture",
                    "assertion": "topology",
                    "pointer": "/missing",
                }
            ]
        },
        {
            "evidence_refs": [
                {
                    "artifact_id": "fixture",
                    "assertion": "topology",
                    "byte_span": [1, 99999],
                }
            ]
        },
        {
            "evidence_refs": [
                {
                    "artifact_id": "missing",
                    "assertion": "topology",
                    "pointer": "/topology",
                }
            ]
        },
    ],
)
def test_policy_rejects_invalid_schema_modes_selectors_and_locators(changes):
    with pytest.raises(PolicyError):
        snapshot({**entry("bad", fixture("malformed")), **changes})


def test_policy_pins_and_registry_projection_are_checked_before_use():
    pair = fixture("pin")
    valid = entry("policy", pair)
    with pytest.raises(PolicyError, match="Duplicate policy"):
        snapshot(valid, {**valid, "network_scope_id": "different"})
    with pytest.raises(PolicyError, match="pinned Source Registry"):
        snapshot({**valid, "binding_id": str(uuid4())})
    manifest, kwargs = bundle(valid)
    for component in ("policy_documents", "registry_documents", "evidence_artifacts"):
        with pytest.raises(PolicyError, match="SHA-256"):
            load_policy_snapshot(manifest, **{**kwargs, component: {}})
    with pytest.raises(PolicyError, match="SHA-256"):
        load_policy_snapshot(manifest, **{**kwargs, "approved_sha256": "f" * 64})
    for malformed in (
        b'{"schema_version":1,"schema_version":1}',
        b'{"as_of":"\xff"}',
        b'{"x":NaN}',
    ):
        with pytest.raises(PolicyError, match="JSON or locator"):
            load_policy_snapshot(
                malformed, **{**kwargs, "approved_sha256": digest(malformed)}
            )
    approved = snapshot(valid)
    with pytest.raises(ValueError, match="frozen"):
        approved.entries[0].policy.network_scope_id = "mutated"


def test_same_snapshot_is_stable_when_batch_order_changes_and_bindings_differ():
    left = fixture("binding-left")
    item, raw = fixture("binding-right")
    changed = raw.model_copy(
        update={"source": raw.source.model_copy(update={"binding_id": uuid4()})}
    )
    right = item, changed
    approved = snapshot(entry("binding", left))
    expected = {
        pair[0].event.event_id: evaluate(pair, approved) for pair in (left, right)
    }
    replayed = {
        pair[0].event.event_id: evaluate(pair, approved) for pair in (right, left)
    }
    assert expected == replayed
    assert (
        expected[left[0].event.event_id].decisions[0].status
        is ResolutionStatus.RESOLVED
    )
    assert (
        expected[right[0].event.event_id].decisions[0].status
        is ResolutionStatus.UNRESOLVED
    )


def test_er_baselines_against_independent_synthetic_labels():
    other = registry(_OTHER_ENV)
    samples = {
        "a": fixture("same-flow", protocol=58, port=None, interface="tap-a"),
        "b": fixture("same-inventory", inventory=True, interface="tap-a"),
        "c": fixture("other-scope", protocol=58, port=None, interface="tap-b"),
        "d": fixture("other-environment", other, inventory=True, interface="tap-a"),
        "e": fixture("same-unknown-evidence", inventory=True, interface="tap-unknown"),
        "f": fixture("unlabelled", protocol=58, port=None, interface="tap-unknown"),
    }
    # Labels are fixed by the fixture author, including a same-identity occurrence
    # whose runtime evidence is deliberately withheld and one unknown label.
    labels = {"a": "true-a", "b": "true-a", "c": "true-b", "d": "true-c", "e": "true-a"}
    policies = [
        entry(
            k,
            samples[k],
            scope=scope,
            conditions={"vantage_id": "fixture:vantage", "interface_uid": interface},
        )
        for k, scope, interface in (
            ("a", _SCOPE, "tap-a"),
            ("b", _SCOPE, "tap-a"),
            ("c", "lab:segment-b", "tap-b"),
            ("d", _SCOPE, "tap-a"),
        )
    ]
    approved = snapshot(*policies, registries=(_REGISTRY, other))
    keys = {"ER-M1": {}, "ER-M2": {}, "ER-M3": {}}
    for label, pair in samples.items():
        result = evaluate(pair, approved)
        decision = next(
            d
            for d in result.decisions
            if d.role in {"source_endpoint", "inventory_address"}
        )
        assert decision.candidate_kind == "ip_address"
        candidate = next(
            c
            for c in extract_entities(pair[0]).candidates
            if c.ref_id == decision.ref_id
        )
        address = next(
            hint.value for hint in candidate.identity_hints if hint.kind == "ip"
        )
        keys["ER-M1"][label] = (4, address)
        keys["ER-M2"][label] = (result.environment_id, 4, address)
        keys["ER-M3"][label] = decision.canonical_id

    def measure(predictions):
        counts = Counter()
        for a, b in combinations(samples, 2):
            if a not in labels or b not in labels:
                counts["unknown"] += 1
                continue
            left, right = predictions[a], predictions[b]
            known = left is not None and right is not None
            same = labels[a] == labels[b]
            merge = known and left == right
            if merge:
                counts["tp" if same else "fp"] += 1
            elif same:
                counts["fn"] += 1
                counts["split" if known else "abstention"] += 1
        tp, fp, fn = (counts[key] for key in ("tp", "fp", "fn"))
        return {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "false_merge": fp,
            "false_split": counts["split"],
            "missed_by_abstention": counts["abstention"],
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "coverage": sum(key is not None for key in predictions.values())
            / len(predictions),
            "unknown_pairs": counts["unknown"],
        }

    metrics = {name: measure(predictions) for name, predictions in keys.items()}
    assert metrics == {
        "ER-M1": {
            "tp": 3,
            "fp": 7,
            "fn": 0,
            "false_merge": 7,
            "false_split": 0,
            "missed_by_abstention": 0,
            "precision": 3 / 10,
            "recall": 1,
            "coverage": 1,
            "unknown_pairs": 5,
        },
        "ER-M2": {
            "tp": 3,
            "fp": 3,
            "fn": 0,
            "false_merge": 3,
            "false_split": 0,
            "missed_by_abstention": 0,
            "precision": 1 / 2,
            "recall": 1,
            "coverage": 1,
            "unknown_pairs": 5,
        },
        "ER-M3": {
            "tp": 1,
            "fp": 0,
            "fn": 2,
            "false_merge": 0,
            "false_split": 0,
            "missed_by_abstention": 2,
            "precision": 1,
            "recall": 1 / 3,
            "coverage": 4 / 6,
            "unknown_pairs": 5,
        },
    }
    print(json.dumps(metrics, sort_keys=True))
