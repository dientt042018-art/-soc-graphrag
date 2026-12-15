"""Unit contracts for the projection builder and retained identity evidence."""

import json
from dataclasses import replace

import pytest
from test_entity_extraction import with_event, with_payload
from test_entity_resolution import bundle, entry, exact_entry, fixture, raw_ref

from soc_graphrag.modules.knowledge_graph.extraction import extract_entities
from soc_graphrag.modules.knowledge_graph.projection import (
    GraphProjectionService,
    ProjectionArtifacts,
    ProjectionContractError,
    ProjectionIntegrityError,
    ProjectionStatus,
    build_projection,
)
from soc_graphrag.modules.knowledge_graph.projection.builder import (
    projection_fingerprint,
    validate_unit,
)
from soc_graphrag.modules.knowledge_graph.resolution import (
    prepare_policy_context,
    resolve_entities,
)
from soc_graphrag.modules.knowledge_graph.schema import NodeLabel, RelationshipType


def approved(artifacts, *policies, **options):
    manifest, documents = bundle(*policies, **options)
    return artifacts.retain_snapshot(manifest, **documents)


def build(pair, snapshot):
    item, raw = pair
    extracted = extract_entities(item)
    context = prepare_policy_context(item, snapshot, {raw.raw_record_id: raw}.get)
    resolved = resolve_entities(item, extracted, context)
    return build_projection(item, extracted, resolved, context=context)


def root(unit):
    return next(
        node for node in unit.nodes if NodeLabel.NORMALIZED_RECORD in node.labels
    )


def refs(unit):
    return {
        node.properties["object_path"]: node.properties
        for node in unit.nodes
        if NodeLabel.ENTITY_REF in node.labels
    }


def relations(unit, kind):
    return [edge for edge in unit.relationships if edge.kind is kind]


@pytest.fixture
def artifacts(tmp_path):
    return ProjectionArtifacts(tmp_path / "graph-evidence")


def test_flow_projection_deduplicates_shared_endpoint_and_preserves_zero(artifacts):
    item, raw = fixture("project-duplicate")
    endpoint = {
        "ip": "192.0.2.20",
        "port": 0,
        "network_scope_id": 1,
        "network_scope": "Internal",
    }
    pair = (
        with_payload(
            item,
            src_endpoint=endpoint,
            dst_endpoint=endpoint,
            cumulative_traffic={"bytes": 0, "packets": 1},
        ),
        raw,
    )
    snapshot = approved(
        artifacts, entry("source", pair), entry("destination", pair, index=1)
    )
    unit = build(pair, snapshot)
    assert root(unit).labels == {NodeLabel.NORMALIZED_RECORD, NodeLabel.EVENT}
    props = root(unit).properties
    assert (
        props["cumulative_bytes"],
        props["cumulative_packets"],
        props["protocol_num"],
    ) == (0, 1, 6)
    assert "ingested_at" not in props and "payload_json" not in props
    assert len(unit.nodes) == 5
    assert len(relations(unit, RelationshipType.HAS_ADDRESS)) == 1
    assert len(relations(unit, RelationshipType.RESOLVED_TO)) == 2
    assert len(relations(unit, RelationshipType.HAS_PARTICIPANT)) == 2
    assert all(
        p["port"] == 0 and p["network_scope_id"] == "lab:segment-a"
        for p in refs(unit).values()
    )
    assert set(refs(unit)) == {"/src_endpoint", "/dst_endpoint"}
    assert (
        projection_fingerprint(
            tuple(reversed(unit.nodes)), tuple(reversed(unit.relationships))
        )
        == unit.fingerprint
    )
    assert build(pair, snapshot) == unit


def test_inventory_device_ip_and_observation_have_independent_roles(artifacts):
    pair = fixture("project-device", inventory=True, uid="Asset-AbC")
    snapshot = approved(
        artifacts, entry("device", pair, index=0), entry("inventory-address", pair)
    )
    unit = build(pair, snapshot)
    assert root(unit).labels == {NodeLabel.NORMALIZED_RECORD}
    assert {
        tuple(node.labels) for node in unit.nodes if NodeLabel.ENTITY in node.labels
    } == {
        tuple(frozenset((NodeLabel.ENTITY, NodeLabel.DEVICE))),
        tuple(frozenset((NodeLabel.ENTITY, NodeLabel.IP_ADDRESS))),
    }
    roles = {
        edge.properties["role"]
        for edge in relations(unit, RelationshipType.HAS_PARTICIPANT)
    }
    assert roles == {"inventory_subject", "inventory_address"}
    [edge] = relations(unit, RelationshipType.REFERS_TO)
    assert edge.end_id == refs(unit)["/device"]["ref_id"]
    assert edge.end_id != refs(unit)["/device/ip"]["ref_id"]
    [obs] = [node for node in unit.nodes if node.labels == {NodeLabel.OBSERVATION}]
    assert "valid_from" not in obs.properties and "valid_to" not in obs.properties
    assert obs.properties["observed_at"] == root(unit).properties["record_time"]


def test_unresolved_ip_fallback_drops_unused_port_and_ocsf_scope(artifacts):
    item, raw = fixture("project-unused-port", protocol=58, port=0)
    pair = (
        with_payload(
            item,
            src_endpoint={
                "ip": "192.0.2.20",
                "port": 0,
                "network_scope": "Internal",
                "network_scope_id": 1,
            },
        ),
        raw,
    )
    unit = build(pair, approved(artifacts))
    source = refs(unit)["/src_endpoint"]
    assert source["candidate_kind"] == "ip_address" and source["protocol_num"] == 58
    assert source["resolution_status"] == "UNRESOLVED"
    assert "port" not in source and "network_scope_id" not in source
    assert not relations(unit, RelationshipType.RESOLVED_TO)


def test_competing_and_incomplete_evidence_do_not_emit_canonical_nodes(artifacts):
    pair = fixture("project-ambiguous")
    snapshot = approved(
        artifacts, entry("first", pair), entry("second", pair, scope="lab:other")
    )
    unit = build(pair, snapshot)
    source = refs(unit)["/src_endpoint"]
    assert (
        source["resolution_status"] == "AMBIGUOUS" and "network_scope_id" not in source
    )
    assert (
        len(
            {
                json.loads(wire)["competing_target_id"]
                for wire in source["resolution_evidence"]
            }
        )
        == 2
    )
    assert all(NodeLabel.ENTITY not in node.labels for node in unit.nodes)
    assert not relations(unit, RelationshipType.RESOLVED_TO)
    artifacts.verify_unit(unit, snapshot)
    item, first = pair
    _, second = fixture("project-other-raw")
    item = replace(item, raw_references=(raw_ref(first, 0), raw_ref(second, 1)))
    limited = approved(artifacts, exact_entry("one-raw", (item, first)))
    context = prepare_policy_context(
        item, limited, {first.raw_record_id: first, second.raw_record_id: second}.get
    )
    extracted = extract_entities(item)
    resolved = resolve_entities(item, extracted, context)
    incomplete = build_projection(item, extracted, resolved, context=context)
    source = refs(incomplete)["/src_endpoint"]
    assert (
        source["resolution_status"] == "UNRESOLVED" and "network_scope_id" not in source
    )
    assert source["resolution_reasons"] == ("INSUFFICIENT_RAW_COVERAGE",)
    assert {
        json.loads(line)["raw"]["ordinal"] for line in source["resolution_evidence"]
    } == {0}
    assert not relations(incomplete, RelationshipType.RESOLVED_TO)
    artifacts.verify_unit(incomplete, limited)


def test_partial_and_unsupported_skip_policy_and_invalid_input(artifacts):
    item, raw = fixture("project-partial")
    snapshot = approved(artifacts)
    partial = build((with_payload(item, dst_endpoint=None), raw), snapshot)
    assert partial.extraction_status == "PARTIAL"
    assert set(refs(partial)) == {"/src_endpoint"}
    assert (
        json.loads(root(partial).properties["extraction_diagnostics"][0])["path"]
        == "/dst_endpoint"
    )
    result = build(
        (with_payload(item, src_endpoint=None, dst_endpoint=None), raw), snapshot
    )
    assert (result.status, result.skip_reason) == (
        ProjectionStatus.SKIPPED,
        "PARTIAL_WITHOUT_CANDIDATES",
    )
    ref = item.event.mapping_ref.model_copy(update={"mapping_id": "unreviewed"})
    result = build((with_event(item, mapping_ref=ref), raw), snapshot)
    assert result.skip_reason == "UNSUPPORTED_PROFILE"
    service = GraphProjectionService(None)
    with pytest.raises(ProjectionContractError):
        service.project(with_event(item, graph_eligible=False), snapshot, lambda _: raw)
    with pytest.raises(ProjectionIntegrityError):
        service.project(item, snapshot, lambda _: None)


def test_public_builder_refuses_forged_decisions_and_pins(artifacts):
    pair = fixture("project-forged")
    item, raw = pair
    snapshot = approved(artifacts, entry("domain", pair))
    context = prepare_policy_context(item, snapshot, lambda _: raw)
    extracted = extract_entities(item)
    resolution = resolve_entities(item, extracted, context)
    duplicate = (resolution.decisions[0],) * 2
    for forged in (
        replace(resolution, decisions=duplicate),
        replace(resolution, decisions=()),
        replace(resolution, payload_sha256="4" * 64),
        replace(resolution, resolver_version="999.0.0"),
        replace(
            resolution, policy_snapshot_ref=replace(snapshot.reference, sha256="6" * 64)
        ),
        replace(resolution, raw_references=()),
    ):
        with pytest.raises(ProjectionContractError, match="verified handoff"):
            build_projection(item, extracted, forged, context=context)
    reverse = replace(resolution, decisions=tuple(reversed(resolution.decisions)))
    assert build_projection(item, extracted, reverse, context=context) == build(
        pair, snapshot
    )


def test_evidence_artifact_round_trip_and_corruption(artifacts):
    pair = fixture("project-artifact")
    snapshot = approved(artifacts, entry("policy", pair))
    unit = build(pair, snapshot)
    artifacts.verify_unit(unit, snapshot)
    [edge] = relations(unit, RelationshipType.RESOLVED_TO)
    [proof] = [json.loads(wire) for wire in edge.properties["evidence_refs"]]
    manifest = json.loads(artifacts.read(proof["policy_snapshot_sha256"]))
    assert manifest["policies"] == [proof["policy"]]
    policy = json.loads(artifacts.read(proof["policy"]["sha256"]))
    assert policy["policy_id"] == "policy"
    where = proof["artifact"]
    assert (
        json.loads(artifacts.read(where["artifact_sha256"]))[
            where["pointer"].lstrip("/")
        ]
        == "synthetic segments"
    )
    [pin] = [json.loads(wire) for wire in root(unit).properties["raw_reference_pins"]]
    assert pin == {"version": 1, **proof["raw"]}
    assert pin["sha256"] == pair[1].payload_sha256 and pin["ordinal"] == 0
    validate_unit(unit)
    path = artifacts.directory / where["artifact_sha256"]
    path.unlink()
    with pytest.raises(ProjectionIntegrityError, match="unavailable"):
        artifacts.verify_unit(unit)
    path.write_bytes(b"other bytes")
    with pytest.raises(ProjectionIntegrityError, match="bytes differ"):
        artifacts.verify_unit(unit)
