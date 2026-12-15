"""Local validation and stable identities for the P0 Knowledge Graph schema."""

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from hashlib import sha256
from ipaddress import ip_address
from uuid import UUID

from soc_graphrag.cdm_core.resources import (
    SCHEMA_COMPILE_VERSION,
    SCHEMA_SHA256,
    SCHEMA_VERSION,
)

from ..normalization.source_adapter.json_pointer import (
    InvalidJsonPointer,
    parse_pointer,
)
from ..normalized_storage.models import NormalizedEvent

GRAPH_SCHEMA_VERSION = "1.0.0"
PROJECTION_VERSION = "1.2.0"
IDENTITY_VERSION = 1


class NodeLabel(StrEnum):
    NORMALIZED_RECORD = "NormalizedRecord"
    EVENT = "Event"
    ENTITY = "Entity"
    ENTITY_REF = "EntityRef"
    IP_ADDRESS = "IPAddress"
    ENDPOINT = "Endpoint"
    DEVICE = "Device"
    OBSERVATION = "Observation"


class RelationshipType(StrEnum):
    HAS_PARTICIPANT = "HAS_PARTICIPANT"
    HAS_ADDRESS = "HAS_ADDRESS"
    HAS_OBSERVATION = "HAS_OBSERVATION"
    REFERS_TO = "REFERS_TO"
    RESOLVED_TO = "RESOLVED_TO"


class RecordKind(StrEnum):
    NETWORK_ACTIVITY = "network_activity"
    AUTHENTICATION_ACTIVITY = "authentication_activity"
    DEVICE_INVENTORY = "device_inventory"


class TimeKind(StrEnum):
    ACTIVITY_REPORTED = "activity_reported"
    SNAPSHOT_OBSERVED = "snapshot_observed"
    UNKNOWN = "unknown"


class EntityKind(StrEnum):
    IP_ADDRESS = "ip_address"
    ENDPOINT = "endpoint"
    DEVICE = "device"
    ACCOUNT = "account"


class ParticipantRole(StrEnum):
    SOURCE_ENDPOINT = "source_endpoint"
    DESTINATION_ENDPOINT = "destination_endpoint"
    INVENTORY_SUBJECT = "inventory_subject"
    INVENTORY_ADDRESS = "inventory_address"
    AUTHENTICATED_USER = "authenticated_user"


class ResolutionStatus(StrEnum):
    UNRESOLVED = "UNRESOLVED"
    AMBIGUOUS = "AMBIGUOUS"
    RESOLVED = "RESOLVED"


class OriginKind(StrEnum):
    SOURCE_REPORTED = "source_reported"
    NORMALIZED = "normalized"
    DERIVED = "derived"


class GraphSchemaError(ValueError):
    """The supplied graph shape or identity violates the P0 contract."""


@dataclass(frozen=True, slots=True)
class GraphNode:
    labels: frozenset[str]
    properties: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class GraphRelationship:
    kind: RelationshipType
    start_id: str
    end_id: str
    properties: Mapping[str, object]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise GraphSchemaError(message)


def _text(value: object) -> None:
    _require(
        isinstance(value, str) and bool(value) and value == value.strip(),
        "expected non-blank STRING",
    )


def _component(value: object) -> None:
    _text(value)
    _require(
        value.casefold()
        not in {"unknown", "unspecified", "n/a", "none", "null", "undefined"},
        "identity component cannot be a placeholder",
    )


def _integer(value: object) -> None:
    _require(
        type(value) is int and 0 <= value < 2**63,
        "expected non-negative 64-bit INTEGER",
    )


def _port(value: object) -> None:
    _integer(value)
    _require(value <= 65535, "port is outside 0..65535")


def _protocol(value: object) -> None:
    _integer(value)
    _require(value <= 255, "IP protocol number is outside 0..255")


def _transport(value: object) -> None:
    _protocol(value)
    _require(value in (6, 17, 132), "endpoint requires TCP, UDP or SCTP")


def _digest(value: object) -> None:
    _require(
        isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None,
        "expected lowercase SHA-256",
    )


def _uuid(value: object, version: int) -> None:
    if isinstance(value, str):
        try:
            parsed = UUID(value)
        except ValueError:
            pass
        else:
            if parsed.version == version and str(parsed) == value:
                return
    raise GraphSchemaError(f"expected canonical UUIDv{version}")


def _scope(value: object) -> None:
    _uuid(value, 4)


def _record_uuid(value: object) -> None:
    _uuid(value, 5)


def _pointer(value: object) -> None:
    _text(value)
    try:
        parse_pointer(value)
    except InvalidJsonPointer:
        raise GraphSchemaError("expected normalized object JSON Pointer") from None


def _instant(value: object) -> None:
    _require(
        isinstance(value, datetime)
        and value.utcoffset() == timedelta(0)
        and value.microsecond % 1000 == 0,
        "expected UTC datetime at millisecond precision",
    )


def _ip_version(value: object) -> int:
    _text(value)
    try:
        parsed = ip_address(value)
    except ValueError:
        raise GraphSchemaError("expected canonical IP address") from None
    _require(
        str(parsed) == value and "%" not in value,
        "expected canonical IP address without a zone suffix",
    )
    return parsed.version


def _evidence_refs(value: object) -> None:
    _require(
        isinstance(value, (tuple, list)) and bool(value),
        "expected non-empty evidence reference list",
    )
    for ref in value:
        _component(ref)


def _strings(value: object) -> None:
    _require(isinstance(value, (tuple, list)), "expected a list of strings")
    for item in value:
        _text(item)


def _canonical(parts: tuple) -> str:
    return json.dumps(parts, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def _stable_id(kind: str, *parts: str | int) -> str:
    return sha256(
        _canonical((IDENTITY_VERSION, kind, *parts)).encode("utf-8")
    ).hexdigest()


def normalized_record_id(event: NormalizedEvent) -> str:
    """Use the eligible handoff's UUIDv5 without re-keying by payload or time."""
    _require(event.graph_eligible is True, "normalized record is not graph eligible")
    result = str(event.event_id)
    _record_uuid(result)
    return result


def entity_id(
    environment_id: str,
    entity_kind: EntityKind,
    identity_namespace: str,
    identity_type: str,
    identity_value: str,
) -> str:
    """Canonical key for an issuer-scoped scalar identity."""
    _scope(environment_id)
    _require(
        entity_kind is EntityKind.DEVICE and identity_type == "device_uid",
        "P0 issuer-scoped entity keys require a Device UID",
    )
    for part in (identity_namespace, identity_type, identity_value):
        _component(part)
    return _stable_id(
        "Entity",
        environment_id,
        entity_kind,
        identity_namespace,
        identity_type,
        identity_value,
    )


def device_id(environment_id: str, identity_namespace: str, device_uid: str) -> str:
    return entity_id(
        environment_id, EntityKind.DEVICE, identity_namespace, "device_uid", device_uid
    )


def ip_address_id(
    environment_id: str, identity_namespace: str, network_scope_id: str, ip_value: str
) -> str:
    _scope(environment_id)
    _component(identity_namespace)
    _component(network_scope_id)
    return _stable_id(
        "IPAddress",
        environment_id,
        identity_namespace,
        network_scope_id,
        _ip_version(ip_value),
        ip_value,
    )


def endpoint_id(
    environment_id: str,
    identity_namespace: str,
    network_scope_id: str,
    ip_value: str,
    port: int,
    protocol_num: int,
) -> str:
    _scope(environment_id)
    _component(identity_namespace)
    _component(network_scope_id)
    _ip_version(ip_value)
    _port(port)
    _transport(protocol_num)
    return _stable_id(
        "Endpoint",
        environment_id,
        identity_namespace,
        network_scope_id,
        ip_value,
        port,
        protocol_num,
    )


def _check_locator(
    environment_id: str, record_id: str, object_path: str, occurrence_index: int
) -> None:
    _scope(environment_id)
    _record_uuid(record_id)
    _pointer(object_path)
    _integer(occurrence_index)


def entity_ref_id(
    environment_id: str, record_id: str, object_path: str, occurrence_index: int
) -> str:
    _check_locator(environment_id, record_id, object_path, occurrence_index)
    return _stable_id(
        "EntityRef", environment_id, record_id, object_path, occurrence_index
    )


def observation_id(
    environment_id: str,
    record_id: str,
    observation_kind: str,
    object_path: str,
    occurrence_index: int,
) -> str:
    _check_locator(environment_id, record_id, object_path, occurrence_index)
    _require(observation_kind == "device_inventory", "unsupported P0 observation kind")
    return _stable_id(
        "Observation",
        environment_id,
        record_id,
        observation_kind,
        object_path,
        occurrence_index,
    )


def relationship_id(
    kind: RelationshipType,
    environment_id: str,
    start_id: str,
    end_id: str,
    *,
    role: ParticipantRole | None = None,
    object_path: str | None = None,
    occurrence_index: int | None = None,
) -> str:
    _require(
        isinstance(kind, RelationshipType), "expected a supported relationship type"
    )
    _scope(environment_id)
    _digest(end_id)
    if kind in (RelationshipType.HAS_PARTICIPANT, RelationshipType.HAS_OBSERVATION):
        _record_uuid(start_id)
    else:
        _digest(start_id)
    if kind in (RelationshipType.RESOLVED_TO, RelationshipType.HAS_ADDRESS):
        _require(
            role is object_path is occurrence_index is None,
            "unexpected occurrence discriminator",
        )
        return _stable_id(kind, environment_id, start_id)
    _pointer(object_path)
    _integer(occurrence_index)
    if kind is RelationshipType.HAS_PARTICIPANT:
        _require(isinstance(role, ParticipantRole), "expected a participant role")
        return _stable_id(
            kind, environment_id, start_id, role, object_path, occurrence_index
        )
    _require(role is None, "role is only valid for HAS_PARTICIPANT")
    return _stable_id(
        kind, environment_id, start_id, end_id, object_path, occurrence_index
    )


type FieldChecks = Mapping[str, Callable[[object], object]]


def _fields(
    props: Mapping[str, object], required: FieldChecks, optional: FieldChecks
) -> None:
    for field, check in {**required, **optional}.items():
        if field not in props:
            _require(field not in required, f"missing required property {field}")
            continue
        try:
            check(props[field])
        except GraphSchemaError as exc:
            raise GraphSchemaError(f"{field}: {exc}") from None
    _require(
        not props.keys() - (required.keys() | optional.keys()), "unsupported property"
    )


_RECORD_FIELDS = {
    "record_id": _record_uuid,
    "environment_id": _scope,
    "source_id": _scope,
    "record_kind": _text,
    "time_kind": _text,
    "class_uid": _integer,
    "activity_id": _integer,
    "type_uid": _integer,
    "payload_sha256": _digest,
    "mapping_id": _text,
    "mapping_version": _text,
    "mapping_sha256": _digest,
    "ocsf_schema_version": _text,
    "ocsf_schema_sha256": _digest,
    "ocsf_schema_compile_version": _integer,
    "graph_schema_version": _text,
    "projection_version": _text,
}
_RECORD_OPTIONAL = {
    "record_time": _instant,
    "start_time": _instant,
    "end_time": _instant,
    "ingested_at": _instant,
    "status_id": _integer,
    "protocol_num": _protocol,
    "cumulative_bytes": _integer,
    "cumulative_packets": _integer,
    "extraction_status": _text,
    "extraction_profile_id": _component,
    "extraction_profile_version": _component,
    "extraction_diagnostics": _strings,
    "resolver_version": _component,
    "policy_snapshot_sha256": _digest,
    "policy_snapshot_as_of": _instant,
    "projection_fingerprint": _digest,
    "normalized_lineage_sha256": _digest,
    "raw_reference_pins": _evidence_refs,
}
_GRAIN = {
    4001: (RecordKind.NETWORK_ACTIVITY, TimeKind.ACTIVITY_REPORTED, True),
    3002: (RecordKind.AUTHENTICATION_ACTIVITY, TimeKind.ACTIVITY_REPORTED, True),
    5001: (RecordKind.DEVICE_INVENTORY, TimeKind.SNAPSHOT_OBSERVED, False),
}
_ACTIVITIES = {
    4001: frozenset({*range(8), 99}),
    3002: frozenset({*range(8), 99}),
    5001: frozenset({0, 1, 2, 99}),
}
_LOCATOR = {
    "record_id": _record_uuid,
    "object_path": _pointer,
    "occurrence_index": _integer,
}
_RECORD_SCOPE = {"environment_id": _scope, "source_id": _scope}
_REFERENCE_FIELDS = (
    _LOCATOR
    | _RECORD_SCOPE
    | {
        "ref_id": _digest,
        "candidate_kind": _text,
        "resolution_status": _text,
    }
)
_REFERENCE_OPTIONAL = {
    "ip_value": _ip_version,
    "observed_name": _text,
    "network_scope_id": _component,
    "port": _port,
    "protocol_num": _protocol,
    "resolution_reasons": _strings,
    "resolution_evidence": _strings,
}
_OBSERVATION_FIELDS = (
    _LOCATOR
    | _RECORD_SCOPE
    | {
        "observation_id": _digest,
        "observation_kind": _text,
        "origin_kind": _text,
        "observed_at": _instant,
    }
)
_OBSERVATION_OPTIONAL = {
    "observed_hostname": _text,
    "observed_ip": _ip_version,
    "observed_mac": _text,
    "os_name": _text,
    "os_version": _text,
    "os_type_id": _integer,
    "valid_from": _instant,
    "valid_to": _instant,
}
_ENTITY_FIELDS = {
    "entity_id": _digest,
    "environment_id": _scope,
    "entity_kind": _text,
    "identity_namespace": _component,
    "identity_type": _component,
    "identity_value": _text,
    "identity_version": _integer,
}
_ENTITY_SUBTYPES = {
    NodeLabel.IP_ADDRESS: (
        EntityKind.IP_ADDRESS,
        "ip_address",
        {
            "network_scope_id": _component,
            "ip_value": _ip_version,
            "ip_version": _integer,
        },
    ),
    NodeLabel.ENDPOINT: (
        EntityKind.ENDPOINT,
        "transport_tuple",
        {
            "network_scope_id": _component,
            "ip_value": _ip_version,
            "port": _port,
            "protocol_num": _transport,
        },
    ),
    NodeLabel.DEVICE: (EntityKind.DEVICE, "device_uid", {"device_uid": _component}),
}
_ENTITY_LABELS = {
    frozenset((NodeLabel.ENTITY, subtype)): subtype for subtype in _ENTITY_SUBTYPES
}


def _validate_record(labels: frozenset[str], props: Mapping[str, object]) -> str:
    _fields(props, _RECORD_FIELDS, _RECORD_OPTIONAL)
    # Only the reviewed authentication grain may omit an unresolvable time.
    unknown_time = "record_time" not in props
    if unknown_time:
        _require(
            props["class_uid"] == 3002 and props["activity_id"] == 1
            and props["time_kind"] == TimeKind.UNKNOWN,
            "missing record time is supported only for authentication logon",
        )
    _require(
        (props["record_kind"],
         TimeKind.ACTIVITY_REPORTED if unknown_time else props["time_kind"],
         NodeLabel.EVENT in labels)
        == _GRAIN.get(props["class_uid"]),
        "class, record kind, time kind and Event label disagree",
    )
    _require(
        props["activity_id"] in _ACTIVITIES[props["class_uid"]],
        "unsupported OCSF activity ID for the class",
    )
    _require(
        props["type_uid"] == props["class_uid"] * 100 + props["activity_id"],
        "OCSF type UID must match class and activity",
    )
    _require(
        (
            props["ocsf_schema_version"],
            props["ocsf_schema_compile_version"],
            props["ocsf_schema_sha256"],
        )
        == (SCHEMA_VERSION, SCHEMA_COMPILE_VERSION, SCHEMA_SHA256),
        "OCSF schema reference differs from the pinned snapshot",
    )
    _require(
        (props["graph_schema_version"], props["projection_version"])
        == (GRAPH_SCHEMA_VERSION, PROJECTION_VERSION),
        "graph schema or projection version differs",
    )
    if "start_time" in props and "end_time" in props:
        _require(
            props["start_time"] <= props["end_time"], "start_time follows end_time"
        )
    return props["record_id"]


def _validate_ref(props: Mapping[str, object]) -> str:
    _fields(props, _REFERENCE_FIELDS, _REFERENCE_OPTIONAL)
    kind = props["candidate_kind"]
    _require(kind in tuple(EntityKind), "unsupported EntityRef candidate kind")
    _require(
        props["resolution_status"] in tuple(ResolutionStatus),
        "unsupported resolution status",
    )
    if kind in (EntityKind.IP_ADDRESS, EntityKind.ENDPOINT):
        _require("ip_value" in props, "network reference requires an IP")
    if kind == EntityKind.ENDPOINT:
        _require(
            "port" in props and "protocol_num" in props,
            "endpoint reference requires port and protocol",
        )
        _transport(props["protocol_num"])
    else:
        _require("port" not in props, "port requires an endpoint candidate")
    ref = entity_ref_id(
        props["environment_id"],
        props["record_id"],
        props["object_path"],
        props["occurrence_index"],
    )
    _require(props["ref_id"] == ref, "EntityRef ID differs from its occurrence")
    return ref


def _validate_observation(props: Mapping[str, object]) -> str:
    _fields(props, _OBSERVATION_FIELDS, _OBSERVATION_OPTIONAL)
    _require(
        props["origin_kind"] == OriginKind.SOURCE_REPORTED,
        "inventory observation requires source-reported origin",
    )
    _require(
        (props["object_path"], props["occurrence_index"]) == ("/device", 0),
        "expected one inventory device object",
    )
    if "valid_from" in props and "valid_to" in props:
        _require(
            props["valid_from"] < props["valid_to"],
            "valid time interval must be nonempty",
        )
    obs = observation_id(
        props["environment_id"],
        props["record_id"],
        props["observation_kind"],
        props["object_path"],
        props["occurrence_index"],
    )
    _require(props["observation_id"] == obs, "observation ID differs from its locator")
    return obs


def _validate_entity(label: str, props: Mapping[str, object]) -> str:
    kind, identity_type, subtype_fields = _ENTITY_SUBTYPES[label]
    _fields(props, _ENTITY_FIELDS | subtype_fields, {"display_name": _text})
    _require(
        (props["entity_kind"], props["identity_type"], props["identity_version"])
        == (kind, identity_type, IDENTITY_VERSION),
        "entity subtype, kind and identity vocabulary disagree",
    )
    scope = (props["environment_id"], props["identity_namespace"])
    if label == NodeLabel.IP_ADDRESS:
        _require(
            props["ip_version"] == _ip_version(props["ip_value"]),
            "IP family differs from literal address",
        )
        key = (props["network_scope_id"], props["ip_version"], props["ip_value"])
        identity = ip_address_id(*scope, props["network_scope_id"], props["ip_value"])
    elif label == NodeLabel.ENDPOINT:
        key = tuple(
            props[field]
            for field in ("network_scope_id", "ip_value", "port", "protocol_num")
        )
        identity = endpoint_id(*scope, *key)
    else:
        key = props["device_uid"]
        identity = device_id(*scope, key)
    value = _canonical(key) if isinstance(key, tuple) else key
    _require(
        (props["identity_value"], props["entity_id"]) == (value, identity),
        "canonical entity key or ID differs",
    )
    return identity


def validate_node(node: GraphNode) -> str:
    """Check a node and return its stable graph ID."""
    labels, props = node.labels, node.properties
    _require(
        isinstance(labels, frozenset) and isinstance(props, Mapping),
        "expected frozen labels and a property map",
    )
    if labels in (
        frozenset((NodeLabel.NORMALIZED_RECORD,)),
        frozenset((NodeLabel.NORMALIZED_RECORD, NodeLabel.EVENT)),
    ):
        return _validate_record(labels, props)
    if labels == {NodeLabel.ENTITY_REF}:
        return _validate_ref(props)
    if labels == {NodeLabel.OBSERVATION}:
        return _validate_observation(props)
    if labels in _ENTITY_LABELS:
        return _validate_entity(_ENTITY_LABELS[labels], props)
    raise GraphSchemaError("unsupported labels or label inheritance")


_REL_FIELDS = {"rel_id": _digest, "environment_id": _scope, "origin_kind": _text}
_ROLE_RECORDS = {
    ParticipantRole.SOURCE_ENDPOINT: (
        {RecordKind.NETWORK_ACTIVITY, RecordKind.AUTHENTICATION_ACTIVITY},
        "/src_endpoint",
        {EntityKind.ENDPOINT, EntityKind.IP_ADDRESS},
    ),
    ParticipantRole.DESTINATION_ENDPOINT: (
        {RecordKind.NETWORK_ACTIVITY},
        "/dst_endpoint",
        {EntityKind.ENDPOINT, EntityKind.IP_ADDRESS},
    ),
    ParticipantRole.INVENTORY_SUBJECT: (
        {RecordKind.DEVICE_INVENTORY},
        "/device",
        {EntityKind.DEVICE},
    ),
    ParticipantRole.INVENTORY_ADDRESS: (
        {RecordKind.DEVICE_INVENTORY},
        "/device/ip",
        {EntityKind.IP_ADDRESS},
    ),
    ParticipantRole.AUTHENTICATED_USER: (
        {RecordKind.AUTHENTICATION_ACTIVITY},
        "/user",
        {EntityKind.ACCOUNT},
    ),
}


def _same_fields(first: Mapping, second: Mapping, *keys: str) -> None:
    _require(
        all(first[key] == second[key] for key in keys),
        "relationship scope or occurrence provenance differs",
    )


def _validate_record_edge(
    edge: GraphRelationship, start: GraphNode, end: GraphNode
) -> ParticipantRole | None:
    props = edge.properties
    kind = edge.kind
    start_props, end_props = start.properties, end.properties
    role = None
    if kind is RelationshipType.HAS_PARTICIPANT:
        _require(
            NodeLabel.NORMALIZED_RECORD in start.labels
            and end.labels == {NodeLabel.ENTITY_REF},
            "invalid HAS_PARTICIPANT endpoints",
        )
        _fields(props, _REL_FIELDS | _LOCATOR | {"role": _text}, {})
        try:
            role = ParticipantRole(props["role"])
        except ValueError:
            raise GraphSchemaError("unsupported participant role") from None
        grains, path, candidates = _ROLE_RECORDS[role]
        _require(
            start_props["record_kind"] in grains
            and (props["object_path"], props["occurrence_index"]) == (path, 0)
            and end_props["candidate_kind"] in candidates,
            "participant role, record grain, or occurrence differs",
        )
    elif kind is RelationshipType.HAS_OBSERVATION:
        _require(
            NodeLabel.NORMALIZED_RECORD in start.labels
            and end.labels == {NodeLabel.OBSERVATION},
            "invalid HAS_OBSERVATION endpoints",
        )
        _fields(props, _REL_FIELDS | _LOCATOR, {})
        _require(
            start_props["record_kind"] == RecordKind.DEVICE_INVENTORY
            and start_props["record_time"] == end_props["observed_at"],
            "inventory observation time or record grain differs",
        )
    else:
        _require(
            start.labels == {NodeLabel.OBSERVATION}
            and end.labels == {NodeLabel.ENTITY_REF},
            "invalid REFERS_TO endpoints",
        )
        _fields(props, _REL_FIELDS | _LOCATOR, {})
        _same_fields(props, start_props, *_LOCATOR)
        _require(
            end_props["candidate_kind"] == EntityKind.DEVICE,
            "inventory observation must refer to a device candidate",
        )
    _same_fields(props, end_props, *_LOCATOR)
    _same_fields(start_props, end_props, "record_id", "source_id")
    _require(
        props["origin_kind"] in (OriginKind.SOURCE_REPORTED, OriginKind.NORMALIZED),
        "record edge requires reported or normalized origin",
    )
    return role


def _validate_entity_edge(
    edge: GraphRelationship, start: GraphNode, end: GraphNode
) -> None:
    props = edge.properties
    start_props, end_props = start.properties, end.properties
    if edge.kind is RelationshipType.HAS_ADDRESS:
        _require(
            NodeLabel.ENDPOINT in start.labels and NodeLabel.IP_ADDRESS in end.labels,
            "invalid HAS_ADDRESS endpoints",
        )
        _fields(props, _REL_FIELDS | {"network_scope_id": _component}, {})
        _same_fields(
            start_props, end_props, "ip_value", "network_scope_id", "identity_namespace"
        )
        _same_fields(props, start_props, "network_scope_id")
    else:
        _require(
            start.labels == {NodeLabel.ENTITY_REF} and NodeLabel.ENTITY in end.labels,
            "invalid RESOLVED_TO endpoints",
        )
        _fields(
            props,
            _REL_FIELDS
            | {
                "resolver_version": _component,
                "resolution_basis": _component,
                "evidence_refs": _evidence_refs,
            },
            {"resolved_at": _instant},
        )
        _require(
            start_props["resolution_status"] == ResolutionStatus.RESOLVED
            and start_props["candidate_kind"] == end_props["entity_kind"],
            "resolution status or canonical target kind differs",
        )
        if end_props["entity_kind"] == EntityKind.IP_ADDRESS:
            _same_fields(start_props, end_props, "ip_value")
        elif end_props["entity_kind"] == EntityKind.ENDPOINT:
            _same_fields(start_props, end_props, "ip_value", "port", "protocol_num")
        if "network_scope_id" in start_props and "network_scope_id" in end_props:
            _require(
                start_props["network_scope_id"] == end_props.get("network_scope_id"),
                "resolution network scope differs",
            )
    _require(
        props["origin_kind"] == OriginKind.DERIVED,
        "entity edge requires derived origin",
    )


def _validate_edge(edge: GraphRelationship, start: GraphNode, end: GraphNode) -> None:
    props = edge.properties
    _require(isinstance(edge.kind, RelationshipType), "unsupported relationship type")
    _require(
        props.get("environment_id")
        == start.properties["environment_id"]
        == end.properties["environment_id"],
        "relationship environment differs from its endpoints",
    )
    if edge.kind in (RelationshipType.HAS_ADDRESS, RelationshipType.RESOLVED_TO):
        _validate_entity_edge(edge, start, end)
        expected = relationship_id(
            edge.kind, props["environment_id"], edge.start_id, edge.end_id
        )
    else:
        role = _validate_record_edge(edge, start, end)
        expected = relationship_id(
            edge.kind,
            props["environment_id"],
            edge.start_id,
            edge.end_id,
            role=role,
            object_path=props["object_path"],
            occurrence_index=props["occurrence_index"],
        )
    _require(
        props["rel_id"] == expected, "relationship ID differs from its canonical key"
    )


def validate_relationship(
    edge: GraphRelationship, start: GraphNode, end: GraphNode
) -> None:
    """Validate a relationship and its two supplied endpoints."""
    _require(
        (edge.start_id, edge.end_id) == (validate_node(start), validate_node(end)),
        "relationship endpoints differ from supplied nodes",
    )
    _validate_edge(edge, start, end)


def validate_projection_unit(
    nodes: Iterable[GraphNode], relationships: Iterable[GraphRelationship]
) -> None:
    """Check invariants within a closed set of supplied nodes and edges only."""
    index = {}
    for node in nodes:
        identity = validate_node(node)
        _require(identity not in index, "duplicate node ID in projection unit")
        index[identity] = node

    edge_ids = set()
    outgoing = Counter()
    for edge in relationships:
        start, end = index.get(edge.start_id), index.get(edge.end_id)
        _require(
            start is not None and end is not None,
            "projection unit is missing a relationship endpoint",
        )
        _validate_edge(edge, start, end)
        identity = edge.properties["rel_id"]
        _require(
            identity not in edge_ids,
            "duplicate relationship ID or occurrence in projection unit",
        )
        edge_ids.add(identity)
        outgoing[edge.kind, edge.start_id] += 1

    for identity, node in index.items():
        if NodeLabel.ENDPOINT in node.labels:
            _require(
                outgoing[RelationshipType.HAS_ADDRESS, identity] == 1,
                "endpoint requires one HAS_ADDRESS in a closed unit",
            )
        if NodeLabel.ENTITY_REF in node.labels:
            resolved = node.properties["resolution_status"] == ResolutionStatus.RESOLVED
            _require(
                outgoing[RelationshipType.RESOLVED_TO, identity] == int(resolved),
                "EntityRef resolution status and edges disagree",
            )
