"""FIX.06A: v2.1 schema contracts; not connected to the v1 projection or sync.

Shape validation is not provenance verification or entity resolution. Callers must
establish the scope and input evidence independently before building graph records.
"""

import json
import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from ipaddress import ip_address
from uuid import UUID

GRAPH_SCHEMA_VERSION = "2.1"
IDENTITY_VERSION = "entity-v2.1"
RELATIONSHIP_ID_VERSION = "rel-v2.1"
# Projection version deliberately not assigned until an implementation exists.
EVENT_LABELS = {3002: "Authentication", 4001: "NetworkActivity", 4002: "HTTPActivity",
                4003: "DNSActivity", 2004: "DetectionFinding"}
ENTITY_LABELS = frozenset({"IPAddress", "Account", "Device", "Domain", "URL"})
RELATIONSHIP_TARGETS = {
    "SOURCE_IP": {"IPAddress"}, "DESTINATION_IP": {"IPAddress"},
    "HAS_ACCOUNT": {"Account"}, "ACTOR_ACCOUNT": {"Account"},
    "SOURCE_DEVICE": {"Device"}, "TARGET_DEVICE": {"Device"},
    "OBSERVED_ON": {"Device"}, "QUERIES_DOMAIN": {"Domain"},
    "DNS_ANSWER_IP": {"IPAddress"}, "DNS_ANSWER_DOMAIN": {"Domain"},
    "TARGET_DOMAIN": {"Domain"}, "REQUESTS_URL": {"URL"},
    "REFERENCES": ENTITY_LABELS,
}
SOURCE_TYPES = {
    "linux_auth.ssh_login_accepted": (3002, "ssh_login_accepted"),
    "linux_audit.user_auth": (3002, "user_auth"),
    "linux_audit.user_acct": (3002, "user_acct"),
    "linux_audit.user_start": (3002, "user_start"),
    "suricata.flow": (4001, "flow"), "apache_access.http_request": (4002, "http_request"),
    "suricata.dns": (4003, "dns"), "suricata.alert": (2004, "alert"),
}
SCOPE_STATUSES = frozenset({"VERIFIED_REPLAY_SCOPE", "MISSING_SCOPE", "REJECTED_SCOPE"})
REPLAY_FIELDS = {"sensor_scope": "sensor", "host_scope": "host",
                 "account_observation_scope": "host-account-label"}
RESERVED_SCOPES = frozenset({"network_scope", "account_namespace", "device_namespace",
                             "dns_scope", "resource_scope"})
SCOPED_KINDS = {"IPAddress": {"ipv4", "ipv6"}, "Account": {"uid", "username"},
                "Device": {"uid", "hostname"}, "Domain": {"dns_name"}, "URL": {"url"}}
OBSERVED_KINDS = {"IPAddress": {"observed_ipv4", "observed_ipv6"},
                  "Account": {"observed_username"}, "Device": {"observed_hostname"},
                  "Domain": {"observed_dns_name"}, "URL": set()}
OBSERVED_SCOPE_KINDS = {"IPAddress": {"sensor", "host"}, "Account": {"host-account-label"},
                        "Device": {"host"}, "Domain": {"sensor"}, "URL": set()}
_PLACEHOLDERS = {"unknown", "unspecified", "n/a", "none", "null", "undefined"}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class SchemaV21Error(ValueError):
    """Invalid v2.1 graph contract."""


def require(condition, message):
    if not condition:
        raise SchemaV21Error(message)


def text(value):
    require(isinstance(value, str) and bool(value) and value == value.strip(), "invalid text")
    return value


def component(value):
    text(value)
    require(value.casefold() not in _PLACEHOLDERS, "placeholder identity")
    return value


def canonical_uuid(value, version):
    text(value)
    try:
        parsed = UUID(value)
    except ValueError as exc:
        raise SchemaV21Error("invalid UUID") from exc
    require(str(parsed) == value and parsed.version == version, f"expected UUIDv{version}")
    return value


def digest(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None,
            "invalid SHA-256")
    return value


def integer(value, lo=0, hi=2**63 - 1):
    require(type(value) is int and lo <= value <= hi, "invalid integer")
    return value


def flow_id(value):
    require(isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]{0,19}", value) is not None,
            "flow ID must be canonical decimal text")
    integer(int(value), hi=2**64 - 1)
    return value


def pointer(value):
    text(value)
    require(value.startswith("/") and re.search(r"~(?![01])", value) is None,
            "expected non-root RFC 6901 JSON Pointer")
    return value


def _stable_id(parts):
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":"),
                             allow_nan=False).encode("utf-8")).hexdigest()


def _replay_token(value, environment_id, provenance_sha256=None):
    """Validate the actual R.2 token format, without asserting its provenance."""
    component(value)
    parts = value.split(":")
    require(len(parts) == 5 and parts[0] == "ds02" and parts[1] == environment_id,
            "invalid replay scope token or environment")
    digest(parts[2])
    if provenance_sha256 is not None:
        require(parts[2] == provenance_sha256, "scope provenance mismatch")
    require(parts[3] in REPLAY_FIELDS.values(), "unsupported replay scope kind")
    component(parts[4])
    return parts[3], parts[4], parts[2]


def entity_id(environment_id, entity_type, identity_semantics, identity_scope,
              identity_kind, identity_value):
    """Serialize already-resolved identity; no inference or scope selection here.

    OBSERVED_LABEL is a schema capability, not authorization to create such nodes.
    The resolver must receive an explicit observation policy decision in FIX.06C.
    """
    canonical_uuid(environment_id, 4)
    require(text(entity_type) in ENTITY_LABELS, "unsupported entity type")
    for part in (identity_scope, identity_kind, identity_value):
        component(part)
    if identity_semantics == "OBSERVED_LABEL":
        kind, _, _ = _replay_token(identity_scope, environment_id)
        require(kind in OBSERVED_SCOPE_KINDS[entity_type], "wrong observation scope kind")
        require(identity_kind in OBSERVED_KINDS[entity_type], "wrong observed identity kind")
    elif identity_semantics == "SCOPED_IDENTIFIER":
        require(not identity_scope.startswith("ds02:"), "replay scope is not authoritative")
        require(identity_kind in SCOPED_KINDS[entity_type], "wrong scoped identity kind")
    else:
        raise SchemaV21Error("unsupported identity semantics")
    if entity_type == "IPAddress":
        try:
            ip = ip_address(identity_value)
        except ValueError as exc:
            raise SchemaV21Error("invalid IP") from exc
        # Python 3.13 changed str(IPv6Address) for IPv4-mapped addresses.
        # Preserve the 3.12 pipeline's hexadecimal IPv6 representation explicitly.
        mapped = getattr(ip, "ipv4_mapped", None)
        canonical = (f"::ffff:{int(mapped) >> 16:x}:{int(mapped) & 65535:x}"
                     if mapped is not None else str(ip))
        require(canonical == identity_value and "%" not in identity_value,
                "expected canonical IP without zone")
        require(identity_kind.endswith(f"ipv{ip.version}"), "IP family mismatch")
        if identity_semantics == "OBSERVED_LABEL":
            special = (ip, mapped) if mapped is not None else (ip,)
            require(not any(a.is_loopback or a.is_link_local or a.is_multicast or a.is_unspecified
                            for a in special), "special IP requires stronger scope")
    # DNS and URL normalization/validity, sentinel policies and actual authority
    # are deliberately handled by FIX.06B/C rather than guessed here.
    return _stable_id([IDENTITY_VERSION, environment_id, entity_type, identity_semantics,
                       identity_scope, identity_kind, identity_value])


def relationship_id(record_id, relationship_type, field_path, target_id):
    canonical_uuid(record_id, 5)
    require(text(relationship_type) in RELATIONSHIP_TARGETS, "unsupported relationship type")
    pointer(field_path)
    digest(target_id)
    return _stable_id([RELATIONSHIP_ID_VERSION, record_id, relationship_type, field_path, target_id])


def event_labels(class_uid):
    require(type(class_uid) is int and class_uid in EVENT_LABELS, "unsupported event class")
    return frozenset({"Event", EVENT_LABELS[class_uid]})


def _property_value(value):
    """P0 permits scalars and homogeneous string arrays; no nested maps/nulls."""
    if isinstance(value, str) or type(value) is bool:
        return
    if type(value) is int:
        integer(value, -(2**63))
        return
    if isinstance(value, datetime):
        require(value.utcoffset() == timedelta(0) and value.microsecond % 1000 == 0,
                "expected UTC datetime at millisecond precision")
        return
    require(isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value),
            "unsupported property value; use canonical JSON text for structured observations")


EVENT_REQUIRED = frozenset({"record_id", "environment_id", "source_id", "class_uid", "activity_id",
    "type_uid", "time_kind", "source_event_type", "mapping_id", "mapping_version", "mapping_sha256",
    "payload_sha256", "ocsf_schema_version", "ocsf_schema_sha256", "ocsf_schema_compile_version",
    "graph_schema_version", "projection_version", "scope_status"})
_EVENT_INTEGER = frozenset({"category_uid", "severity_id", "status_id", "protocol_num", "direction_id",
    "start_time_ms", "end_time_ms", "src_port", "dst_port", "sshd_pid", "audit_pid",
    "session_created_time", "total_bytes", "total_packets", "response_code", "response_bytes",
    "rcode_id", "analytic_type_id", "packet_uid"})
_EVENT_STRING = frozenset({"scope_kind", "scope_reason", "scope_provenance_sha256", "sensor_scope",
    "host_scope", "account_observation_scope", "activity_name", "native_flow_id", "src_ip", "dst_ip",
    "account_label", "observed_hostname", "audit_observed_hostname", "audit_type", "audit_operation",
    "audit_serial", "session_uid", "request_target", "request_path", "query_string", "dns_query_name",
    "dns_query_type", "finding_uid", "service_name", "terminal", "process_path", "auth_method",
    "http_method", "http_version", "user_agent", "referrer", "rcode", "native_protocol",
    "finding_title", "analytic_uid", "analytic_name", "analytic_category", "observations_json",
    "normalized_lineage_sha256", "projection_fingerprint"})
_EVENT_ARRAY = frozenset({"observed_ips", "observed_account_labels", "observed_domains", "observed_urls",
    "observed_device_labels", "raw_reference_pins"})
EVENT_OPTIONAL = (_EVENT_INTEGER | _EVENT_STRING | _EVENT_ARRAY | RESERVED_SCOPES
                  | {"record_time", "record_time_ms"})


def _fields(properties, required, optional):
    require(required <= properties.keys(), "missing required property")
    require(properties.keys() <= required | optional, "unsupported property")
    for value in properties.values():
        _property_value(value)


def validate_event(labels, p):
    """Structural checks only; mapping pins and evidence checked by future builder."""
    _fields(p, EVENT_REQUIRED, EVENT_OPTIONAL)
    require(frozenset(labels) == event_labels(p["class_uid"]), "event labels/class mismatch")
    canonical_uuid(p["record_id"], 5)
    for key in ("environment_id", "source_id"):
        canonical_uuid(p[key], 4)
    integer(p["activity_id"], hi=99)
    integer(p["type_uid"])
    require(p["type_uid"] == p["class_uid"] * 100 + p["activity_id"], "type UID mismatch")
    text(p["mapping_id"])
    require(SOURCE_TYPES.get(p["mapping_id"]) == (p["class_uid"], p["source_event_type"]),
            "mapping ID/class/subtype mismatch")
    require(p["graph_schema_version"] == GRAPH_SCHEMA_VERSION, "schema version mismatch")
    require(p["ocsf_schema_version"] == "1.7.0", "OCSF schema version mismatch")
    integer(p["ocsf_schema_compile_version"], lo=1)
    for key in ("mapping_sha256", "payload_sha256", "ocsf_schema_sha256"):
        digest(p[key])
    for key in ("mapping_version", "projection_version"):
        component(p[key])
    status = text(p["scope_status"])
    require(status in SCOPE_STATUSES, "unknown scope status")
    require(not (p.keys() & RESERVED_SCOPES), "authoritative scope not supported by replay P0")
    if status == "VERIFIED_REPLAY_SCOPE":
        require(p.get("scope_kind") == "development_replay", "invalid scope kind")
        provenance = digest(p.get("scope_provenance_sha256"))
        require(bool(p.keys() & REPLAY_FIELDS.keys()), "verified scope has no token")
        expected = ({"sensor_scope"} if p["class_uid"] in {4001, 4003, 2004} else
                    {"host_scope", "account_observation_scope"} if p["class_uid"] == 3002
                    else {"host_scope"})
        require(p.keys() & REPLAY_FIELDS.keys() == expected, "wrong replay fields for class")
        partitions = set()
        for key in expected:
            kind, partition, _ = _replay_token(p[key], p["environment_id"], provenance)
            require(kind == REPLAY_FIELDS[key], "scope token kind mismatch")
            partitions.add(partition)
        require(len(partitions) == 1, "inconsistent host partition")
    else:
        require(not (p.keys() & (REPLAY_FIELDS.keys() | {"scope_kind", "scope_provenance_sha256"})),
                "unverified scope cannot carry shared scope")
    has_time = "record_time" in p
    require(has_time == ("record_time_ms" in p), "record time pair required")
    require(p["time_kind"] in {"activity_reported", "unknown"}, "invalid time kind")
    require(has_time == (p["time_kind"] == "activity_reported"), "time kind mismatch")
    if has_time:
        integer(p["record_time_ms"], -(2**63))
        require(isinstance(p["record_time"], datetime), "record_time must be datetime")
        try:
            expected_time = _EPOCH + timedelta(milliseconds=p["record_time_ms"])
        except OverflowError as exc:
            raise SchemaV21Error("time outside supported datetime range") from exc
        require(p["record_time"] == expected_time, "time pair mismatch")
    for key in p.keys() & _EVENT_INTEGER:
        integer(p[key], lo=1 if key in {"sshd_pid", "audit_pid"} else 0,
                hi=65535 if key in {"src_port", "dst_port"} else 255 if key == "protocol_num" else 2**63-1)
    for key in p.keys() & _EVENT_STRING:
        require(isinstance(p[key], str), f"{key} must be text")
    for key in p.keys() & _EVENT_ARRAY:
        require(isinstance(p[key], (list, tuple)), f"{key} must be string array")
    for key in ("normalized_lineage_sha256", "projection_fingerprint"):
        if key in p:
            digest(p[key])
    if "native_flow_id" in p:
        flow_id(p["native_flow_id"])
        require(p["class_uid"] in {4001, 4003, 2004}, "flow ID outside Suricata class")
    if "start_time_ms" in p and "end_time_ms" in p:
        require(p["start_time_ms"] <= p["end_time_ms"], "invalid interval")


ENTITY_REQUIRED = frozenset({"entity_id", "entity_type", "environment_id", "identity_scope",
                             "identity_kind", "identity_value", "identity_semantics"})
ENTITY_OPTIONAL = {"IPAddress": {"address", "ip_version"}, "Account": {"username", "account_uid", "issuer"},
                   "Device": {"device_uid", "hostname"}, "Domain": {"name"}, "URL": {"url"}}


def validate_entity(labels, p):
    kind = text(p.get("entity_type"))
    require(kind in ENTITY_LABELS and frozenset(labels) == {"Entity", kind}, "entity label mismatch")
    _fields(p, ENTITY_REQUIRED, ENTITY_OPTIONAL[kind])
    expected = entity_id(*(p[k] for k in ("environment_id", "entity_type", "identity_semantics",
                                          "identity_scope", "identity_kind", "identity_value")))
    require(p["entity_id"] == expected, "entity ID mismatch")
    for key in p.keys() & ENTITY_OPTIONAL[kind]:
        if key != "ip_version":
            text(p[key])
    if kind == "IPAddress":
        require(p.get("address") == p["identity_value"] and type(p.get("ip_version")) is int
                and p["ip_version"] == ip_address(p["identity_value"]).version, "IP properties mismatch")


def validate_relationship(kind, event, entity, p):
    """Validate direction, target type, scope semantics and occurrence ID."""
    require(kind in RELATIONSHIP_TARGETS and entity.get("entity_type") in RELATIONSHIP_TARGETS[kind],
            "relationship target mismatch")
    require(event["environment_id"] == entity["environment_id"], "cross-environment edge")
    _fields(p, {"rel_id", "field_path", "observed_value", "identity_semantics"},
            {"port", "protocol_num", "ttl", "record_type", "occurrence_index"})
    require(p["identity_semantics"] == entity["identity_semantics"], "relationship semantics mismatch")
    text(p["observed_value"])
    if entity["identity_semantics"] == "OBSERVED_LABEL":
        require(event["scope_status"] == "VERIFIED_REPLAY_SCOPE" and
                entity["identity_scope"] in [event.get(k) for k in REPLAY_FIELDS], "scope mismatch")
    else:
        # No authoritative scope is provided by the current replay contract.
        raise SchemaV21Error("authoritative edge requires future verified scope policy")
    require(p["rel_id"] == relationship_id(event["record_id"], kind, p["field_path"], entity["entity_id"]),
            "relationship ID mismatch")
    for key in {"port", "protocol_num", "ttl", "occurrence_index"} & p.keys():
        integer(p[key], hi=65535 if key == "port" else 255 if key == "protocol_num" else 2**63-1)
    if "record_type" in p:
        text(p["record_type"])
