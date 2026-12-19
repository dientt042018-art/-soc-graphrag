"""Resolution tests with actual FIX.06B engine and synthetic checked-handoff fixtures."""

import json
from copy import deepcopy
from pathlib import Path
from uuid import UUID, uuid5

import pytest
from test_fix06b_mapping_v21 import ALERT, AUDIT, DNS, FLOW, HTTP, item

from soc_graphrag.modules.knowledge_graph import mapping_v21 as m
from soc_graphrag.modules.knowledge_graph import resolution_v21 as r
from soc_graphrag.modules.knowledge_graph import schema_v21 as s

ROOT = Path(__file__).resolve().parents[2]
POLICY = r.ObservationPolicy.DS02_OBSERVED_LABEL
DATA = {"user": {"name": "jhall"}, "src_endpoint": {"ip": "192.0.2.1", "port": 42},
        "unmapped": {"openssh_observed_hostname": "mail"}}


@pytest.fixture(scope="module")
def engine():
    return m.GraphMappingEngine(ROOT / "resources/graph_mappings", ROOT / "resources/ocsf/ocsf-1.7.0.compiled.json")


def resolve(engine, i, policy=POLICY):
    return r.ScopedIdentityResolver(engine, policy=policy).resolve(i)


def modify_identity(i, *, partition=None, provenance=None, environment=None, event_suffix=None, source=None):
    e, sc = i.handoff.event, i.scope
    if environment:
        e.environment_id = sc.environment_id = UUID(environment)
    if source:
        e.source_id = sc.source_id = UUID(source)
    if event_suffix:
        e.event_id = sc.event_id = uuid5(e.event_id, event_suffix)
    if provenance:
        sc.provenance_sha256 = provenance
    for k in s.REPLAY_FIELDS:
        token = getattr(sc, k)
        if token:
            parts = token.split(":")
            parts[1] = str(e.environment_id)
            parts[2] = sc.provenance_sha256
            parts[4] = partition or parts[4]
            setattr(sc, k, ":".join(parts))
    for raw in i.handoff.raw_references:
        ref = json.loads(raw.reference_json)
        ref.update(environment_id=str(e.environment_id), source_id=str(e.source_id))
        raw.reference_json = json.dumps(ref)
    return i


def by_type(result, kind):
    return [x.properties for x in result.entities if x.properties["entity_type"] == kind]


def ids(result, kind):
    return {x["entity_id"] for x in by_type(result, kind)}


def test_default_disabled(engine):
    result = r.ScopedIdentityResolver(engine).resolve(item(engine, payload=DATA))
    assert not result.entities and not result.relationships and not result.writable
    assert len(result.decisions) == 3
    assert {x.reason for x in result.decisions} == {"OBSERVATION_POLICY_DISABLED"}


def test_explicit_policy_type(engine):
    with pytest.raises(s.SchemaV21Error):
        r.ScopedIdentityResolver(engine, policy="ds02-observed-label")


def test_authentication_three_roles_and_exact_qualifiers(engine):
    i = item(engine, payload=DATA)
    before = deepcopy(i)
    result = resolve(engine, i)
    assert i == before and not result.writable and not result.mapping.writable
    assert result.mapping == engine.map(i)
    assert len(result.entities) == len(result.relationships) == len(result.decisions) == 3
    assert {x.status for x in result.decisions} == {"RESOLVED_OBSERVED_LABEL"}
    assert by_type(result, "Account")[0]["identity_kind"] == "observed_username"
    assert by_type(result, "IPAddress")[0]["identity_scope"] == i.scope.host_scope
    assert by_type(result, "Device")[0]["identity_scope"] == i.scope.host_scope
    edge = next(x for x in result.relationships if x.relationship_type == "SOURCE_IP")
    assert edge.properties["port"] == 42 and edge.properties["field_path"] == "/src_endpoint/ip"
    assert all(x.properties["identity_semantics"] == "OBSERVED_LABEL" for x in result.entities)


def test_repeat_deterministic(engine):
    i = item(engine, payload=DATA)
    assert resolve(engine, i) == resolve(engine, i)


def test_cross_source_same_host_labels(engine):
    a = resolve(engine, item(engine, payload=DATA))
    b = resolve(engine, modify_identity(item(engine, AUDIT, payload=DATA), event_suffix="audit",
        source="0e94a8d0-f33d-4732-a903-000000000004"))
    assert ids(a, "Account") == ids(b, "Account") and ids(a, "IPAddress") == ids(b, "IPAddress")
    assert not ids(b, "Device")
    assert not {x.properties["rel_id"] for x in a.relationships} & {x.properties["rel_id"] for x in b.relationships}


@pytest.mark.parametrize("change", [{"partition": "other"}, {"provenance": "b" * 64},
    {"environment": "0e94a8d0-f33d-4732-a903-000000000009"}])
def test_scope_separation(engine, change):
    a = resolve(engine, item(engine, payload=DATA))
    b = resolve(engine, modify_identity(item(engine, payload=DATA), **change))
    for kind in ("Account", "IPAddress", "Device"):
        assert not ids(a, kind) & ids(b, kind)


def test_account_case_and_authoritative_separation(engine):
    a = resolve(engine, item(engine, payload=DATA))
    b = resolve(engine, item(engine, payload={"user": {"name": "Jhall"}}))
    p = by_type(a, "Account")[0]
    assert not ids(a, "Account") & ids(b, "Account")
    assert p["entity_id"] != s.entity_id(p["environment_id"], "Account", "SCOPED_IDENTIFIER", "issuer:local", "username", "jhall")


def test_same_partition_sensor_host_not_joined(engine):
    a = resolve(engine, item(engine, payload=DATA))
    b = resolve(engine, item(engine, FLOW, payload=DATA))
    assert not ids(a, "IPAddress") & ids(b, "IPAddress")


def test_same_sensor_flow_and_alert(engine):
    a = resolve(engine, item(engine, FLOW, payload={"src_endpoint": {"ip": "192.0.2.1"}}))
    b = resolve(engine, item(engine, ALERT, payload={"evidences": [{"dst_endpoint": {"ip": "192.0.2.1"}}]}))
    assert ids(a, "IPAddress") == ids(b, "IPAddress")


@pytest.mark.parametrize("status", ["MISSING_SCOPE", "REJECTED_SCOPE"])
def test_missing_or_rejected_scope(engine, status):
    result = resolve(engine, item(engine, payload=DATA, status=status))
    assert not result.entities and not result.relationships
    assert len(result.decisions) == 3 and all(x.status == "FALLBACK_ONLY" for x in result.decisions)
    assert result.mapping.event_properties["account_label"] == "jhall"


@pytest.mark.parametrize("ip", ["127.0.0.1", "fe80::1", "224.0.0.1", "::", "::ffff:127.0.0.1", "fe80::1%eth0"])
def test_special_ip_fallback(engine, ip):
    result = resolve(engine, item(engine, payload={"src_endpoint": {"ip": ip}}))
    assert not result.entities and not result.relationships
    assert result.decisions[0].status == "FALLBACK_ONLY"
    assert result.decisions[0].candidate.observed_value == ip


def test_mapped_ipv6_not_ipv4(engine):
    a = resolve(engine, item(engine, FLOW, payload={"src_endpoint": {"ip": "::ffff:192.0.2.1"}}))
    b = resolve(engine, item(engine, FLOW, payload={"src_endpoint": {"ip": "192.0.2.1"}}))
    assert by_type(a, "IPAddress")[0]["identity_value"] == "::ffff:c000:201"
    assert not ids(a, "IPAddress") & ids(b, "IPAddress")


def test_dns_name_normalization_and_repeated_occurrences(engine):
    payload = {"query": {"hostname": "EXAMPLE.COM."}, "answers": [
        {"type": "CNAME", "rdata": "example.com", "ttl": 10},
        {"type": "CNAME", "rdata": "EXAMPLE.COM.", "ttl": 20}]}
    result = resolve(engine, item(engine, DNS, payload=payload, activity=2))
    assert len(result.entities) == 1 and len(result.relationships) == 3
    assert result.entities[0].properties["name"] == "example.com"
    assert {x.properties["ttl"] for x in result.relationships if "ttl" in x.properties} == {10, 20}
    assert len({x.properties["rel_id"] for x in result.relationships}) == 3
    assert {x.properties["field_path"] for x in result.relationships} == {"/query/hostname", "/answers/0/rdata", "/answers/1/rdata"}


@pytest.mark.parametrize("name", ["_ldap.example.com", "unknown.", "example..com"])
def test_domain_fallback(engine, name):
    result = resolve(engine, item(engine, DNS, payload={"query": {"hostname": name}}))
    assert not result.entities and not result.relationships
    assert result.decisions[0].status == "FALLBACK_ONLY"


def test_alert_same_ip_distinct_roles_and_evidence(engine):
    payload = {"evidences": [{"src_endpoint": {"ip": "192.0.2.1", "port": 1},
                              "dst_endpoint": {"ip": "192.0.2.1", "port": 2}},
                             {"src_endpoint": {"ip": "192.0.2.1", "port": 3}}]}
    result = resolve(engine, item(engine, ALERT, payload=payload))
    assert len(result.entities) == 1 and len(result.relationships) == 3
    assert {x.properties["port"] for x in result.relationships} == {1, 2, 3}
    assert len({x.properties["rel_id"] for x in result.relationships}) == 3


def test_uid_not_merged_and_no_authority(engine):
    result = resolve(engine, item(engine, payload={"user": {"name": "jhall", "uid": "42"}}))
    assert len(result.entities) == 1 and len(result.relationships) == 1
    assert any(x.candidate.field_path == "/user/uid" and x.status == "FALLBACK_ONLY" for x in result.decisions)


def test_no_invented_http_url_or_device(engine):
    result = resolve(engine, item(engine, HTTP, payload={"src_endpoint": {"ip": "192.0.2.1"},
        "unmapped": {"apache_request_target": "/login"}, "http_request": {"url": {"path": "/login"}}}))
    assert len(result.entities) == 1 and result.entities[0].properties["entity_type"] == "IPAddress"
    assert result.mapping.event_properties["request_target"] == "/login"


def test_full_url_fallback_even_with_sensor_scope(engine):
    result = resolve(engine, item(engine, ALERT, payload={"evidences": [
        {"http_request": {"url": {"url_string": "https://example.com/a"}}}]}))
    assert not result.entities and not result.relationships
    assert result.decisions[0].candidate.entity_type == "URL"
    assert result.decisions[0].status == "FALLBACK_ONLY"


def test_audit_hostname_not_device(engine):
    result = resolve(engine, item(engine, AUDIT, payload={"unmapped": {"audit_hostname": "remote"}}))
    assert not result.entities and not result.relationships
    assert result.mapping.event_properties["audit_observed_hostname"] == "remote"


@pytest.mark.parametrize("tamper", ["digest", "binding", "token", "scope_reason"])
def test_integrity_fail_closed(engine, tamper):
    i = item(engine, payload=DATA)
    if tamper == "digest":
        i.handoff.event.payload_sha256 = "0" * 64
    elif tamper == "binding":
        i.scope.source_id = UUID("0e94a8d0-f33d-4732-a903-000000000009")
    elif tamper == "token":
        i.scope.host_scope = i.scope.account_observation_scope
    else:
        i.scope.reason = "RAW_REFERENCE_INTEGRITY_MISMATCH"
    with pytest.raises((m.GraphMappingError, s.SchemaV21Error)):
        resolve(engine, i)
