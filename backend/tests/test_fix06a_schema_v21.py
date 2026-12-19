"""Schema-only tests: no Neo4j, SQLite, or pipeline fixture required."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from soc_graphrag.modules.knowledge_graph import schema_v21 as s

ENV = "0e94a8d0-f33d-4732-a903-000000000001"
OTHER_ENV = "0e94a8d0-f33d-4732-a903-000000000003"
SOURCE = "5c7834de-2fc7-4955-92f5-b121425ae1f6"
RECORD = "86a11439-1d25-59f2-8b56-c1214b0e7008"
DIGEST = "a" * 64


def scope(kind, host="mail", env=ENV, provenance=DIGEST):
    return f"ds02:{env}:{provenance}:{kind}:{host}"


def event():
    return {
        "record_id": RECORD, "environment_id": ENV, "source_id": SOURCE,
        "class_uid": 3002, "activity_id": 1, "type_uid": 300201,
        "time_kind": "activity_reported", "record_time": datetime(1970, 1, 1, tzinfo=UTC),
        "record_time_ms": 0, "source_event_type": "ssh_login_accepted",
        "mapping_id": "linux_auth.ssh_login_accepted", "mapping_version": "0.1.3",
        "mapping_sha256": DIGEST, "payload_sha256": DIGEST, "ocsf_schema_version": "1.7.0",
        "ocsf_schema_sha256": DIGEST, "ocsf_schema_compile_version": 1,
        "graph_schema_version": "2.1", "projection_version": "fixture-only",
        "scope_status": "VERIFIED_REPLAY_SCOPE", "scope_kind": "development_replay",
        "scope_provenance_sha256": DIGEST, "host_scope": scope("host"),
        "account_observation_scope": scope("host-account-label"), "sshd_pid": 42,
        "observed_hostname": "mail",
    }


def account(username="nguyễn", token=None, env=ENV):
    p = {"environment_id": env, "entity_type": "Account", "identity_semantics": "OBSERVED_LABEL",
         "identity_scope": token or scope("host-account-label", env=env),
         "identity_kind": "observed_username", "identity_value": username, "username": username}
    p["entity_id"] = s.entity_id(*(p[k] for k in ("environment_id", "entity_type", "identity_semantics",
                                                  "identity_scope", "identity_kind", "identity_value")))
    return p


def edge(entity):
    return {"rel_id": s.relationship_id(RECORD, "HAS_ACCOUNT", "/user/name", entity["entity_id"]),
            "field_path": "/user/name", "observed_value": entity["username"],
            "identity_semantics": "OBSERVED_LABEL"}


def test_unicode_key_vector():
    assert account()["entity_id"] == "26ffa38e5b9bc40d04a05c2caed1f5eb07f4a9fe3f1a36a17ce2ffd19fb8eb4b"
    assert s.relationship_id(RECORD, "HAS_ACCOUNT", "/user/name", DIGEST) == (
        "ae4e339bb6e7ad7fb10c01ff338590f10978c29dfbff127bc781ab5e32a50bd6"
    )


@pytest.mark.parametrize("other", [account("Nguyễn"), account(token=scope("host-account-label", "other")),
    account(env=OTHER_ENV), account(token=scope("host-account-label", provenance="b" * 64))])
def test_key_separation(other):
    assert account()["entity_id"] != other["entity_id"]


def test_authoritative_namespace_separate():
    p = account()
    assert p["entity_id"] != s.entity_id(ENV, "Account", "SCOPED_IDENTIFIER", "issuer:local", "username", "nguyễn")
    with pytest.raises(s.SchemaV21Error):
        s.entity_id(ENV, "Account", "SCOPED_IDENTIFIER", p["identity_scope"], "username", "nguyễn")


@pytest.mark.parametrize("token", [scope("sensor"), scope("host"), scope("host-account-label", env=OTHER_ENV), "unknown"])
def test_account_invalid_scope(token):
    with pytest.raises(s.SchemaV21Error):
        account(token=token)


def test_ip_scope_and_family_separation():
    def key(token, kind, value):
        return s.entity_id(ENV, "IPAddress", "OBSERVED_LABEL", token, kind, value)
    a = key(scope("sensor"), "observed_ipv4", "192.0.2.1")
    assert a != key(scope("host"), "observed_ipv4", "192.0.2.1")
    assert a != key(scope("sensor", "other"), "observed_ipv4", "192.0.2.1")
    assert a != key(scope("sensor"), "observed_ipv6", "::ffff:c000:201")


@pytest.mark.parametrize("value,kind", [("127.0.0.1", "observed_ipv4"), ("fe80::1", "observed_ipv6"),
    ("224.0.0.1", "observed_ipv4"), ("::", "observed_ipv6"), ("192.0.2.1", "observed_ipv6"),
    ("2001:0db8::1", "observed_ipv6"), ("fe80::1%eth0", "observed_ipv6")])
def test_invalid_observed_ips(value, kind):
    with pytest.raises(s.SchemaV21Error):
        s.entity_id(ENV, "IPAddress", "OBSERVED_LABEL", scope("sensor"), kind, value)


@pytest.mark.parametrize("value", ["0", "9007199254740993", "18446744073709551615"])
def test_flow_id_uint64(value):
    assert s.flow_id(value) == value


@pytest.mark.parametrize("value", [0, True, 2.0, "01", "-1", "18446744073709551616", "1e3", "١"])
def test_invalid_flow_id(value):
    with pytest.raises(s.SchemaV21Error):
        s.flow_id(value)


def test_valid_event_entity_edge():
    e, a = event(), account()
    s.validate_event(s.event_labels(3002), e)
    s.validate_entity({"Entity", "Account"}, a)
    s.validate_relationship("HAS_ACCOUNT", e, a, edge(a))


@pytest.mark.parametrize("mutation", [{"type_uid": 300202}, {"graph_schema_version": "1.0.0"},
    {"source_event_type": "user_auth"}, {"record_time_ms": 1}, {"record_time_ms": True},
    {"scope_status": "MISSING_SCOPE"}, {"scope_provenance_sha256": "b"*64},
    {"host_scope": scope("host", "other")}, {"account_namespace": "fake"},
    {"network_scope": "fake"}, {"sshd_pid": 0}, {"observed_ips": [{"address": "192.0.2.1"}]},
    {"native_flow_id": "1"}, {"payload_sha256": "bad"}, {"attack_label": "ground truth"}])
def test_invalid_events(mutation):
    with pytest.raises(s.SchemaV21Error):
        s.validate_event(s.event_labels(3002), {**event(), **mutation})


def test_missing_scope_and_missing_time_fallback():
    p = event()
    for key in ("record_time", "record_time_ms", "scope_kind", "scope_provenance_sha256", "host_scope",
                "account_observation_scope"):
        del p[key]
    p.update(scope_status="MISSING_SCOPE", time_kind="unknown", observations_json='[]')
    s.validate_event(s.event_labels(3002), p)
    with pytest.raises(s.SchemaV21Error):
        s.validate_relationship("HAS_ACCOUNT", p, account(), edge(account()))


@pytest.mark.parametrize("kind,update", [("SOURCE_IP", {}), ("HAS_ACCOUNT", {"rel_id": DIGEST}),
    ("HAS_ACCOUNT", {"identity_semantics": "SCOPED_IDENTIFIER"}), ("HAS_ACCOUNT", {"port": 65536}),
    ("RESOLVED_TO", {})])
def test_bad_edges(kind, update):
    a = account()
    with pytest.raises(s.SchemaV21Error):
        s.validate_relationship(kind, event(), a, {**edge(a), **update})


def test_distinct_occurrences():
    a = account()
    assert s.relationship_id(RECORD, "HAS_ACCOUNT", "/users/0/name", a["entity_id"]) != (
        s.relationship_id(RECORD, "HAS_ACCOUNT", "/users/1/name", a["entity_id"]))
    assert s.relationship_id(RECORD, "HAS_ACCOUNT", "/user/name", a["entity_id"]) != (
        s.relationship_id(RECORD, "ACTOR_ACCOUNT", "/user/name", a["entity_id"]))


@pytest.mark.parametrize("value", ["", "x", "/bad~3", "/bad~"])
def test_bad_pointers(value):
    with pytest.raises(s.SchemaV21Error):
        s.relationship_id(RECORD, "HAS_ACCOUNT", value, DIGEST)


def test_ddl_contract():
    root = Path(__file__).resolve().parents[2]
    ddl = (root / "resources/graph_schema/v2.1.cypher").read_text()
    assert len([statement for statement in ddl.split(";") if statement.strip()]) == 19
    assert "FOR (n:Event) REQUIRE n.record_id IS UNIQUE" in ddl
    assert "FOR (n:Entity) REQUIRE n.entity_id IS UNIQUE" in ddl
    for kind in s.RELATIONSHIP_TARGETS:
        assert f"FOR ()-[r:{kind}]-() REQUIRE r.rel_id IS UNIQUE" in ddl
    assert ddl.count("CREATE RANGE INDEX") == 4
    for forbidden in ("EntityRef", "Endpoint", "Observation", "NormalizedRecord", "DROP", "DELETE", "GraphSyncTarget"):
        assert forbidden not in ddl


@pytest.mark.parametrize("class_uid,label", list(s.EVENT_LABELS.items()))
def test_class_labels(class_uid, label):
    assert s.event_labels(class_uid) == {"Event", label}


def test_inventory_not_in_v21():
    with pytest.raises(s.SchemaV21Error):
        s.event_labels(5001)


def _catalog_fixture():
    import runpy

    script = Path(__file__).resolve().parents[2] / "scripts/verify-graph-schema-v21.py"
    verifier = runpy.run_path(str(script))
    expected_constraints, expected_indexes = verifier["expected_catalog"]()
    def row(name, signature):
        kind, entity, label, props = signature
        return {"name": name, "type": kind, "entityType": entity,
                "labelsOrTypes": [label], "properties": list(props)}
    constraints = []
    indexes = []
    for name, signature in expected_constraints.items():
        constraints.append({**row(name, signature), "ownedIndex": name})
        indexes.append({**row(name, ("RANGE", *signature[1:])), "state": "ONLINE", "owningConstraint": name})
    for name, signature in expected_indexes.items():
        indexes.append({**row(name, signature), "state": "ONLINE", "owningConstraint": None})
    return verifier["verify_catalog"], constraints, indexes


def test_catalog_contract():
    verify, constraints, indexes = _catalog_fixture()
    assert verify(constraints, indexes) == (15, 4, 19)


@pytest.mark.parametrize("fault", ["missing", "wrong_properties", "wrong_type", "offline", "foreign", "wrong_owner"])
def test_catalog_rejects_faults(fault):
    verify, constraints, indexes = _catalog_fixture()
    if fault == "missing":
        constraints.pop()
    elif fault == "wrong_properties":
        constraints[0]["properties"] = ["event_id"]
    elif fault == "wrong_type":
        constraints[0]["type"] = "NODE_KEY"
    elif fault == "offline":
        indexes[-1]["state"] = "POPULATING"
    elif fault == "foreign":
        indexes.append({**indexes[-1], "name": "kg_record_scope_time"})
    else:
        indexes[0]["owningConstraint"] = None
    with pytest.raises(ValueError):
        verify(constraints, indexes)
