"""Materialize the reviewed OCSF profiles as a closed graph unit."""

import json
from collections import Counter
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from operator import attrgetter
from types import MappingProxyType

from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import read_json_object

from ...normalized_storage.models import GraphHandoffItem
from ..extraction.models import ExtractionResult, ExtractionStatus, HintKind
from ..resolution.models import (
    RESOLVER_VERSION,
    DeviceIdentity,
    EndpointIdentity,
    EvidenceIntegrityError,
    IPAddressIdentity,
    ResolutionContractError,
    ResolutionResult,
)
from ..resolution.service import VerifiedPolicyContext, _same_values, resolve_entities
from ..schema import (
    GRAPH_SCHEMA_VERSION,
    IDENTITY_VERSION,
    PROJECTION_VERSION,
    EntityKind,
    GraphNode,
    GraphRelationship,
    GraphSchemaError,
    NodeLabel,
    OriginKind,
    ParticipantRole,
    RecordKind,
    RelationshipType,
    ResolutionStatus,
    TimeKind,
    relationship_id,
    validate_node,
    validate_projection_unit,
)
from .models import (
    ProjectionContractError,
    ProjectionIntegrityError,
    ProjectionResult,
    ProjectionStatus,
    ProjectionUnit,
    SkipReason,
)

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def canonical_json(value) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def _digest(value) -> str:
    return sha256(canonical_json(value).encode("ascii")).hexdigest()


def _graph_properties(props, *, excluded=()):
    return {
        key: {"utc": value.astimezone(UTC).isoformat(timespec="milliseconds")}
        if isinstance(value, datetime)
        else value
        for key, value in props.items()
        if key not in excluded
    }


def projection_fingerprint(nodes, relationships) -> str:
    """Hash the semantic projection. Shared Entity display names are external."""
    node_rows = sorted(
        (
            validate_node(node),
            sorted(node.labels),
            _graph_properties(
                node.properties,
                excluded=("projection_fingerprint", "display_name"),
            ),
        )
        for node in nodes
    )
    edge_rows = sorted(
        (
            edge.properties["rel_id"],
            edge.kind,
            edge.start_id,
            edge.end_id,
            _graph_properties(edge.properties),
        )
        for edge in relationships
    )
    return _digest([1, node_rows, edge_rows])


def _raw_pin(pin):
    return {**asdict(pin), "raw_record_id": str(pin.raw_record_id)}


def _diagnostics(extracted):
    return tuple(sorted(canonical_json(asdict(item)) for item in extracted.diagnostics))


def _instant(milliseconds):
    if type(milliseconds) is not int:
        raise ProjectionContractError("Expected OCSF UTC epoch milliseconds")
    try:
        return _EPOCH + timedelta(milliseconds=milliseconds)
    except OverflowError:
        raise ProjectionContractError(
            "OCSF record time is outside the UTC range"
        ) from None


def _node(labels, props):
    return GraphNode(frozenset(labels), MappingProxyType(props))


def _record(handoff, extracted, resolved, payload):
    event = handoff.event
    flow = event.class_uid == 4001
    authentication = event.class_uid == 3002
    pins = [_raw_pin(pin) for pin in resolved.raw_references]
    props = {
        "record_id": resolved.record_id,
        "environment_id": str(event.environment_id),
        "source_id": str(event.source_id),
        "record_kind": (
            RecordKind.NETWORK_ACTIVITY if flow else
            RecordKind.AUTHENTICATION_ACTIVITY if authentication else
            RecordKind.DEVICE_INVENTORY
        ),
        "time_kind": (
            TimeKind.UNKNOWN if event.event_time is None else
            TimeKind.ACTIVITY_REPORTED if flow or authentication else
            TimeKind.SNAPSHOT_OBSERVED
        ),
        "class_uid": event.class_uid,
        "activity_id": event.mapping_ref.activity_id,
        "type_uid": event.mapping_ref.type_uid,
        "payload_sha256": event.payload_sha256,
        "mapping_id": event.mapping_ref.mapping_id,
        "mapping_version": event.mapping_ref.mapping_version,
        "mapping_sha256": event.mapping_ref.config_sha256,
        "ocsf_schema_version": event.schema_version,
        "ocsf_schema_sha256": event.schema_sha256,
        "ocsf_schema_compile_version": event.schema_compile_version,
        "graph_schema_version": GRAPH_SCHEMA_VERSION,
        "projection_version": PROJECTION_VERSION,
        "extraction_status": extracted.status,
        "extraction_profile_id": extracted.profile_ref.profile_id,
        "extraction_profile_version": extracted.profile_ref.version,
        "extraction_diagnostics": _diagnostics(extracted),
        "resolver_version": resolved.resolver_version,
        "policy_snapshot_sha256": resolved.policy_snapshot_ref.sha256,
        "policy_snapshot_as_of": resolved.policy_snapshot_ref.as_of,
        "raw_reference_pins": tuple(
            canonical_json({"version": 1, **pin}) for pin in pins
        ),
        "normalized_lineage_sha256": _digest(
            [
                1,
                event.processing_run_id,
                event.processing_unit_id,
                event.mapping_ref.model_dump(),
                event.lineage()[1:],
                event.validation_report_sha256,
                event.validation_correlation_id,
                event.validation_status,
                event.toolkit_version,
                event.evidence_quality_status,
                pins,
            ]
        ),
    }
    if event.event_time is not None:
        props["record_time"] = _instant(event.event_time)
    if flow:
        for key in ("start_time", "end_time"):
            if key in payload:
                props[key] = _instant(payload[key])
        connection = payload.get("connection_info")
        if (
            isinstance(connection, dict)
            and type(connection.get("protocol_num")) is int
            and 0 <= connection["protocol_num"] <= 255
        ):
            props["protocol_num"] = connection["protocol_num"]
        traffic = payload.get("cumulative_traffic")
        if isinstance(traffic, dict):
            for field in ("bytes", "packets"):
                if field in traffic:
                    props[f"cumulative_{field}"] = traffic[field]
    if "status_id" in payload:
        props["status_id"] = payload["status_id"]
    labels = (
        (NodeLabel.NORMALIZED_RECORD, NodeLabel.EVENT)
        if flow or authentication
        else (NodeLabel.NORMALIZED_RECORD,)
    )
    return _node(labels, props)


def _evidence_refs(decision, snapshot):
    groups = (
        [(None, decision.evidence)]
        if decision.status is not ResolutionStatus.AMBIGUOUS
        else [(group.identity.entity_id, group.evidence) for group in decision.support]
    )
    return tuple(
        sorted(
            {
                canonical_json(
                    {
                        "version": 1,
                        "policy_snapshot_sha256": snapshot.sha256,
                        "policy": asdict(evidence.policy_ref),
                        "approval_ref": evidence.approval_ref,
                        "mode": evidence.mode,
                        "raw": _raw_pin(evidence.raw_ref),
                        "normalized_field": evidence.normalized_field,
                        "interface_field": evidence.interface_field,
                        "vantage_id": evidence.vantage_id,
                        "issuer_ref": evidence.issuer_ref,
                        "competing_target_id": competing,
                        "artifact": asdict(locator),
                    }
                )
                for competing, entries in groups
                for evidence in entries
                for locator in evidence.locators
            }
        )
    )


def _reference(candidate, decision, scope, snapshot):
    props = {
        **scope,
        "ref_id": candidate.ref_id,
        "object_path": candidate.object_path,
        "occurrence_index": candidate.occurrence_index,
        "candidate_kind": candidate.candidate_kind,
        "resolution_status": decision.status,
        "resolution_reasons": tuple(sorted(decision.diagnostics)),
        "resolution_evidence": _evidence_refs(decision, snapshot),
    }
    hints = {hint.kind: hint.value for hint in candidate.identity_hints}
    for hint, field in (
        (HintKind.IP, "ip_value"),
        (HintKind.HOSTNAME, "observed_name"),
        (HintKind.USERNAME, "observed_name"),
        (HintKind.PROTOCOL_NUM, "protocol_num"),
    ):
        if hint in hints:
            props[field] = hints[hint]
    if candidate.candidate_kind is EntityKind.ENDPOINT:
        props["port"] = hints[HintKind.PORT]
    if decision.verified_scope is not None:
        props["network_scope_id"] = decision.verified_scope
    return _node((NodeLabel.ENTITY_REF,), props)


def _entity(identity):
    address = identity.address if isinstance(identity, EndpointIdentity) else identity
    common = {
        "entity_id": identity.entity_id,
        "environment_id": str(address.environment_id),
        "identity_namespace": address.identity_namespace,
        "identity_version": IDENTITY_VERSION,
    }
    if isinstance(identity, DeviceIdentity):
        return _node(
            (NodeLabel.ENTITY, NodeLabel.DEVICE),
            {
                **common,
                "entity_kind": EntityKind.DEVICE,
                "identity_type": "device_uid",
                "identity_value": identity.device_uid,
                "device_uid": identity.device_uid,
            },
        )
    network = {
        **common,
        "network_scope_id": address.network_scope_id,
        "ip_value": address.canonical_ip,
    }
    if isinstance(identity, IPAddressIdentity):
        return _node(
            (NodeLabel.ENTITY, NodeLabel.IP_ADDRESS),
            {
                **network,
                "entity_kind": EntityKind.IP_ADDRESS,
                "identity_type": "ip_address",
                "ip_version": address.ip_family,
                "identity_value": canonical_json(
                    [address.network_scope_id, address.ip_family, address.canonical_ip]
                ),
            },
        )
    return _node(
        (NodeLabel.ENTITY, NodeLabel.ENDPOINT),
        {
            **network,
            "entity_kind": EntityKind.ENDPOINT,
            "identity_type": "transport_tuple",
            "port": identity.port,
            "protocol_num": identity.protocol_num,
            "identity_value": canonical_json(
                [
                    address.network_scope_id,
                    address.canonical_ip,
                    identity.port,
                    identity.protocol_num,
                ]
            ),
        },
    )


def _add(index, key, item):
    if index.setdefault(key, item) != item:
        raise ProjectionContractError(
            "One graph ID has conflicting identities in the unit"
        )


def _edge(edges, kind, start, end, env, origin, *, locator=None, role=None, **fields):
    locator = locator or {}
    rel_id = relationship_id(
        kind,
        env,
        start,
        end,
        role=role,
        object_path=locator.get("object_path"),
        occurrence_index=locator.get("occurrence_index"),
    )
    props = {
        "rel_id": rel_id,
        "environment_id": env,
        "origin_kind": origin,
        **locator,
        **fields,
    }
    if role is not None:
        props["role"] = role
    _add(edges, rel_id, GraphRelationship(kind, start, end, MappingProxyType(props)))


def _resolution_edges(nodes, edges, ref, decision, resolved, env):
    identity = decision.canonical_identity
    if identity is None:
        return
    _add(nodes, identity.entity_id, _entity(identity))
    _edge(
        edges,
        RelationshipType.RESOLVED_TO,
        decision.ref_id,
        identity.entity_id,
        env,
        OriginKind.DERIVED,
        resolver_version=resolved.resolver_version,
        resolution_basis=canonical_json(decision.resolution_basis),
        evidence_refs=ref.properties["resolution_evidence"],
    )
    address = decision.companion_address
    if address is not None:
        _add(nodes, address.entity_id, _entity(address))
        _edge(
            edges,
            RelationshipType.HAS_ADDRESS,
            identity.entity_id,
            address.entity_id,
            env,
            OriginKind.DERIVED,
            network_scope_id=address.network_scope_id,
        )


def _observation(nodes, edges, observation, scope):
    locator = {
        "record_id": scope["record_id"],
        "object_path": observation.object_path,
        "occurrence_index": observation.occurrence_index,
    }
    fields = {
        name: getattr(observation, name)
        for name in (
            "observed_hostname",
            "observed_ip",
            "observed_mac",
            "os_name",
            "os_version",
            "os_type_id",
        )
        if getattr(observation, name) is not None
    }
    identity = observation.observation_id
    nodes[identity] = _node(
        (NodeLabel.OBSERVATION,),
        {
            **scope,
            **locator,
            "observation_id": identity,
            "observed_at": observation.observed_at,
            "observation_kind": "device_inventory",
            "origin_kind": observation.origin_kind,
            **fields,
        },
    )
    _edge(
        edges,
        RelationshipType.HAS_OBSERVATION,
        scope["record_id"],
        identity,
        scope["environment_id"],
        observation.origin_kind,
        locator=locator,
    )
    _edge(
        edges,
        RelationshipType.REFERS_TO,
        identity,
        observation.subject_ref_id,
        scope["environment_id"],
        observation.origin_kind,
        locator=locator,
    )


def validate_graph_shape(nodes, edges):
    """Check invariants of one complete record and its selected graph neighborhood."""
    validate_projection_unit(nodes, edges)
    roots = [node for node in nodes if NodeLabel.NORMALIZED_RECORD in node.labels]
    if len(roots) != 1:
        raise GraphSchemaError("projection requires one record root")
    root = roots[0].properties
    if root["extraction_status"] not in (
        ExtractionStatus.EXTRACTED,
        ExtractionStatus.PARTIAL,
    ):
        raise GraphSchemaError("record has a non-projectable extraction status")
    outgoing = Counter((edge.kind, edge.start_id) for edge in edges)
    incoming = Counter((edge.kind, edge.end_id) for edge in edges)
    roles = [
        edge.properties["role"]
        for edge in edges
        if edge.kind is RelationshipType.HAS_PARTICIPANT
    ]
    if not roles or len(roles) != len(set(roles)):
        raise GraphSchemaError("record requires unique participant roles")
    if root["extraction_status"] == ExtractionStatus.EXTRACTED:
        required = {
            4001: {ParticipantRole.SOURCE_ENDPOINT, ParticipantRole.DESTINATION_ENDPOINT},
            3002: {ParticipantRole.AUTHENTICATED_USER, ParticipantRole.SOURCE_ENDPOINT},
            5001: {ParticipantRole.INVENTORY_SUBJECT},
        }[root["class_uid"]]
        if not required.issubset(roles):
            raise GraphSchemaError("complete extraction lacks a required participant")
    if outgoing[RelationshipType.HAS_OBSERVATION, root["record_id"]] > 1:
        raise GraphSchemaError("multiple observations for one inventory record")
    for node in nodes:
        props = node.properties
        if props["environment_id"] != root["environment_id"]:
            raise GraphSchemaError("projection contains a foreign environment")
        if NodeLabel.ENTITY in node.labels:
            entity_id = props["entity_id"]
            if (
                incoming[RelationshipType.RESOLVED_TO, entity_id]
                + incoming[RelationshipType.HAS_ADDRESS, entity_id]
                == 0
            ):
                raise GraphSchemaError("orphan canonical entity")
            continue
        if (props["record_id"], props["source_id"]) != (
            root["record_id"],
            root["source_id"],
        ):
            raise GraphSchemaError("projection contains foreign recorded evidence")
        if NodeLabel.ENTITY_REF in node.labels:
            if incoming[RelationshipType.HAS_PARTICIPANT, props["ref_id"]] != 1:
                raise GraphSchemaError("orphan or multiply attached reference")
            scoped = props["resolution_status"] == ResolutionStatus.RESOLVED and props[
                "candidate_kind"
            ] in (EntityKind.IP_ADDRESS, EntityKind.ENDPOINT)
            if scoped != ("network_scope_id" in props):
                raise GraphSchemaError(
                    "reference verified scope differs from resolution status"
                )
        elif NodeLabel.OBSERVATION in node.labels:
            identity = props["observation_id"]
            if (
                incoming[RelationshipType.HAS_OBSERVATION, identity] != 1
                or outgoing[RelationshipType.REFERS_TO, identity] != 1
            ):
                raise GraphSchemaError(
                    "observation must attach to one record and one subject"
                )
    by_ref = {
        node.properties["ref_id"]: node.properties
        for node in nodes
        if NodeLabel.ENTITY_REF in node.labels
    }
    for edge in edges:
        if edge.kind is RelationshipType.RESOLVED_TO and (
            tuple(edge.properties["evidence_refs"])
            != tuple(by_ref[edge.start_id]["resolution_evidence"])
            or edge.properties["resolver_version"] != root["resolver_version"]
        ):
            raise GraphSchemaError(
                "resolution edge evidence or version differs from its record"
            )
    return root


def validate_unit(unit: ProjectionUnit) -> None:
    try:
        root = validate_graph_shape(unit.nodes, unit.relationships)
        meta = {
            "record_id": unit.record_id,
            "environment_id": str(unit.environment_id),
            "source_id": str(unit.source_id),
            "payload_sha256": unit.payload_sha256,
            "graph_schema_version": unit.graph_schema_version,
            "projection_version": unit.projection_version,
            "extraction_profile_id": unit.profile_ref.profile_id,
            "extraction_profile_version": unit.profile_ref.version,
            "resolver_version": unit.resolver_version,
            "policy_snapshot_sha256": unit.policy_snapshot_ref.sha256,
            "policy_snapshot_as_of": unit.policy_snapshot_ref.as_of,
            "extraction_status": unit.extraction_status,
            "projection_fingerprint": unit.fingerprint,
            "extraction_diagnostics": _diagnostics(unit),
        }
        if (
            any(root.get(key) != value for key, value in meta.items())
            or projection_fingerprint(unit.nodes, unit.relationships)
            != unit.fingerprint
        ):
            raise GraphSchemaError("projection unit metadata or fingerprint differs")
        if not root["raw_reference_pins"] or not root["normalized_lineage_sha256"]:
            raise GraphSchemaError("missing recorded lineage")
    except (GraphSchemaError, KeyError) as exc:
        raise ProjectionContractError(str(exc)) from None


def _build_verified_projection(handoff, extracted, resolved):
    record_id = resolved.record_id
    if extracted.status is ExtractionStatus.UNSUPPORTED_PROFILE:
        return ProjectionResult(
            record_id,
            ProjectionStatus.SKIPPED,
            skip_reason=SkipReason.UNSUPPORTED_PROFILE,
            diagnostics=extracted.diagnostics,
        )
    if extracted.status is ExtractionStatus.PARTIAL and not extracted.candidates:
        return ProjectionResult(
            record_id,
            ProjectionStatus.SKIPPED,
            skip_reason=SkipReason.PARTIAL_WITHOUT_CANDIDATES,
            diagnostics=extracted.diagnostics,
        )
    if (
        extracted.status not in (ExtractionStatus.EXTRACTED, ExtractionStatus.PARTIAL)
        or resolved.resolver_version != RESOLVER_VERSION
    ):
        raise ProjectionContractError("Unsupported upstream status or resolver version")
    decisions = {item.ref_id: item for item in resolved.decisions}
    if len(decisions) != len(resolved.decisions) or decisions.keys() != {
        item.ref_id for item in extracted.candidates
    }:
        raise ProjectionContractError(
            "Resolution decisions do not match participant occurrences"
        )
    payload = read_json_object(handoff.event.payload_json.encode("utf-8"))
    root = _record(handoff, extracted, resolved, payload)
    scope = {
        key: root.properties[key]
        for key in ("record_id", "environment_id", "source_id")
    }
    nodes = {record_id: root}
    edges = {}
    for candidate in extracted.candidates:
        decision = decisions[candidate.ref_id]
        if (
            decision.role,
            decision.candidate_kind,
            decision.object_path,
            decision.occurrence_index,
        ) != (
            candidate.role,
            candidate.candidate_kind,
            candidate.object_path,
            candidate.occurrence_index,
        ):
            raise ProjectionContractError(
                "Resolution decision occurrence differs from extraction"
            )
        ref = _reference(candidate, decision, scope, resolved.policy_snapshot_ref)
        _add(nodes, candidate.ref_id, ref)
        _edge(
            edges,
            RelationshipType.HAS_PARTICIPANT,
            record_id,
            candidate.ref_id,
            scope["environment_id"],
            OriginKind.NORMALIZED,
            locator={
                key: ref.properties[key]
                for key in ("record_id", "object_path", "occurrence_index")
            },
            role=candidate.role,
        )
        _resolution_edges(
            nodes, edges, ref, decision, resolved, scope["environment_id"]
        )
    if extracted.observation is not None:
        _observation(nodes, edges, extracted.observation, scope)
    relationships = tuple(edges[key] for key in sorted(edges))
    try:
        fingerprint = projection_fingerprint(tuple(nodes.values()), relationships)
    except GraphSchemaError as exc:
        raise ProjectionContractError(str(exc)) from None
    nodes[record_id] = _node(
        root.labels, {**root.properties, "projection_fingerprint": fingerprint}
    )
    unit = ProjectionUnit(
        record_id,
        resolved.environment_id,
        resolved.source_id,
        resolved.payload_sha256,
        GRAPH_SCHEMA_VERSION,
        PROJECTION_VERSION,
        extracted.profile_ref,
        resolved.resolver_version,
        resolved.policy_snapshot_ref,
        extracted.status,
        extracted.diagnostics,
        tuple(nodes[key] for key in sorted(nodes)),
        relationships,
        fingerprint,
    )
    validate_unit(unit)
    return unit


def build_projection(
    handoff: GraphHandoffItem,
    extracted: ExtractionResult,
    resolved: ResolutionResult,
    *,
    context: VerifiedPolicyContext,
) -> ProjectionUnit | ProjectionResult:
    """Public builder checks supplied results against the same verified policy context."""
    if not isinstance(resolved, ResolutionResult):
        raise ProjectionContractError("Expected a verified resolution result")
    try:
        actual = resolve_entities(handoff, extracted, context)
    except EvidenceIntegrityError as exc:
        raise ProjectionIntegrityError(str(exc)) from None
    except ResolutionContractError as exc:
        raise ProjectionContractError(str(exc)) from None
    key = attrgetter("ref_id")
    if not _same_values(
        replace(resolved, decisions=tuple(sorted(resolved.decisions, key=key))),
        replace(actual, decisions=tuple(sorted(actual.decisions, key=key))),
    ):
        raise ProjectionContractError(
            "Resolution differs from the verified handoff and policy"
        )
    return _build_verified_projection(handoff, extracted, actual)
