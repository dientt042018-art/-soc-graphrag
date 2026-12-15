"""Graph Schema fixtures are synthetic and model the INT.08A.1 examples."""

import json
import os
import re
import runpy
import subprocess
import sys
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from neo4j.exceptions import DriverError, Neo4jError

from soc_graphrag.cdm_core.resources import (
    SCHEMA_COMPILE_VERSION,
    SCHEMA_SHA256,
    SCHEMA_VERSION,
)
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.modules.knowledge_graph import schema as graph

ENVIRONMENT = "0e94a8d0-f33d-4732-a903-000000000001"
OTHER_ENVIRONMENT = "0e94a8d0-f33d-4732-a903-000000000099"
SOURCE = "0e94a8d0-f33d-4732-a903-000000000003"
FLOW_ID = "9dadc206-dcca-593a-85c8-beac4bb1f242"
INVENTORY_ID = "3f58c750-fb66-5b46-adc3-dc2c3f590e92"
FLOW_TIME = datetime(2022, 1, 23, 6, 25, 41, tzinfo=UTC)
INVENTORY_TIME = datetime(2022, 1, 25, 6, 55, 24, tzinfo=UTC)
GRAPH_CLI = PROJECT_ROOT / "scripts/init-graph-schema.py"
NODE_LABELS = graph.NodeLabel
EDGE_TYPES = graph.RelationshipType


def node(*labels, **properties):
    return graph.GraphNode(frozenset(labels), properties)


def record(*, inventory=False):
    grain = (
        {
            "record_id": INVENTORY_ID,
            "record_kind": "device_inventory",
            "time_kind": "snapshot_observed",
            "class_uid": 5001,
            "activity_id": 2,
            "type_uid": 500102,
            "record_time": INVENTORY_TIME,
        }
        if inventory
        else {
            "record_id": FLOW_ID,
            "record_kind": "network_activity",
            "time_kind": "activity_reported",
            "class_uid": 4001,
            "activity_id": 6,
            "type_uid": 400106,
            "record_time": FLOW_TIME,
            "start_time": FLOW_TIME - timedelta(seconds=20),
            "end_time": FLOW_TIME - timedelta(seconds=19),
            "protocol_num": 17,
        }
    )
    labels = (
        (NODE_LABELS.NORMALIZED_RECORD,)
        if inventory
        else (NODE_LABELS.NORMALIZED_RECORD, NODE_LABELS.EVENT)
    )
    return node(
        *labels,
        **grain,
        environment_id=ENVIRONMENT,
        source_id=SOURCE,
        payload_sha256="a" * 64,
        mapping_id="ansible.host_facts" if inventory else "suricata.flow",
        mapping_version="0.1.0" if inventory else "0.2.0",
        mapping_sha256="b" * 64,
        ocsf_schema_version=SCHEMA_VERSION,
        ocsf_schema_compile_version=SCHEMA_COMPILE_VERSION,
        ocsf_schema_sha256=SCHEMA_SHA256,
        graph_schema_version=graph.GRAPH_SCHEMA_VERSION,
        projection_version=graph.PROJECTION_VERSION,
    )


def ref(*, inventory=False, environment=ENVIRONMENT, status="UNRESOLVED"):
    record_id, path = (
        (INVENTORY_ID, "/device") if inventory else (FLOW_ID, "/src_endpoint")
    )
    evidence = (
        {"observed_name": "fixture-device"}
        if inventory
        else {
            "ip_value": "192.0.2.14",
            "port": 47193,
            "protocol_num": 17,
        }
    )
    return node(
        NODE_LABELS.ENTITY_REF,
        ref_id=graph.entity_ref_id(environment, record_id, path, 0),
        environment_id=environment,
        source_id=SOURCE,
        record_id=record_id,
        object_path=path,
        occurrence_index=0,
        candidate_kind="device" if inventory else "endpoint",
        resolution_status=status,
        **evidence,
    )


def observation():
    return node(
        NODE_LABELS.OBSERVATION,
        environment_id=ENVIRONMENT,
        source_id=SOURCE,
        record_id=INVENTORY_ID,
        object_path="/device",
        occurrence_index=0,
        observation_kind="device_inventory",
        observation_id=graph.observation_id(
            ENVIRONMENT, INVENTORY_ID, "device_inventory", "/device", 0
        ),
        observed_at=INVENTORY_TIME,
        origin_kind="source_reported",
        observed_ip="192.0.2.8",
        observed_hostname="fixture-device",
        os_name="Debian",
    )


def entity(label, *, scope="lab-a", namespace="network-inventory", uid="host-01"):
    ip, port, protocol = "192.0.2.14", 47193, 17
    if label == NODE_LABELS.DEVICE:
        identity = graph.device_id(ENVIRONMENT, namespace, uid)
        kind, key_type, key = "device", "device_uid", uid
        individual = {"device_uid": uid}
    elif label == NODE_LABELS.IP_ADDRESS:
        identity = graph.ip_address_id(ENVIRONMENT, namespace, scope, ip)
        kind, key_type, key = "ip_address", "ip_address", [scope, 4, ip]
        individual = {"network_scope_id": scope, "ip_value": ip, "ip_version": 4}
    else:
        identity = graph.endpoint_id(ENVIRONMENT, namespace, scope, ip, port, protocol)
        kind, key_type, key = "endpoint", "transport_tuple", [scope, ip, port, protocol]
        individual = {
            "network_scope_id": scope,
            "ip_value": ip,
            "port": port,
            "protocol_num": protocol,
        }
    return node(
        NODE_LABELS.ENTITY,
        label,
        entity_id=identity,
        environment_id=ENVIRONMENT,
        entity_kind=kind,
        identity_namespace=namespace,
        identity_type=key_type,
        identity_value=json.dumps(key, separators=(",", ":"))
        if isinstance(key, list)
        else key,
        identity_version=1,
        **individual,
    )


def edge(kind, start, end, **properties):
    start_id, end_id = graph.validate_node(start), graph.validate_node(end)
    identity = graph.relationship_id(
        kind,
        ENVIRONMENT,
        start_id,
        end_id,
        role=graph.ParticipantRole(properties["role"])
        if "role" in properties
        else None,
        object_path=properties.get("object_path"),
        occurrence_index=properties.get("occurrence_index"),
    )
    return graph.GraphRelationship(
        kind,
        start_id,
        end_id,
        {
            "environment_id": ENVIRONMENT,
            "rel_id": identity,
            **properties,
        },
    )


def participant(start, end, *, inventory=False):
    path, role = (
        ("/device", "inventory_subject")
        if inventory
        else ("/src_endpoint", "source_endpoint")
    )
    return edge(
        EDGE_TYPES.HAS_PARTICIPANT,
        start,
        end,
        record_id=start.properties["record_id"],
        origin_kind="normalized",
        object_path=path,
        occurrence_index=0,
        role=role,
    )


def amend(item, **updates):
    return replace(item, properties={**item.properties, **updates})


def test_stable_keys_match_canonical_json_and_preserve_scope():
    expected = sha256(
        b'[1,"Entity","0e94a8d0-f33d-4732-a903-000000000001","device","issuer","device_uid","u\\u00e9"]'
    ).hexdigest()
    assert graph.device_id(ENVIRONMENT, "issuer", "ué") == expected
    assert graph.device_id(ENVIRONMENT, "issuer", "ué") == expected
    assert graph.device_id(OTHER_ENVIRONMENT, "issuer", "ué") != expected
    assert graph.device_id(ENVIRONMENT, "other", "ué") != expected
    assert graph.device_id(ENVIRONMENT, "ab", "c") != graph.device_id(
        ENVIRONMENT, "a", "bc"
    )
    assert graph.ip_address_id(
        ENVIRONMENT, "resolver", "net-a", "192.0.2.8"
    ) != graph.ip_address_id(ENVIRONMENT, "resolver", "net-b", "192.0.2.8")
    assert graph.endpoint_id(
        ENVIRONMENT, "resolver", "net-a", "192.0.2.8", 53, 6
    ) != graph.endpoint_id(ENVIRONMENT, "resolver", "net-a", "192.0.2.8", 53, 17)


@pytest.mark.parametrize("scope", ["", " ", "unknown", "N/A", None])
def test_identity_requires_known_components(scope):
    with pytest.raises(graph.GraphSchemaError):
        graph.ip_address_id(ENVIRONMENT, "resolver", scope, "192.0.2.8")
    with pytest.raises(graph.GraphSchemaError):
        graph.device_id(ENVIRONMENT, scope, "asset-1")


def test_generic_entity_key_cannot_bypass_p0_namespace_tuple():
    with pytest.raises(graph.GraphSchemaError, match="Device UID"):
        graph.entity_id(
            ENVIRONMENT, graph.EntityKind.DEVICE, "issuer", "hostname", "host-01"
        )
    with pytest.raises(graph.GraphSchemaError, match="Device UID"):
        graph.entity_id(
            ENVIRONMENT,
            graph.EntityKind.IP_ADDRESS,
            "issuer",
            "ip_address",
            "192.0.2.8",
        )


def test_normalized_id_reuses_gate_identity_without_hashing_payload():
    handoff = SimpleNamespace(event_id=UUID(FLOW_ID), graph_eligible=True)
    assert graph.normalized_record_id(handoff) == FLOW_ID
    handoff.graph_eligible = False
    with pytest.raises(graph.GraphSchemaError, match="eligible"):
        graph.normalized_record_id(handoff)


def test_valid_flow_inventory_and_future_auth_grain():
    flow, inventory = record(), record(inventory=True)
    assert graph.validate_node(flow) == FLOW_ID
    assert graph.validate_node(inventory) == INVENTORY_ID
    assert (
        graph.validate_node(
            amend(
                flow,
                class_uid=3002,
                activity_id=1,
                type_uid=300201,
                record_kind="authentication_activity",
                mapping_id="fixture.auth",
            )
        )
        == FLOW_ID
    )
    with pytest.raises(graph.GraphSchemaError, match="grain|label"):
        graph.validate_node(replace(inventory, labels=flow.labels))
    with pytest.raises(graph.GraphSchemaError, match="grain|label"):
        graph.validate_node(replace(flow, labels=inventory.labels))
    with pytest.raises(graph.GraphSchemaError, match="inheritance"):
        graph.validate_node(node(NODE_LABELS.EVENT, **flow.properties))


@pytest.mark.parametrize(
    ("updates", "error"),
    [
        ({"class_uid": True}, "INTEGER"),
        ({"record_id": SOURCE}, "UUIDv5"),
        ({"environment_id": ENVIRONMENT.upper()}, "UUIDv4"),
        ({"payload_sha256": "A" * 64}, "SHA-256"),
        ({"record_time": FLOW_TIME.replace(tzinfo=None)}, "UTC"),
        ({"record_time": FLOW_TIME.astimezone(timezone(timedelta(hours=7)))}, "UTC"),
        (
            {"record_time": FLOW_TIME.replace(microsecond=1)},
            "milliseconds?|millisecond",
        ),
        (
            {"start_time": FLOW_TIME, "end_time": FLOW_TIME - timedelta(seconds=1)},
            "follows",
        ),
        ({"projection_version": SCHEMA_VERSION}, "version"),
        ({"record_kind": "made_up"}, "grain|label"),
        ({"activity_id": 42, "type_uid": 400142}, "activity ID"),
        ({"type_uid": 500102}, "type UID"),
        ({"raw_payload": "fixture"}, "unsupported property"),
    ],
)
def test_record_rejects_invalid_values(updates, error):
    with pytest.raises(graph.GraphSchemaError, match=error):
        graph.validate_node(amend(record(), **updates))


def test_missing_property_and_canonical_identity_mismatch():
    base = record()
    fields = dict(base.properties)
    del fields["mapping_sha256"]
    with pytest.raises(
        graph.GraphSchemaError, match="required property mapping_sha256"
    ):
        graph.validate_node(replace(base, properties=fields))
    with pytest.raises(graph.GraphSchemaError, match="key or ID differs"):
        graph.validate_node(
            amend(entity(NODE_LABELS.DEVICE), identity_value="other-device")
        )
    with pytest.raises(graph.GraphSchemaError, match="IP family"):
        graph.validate_node(amend(entity(NODE_LABELS.IP_ADDRESS), ip_version=6))
    with pytest.raises(graph.GraphSchemaError, match="occurrence"):
        graph.validate_node(amend(ref(), ref_id="0" * 64))
    with pytest.raises(graph.GraphSchemaError, match="Pointer"):
        graph.entity_ref_id(ENVIRONMENT, FLOW_ID, "/src~9endpoint", 0)


def test_occurrence_and_target_independent_relationship_keys():
    first, second = "0" * 64, "1" * 64
    for kind in (EDGE_TYPES.RESOLVED_TO, EDGE_TYPES.HAS_ADDRESS):
        expected = sha256(
            f'[1,"{kind}","{ENVIRONMENT}","{first}"]'.encode()
        ).hexdigest()
        assert graph.relationship_id(kind, ENVIRONMENT, first, second) == expected
        assert graph.relationship_id(kind, ENVIRONMENT, first, "2" * 64) == expected

    def relation(target, occurrence):
        return graph.relationship_id(
            EDGE_TYPES.HAS_PARTICIPANT,
            ENVIRONMENT,
            FLOW_ID,
            target,
            role=graph.ParticipantRole.SOURCE_ENDPOINT,
            object_path="/src_endpoint",
            occurrence_index=occurrence,
        )

    expected = sha256(
        f'[1,"HAS_PARTICIPANT","{ENVIRONMENT}","{FLOW_ID}","source_endpoint","/src_endpoint",0]'.encode()
    ).hexdigest()
    assert relation(first, 0) == relation(second, 0) == expected
    assert relation(first, 1) != expected


def test_participants_validate_direction_scope_role_and_locator():
    flow, occurrence = record(), ref()
    link = participant(flow, occurrence)
    graph.validate_relationship(link, flow, occurrence)
    with pytest.raises(graph.GraphSchemaError, match="environment"):
        graph.validate_relationship(
            replace(
                link, end_id=graph.validate_node(ref(environment=OTHER_ENVIRONMENT))
            ),
            flow,
            ref(environment=OTHER_ENVIRONMENT),
        )
    with pytest.raises(graph.GraphSchemaError, match="endpoints"):
        graph.validate_relationship(
            replace(link, start_id=link.end_id, end_id=link.start_id), occurrence, flow
        )
    target = entity(NODE_LABELS.ENDPOINT)
    with pytest.raises(graph.GraphSchemaError, match="endpoints"):
        graph.validate_relationship(
            replace(link, end_id=graph.validate_node(target)), flow, target
        )
    with pytest.raises(graph.GraphSchemaError, match="role"):
        graph.validate_relationship(
            amend(link, role="destination_endpoint"), flow, occurrence
        )
    with pytest.raises(graph.GraphSchemaError, match="occurrence"):
        graph.validate_relationship(amend(link, occurrence_index=1), flow, occurrence)


def test_inventory_address_participant_checks_grain_kind_and_locator():
    inventory = record(inventory=True)
    subject = ref(inventory=True)
    path = "/device/ip"
    occurrence = amend(
        subject,
        object_path=path,
        ref_id=graph.entity_ref_id(ENVIRONMENT, INVENTORY_ID, path, 0),
        candidate_kind="ip_address",
        ip_value="192.0.2.8",
    )
    link = edge(
        EDGE_TYPES.HAS_PARTICIPANT,
        inventory,
        occurrence,
        record_id=INVENTORY_ID,
        origin_kind="normalized",
        object_path=path,
        occurrence_index=0,
        role="inventory_address",
    )
    assert graph.validate_node(occurrence) != graph.validate_node(subject)
    graph.validate_relationship(link, inventory, occurrence)
    for bad in (
        amend(occurrence, candidate_kind="device"),
        amend(occurrence, object_path="/device"),
        amend(occurrence, occurrence_index=1),
    ):
        with pytest.raises(graph.GraphSchemaError):
            graph.validate_relationship(link, inventory, bad)
    with pytest.raises(graph.GraphSchemaError):
        graph.validate_relationship(link, record(), occurrence)
    with pytest.raises(graph.GraphSchemaError):
        graph.validate_relationship(
            amend(link, role="inventory_subject"), inventory, occurrence
        )


def test_inventory_and_conflicting_supplied_resolution():
    inventory, occurrence, obs = (
        record(inventory=True),
        ref(inventory=True, status="RESOLVED"),
        observation(),
    )
    fields = {
        "record_id": INVENTORY_ID,
        "object_path": "/device",
        "occurrence_index": 0,
        "origin_kind": "source_reported",
    }
    observed = edge(EDGE_TYPES.HAS_OBSERVATION, inventory, obs, **fields)
    refers = edge(EDGE_TYPES.REFERS_TO, obs, occurrence, **fields)
    first, second = (
        entity(NODE_LABELS.DEVICE),
        entity(NODE_LABELS.DEVICE, uid="host-02"),
    )
    evidence = {
        "origin_kind": "derived",
        "evidence_refs": ["fixture:device-uid"],
        "resolution_basis": "fixture",
        "resolver_version": "1",
    }
    primary = edge(EDGE_TYPES.RESOLVED_TO, occurrence, first, **evidence)
    alternative = edge(EDGE_TYPES.RESOLVED_TO, occurrence, second, **evidence)
    links = [
        participant(inventory, occurrence, inventory=True),
        observed,
        refers,
        primary,
    ]
    items = [inventory, occurrence, obs, first, second]
    graph.validate_projection_unit(items, links)
    with pytest.raises(graph.GraphSchemaError, match="duplicate relationship ID"):
        graph.validate_projection_unit(items, [*links, alternative])
    with pytest.raises(graph.GraphSchemaError, match="resolution status"):
        graph.validate_projection_unit(items, links[:-1])
    with pytest.raises(graph.GraphSchemaError, match="resolution status"):
        graph.validate_relationship(
            primary, amend(occurrence, resolution_status="UNRESOLVED"), first
        )
    ip = entity(NODE_LABELS.IP_ADDRESS)
    with pytest.raises(graph.GraphSchemaError, match="canonical target kind"):
        graph.validate_relationship(
            replace(primary, end_id=graph.validate_node(ip)), occurrence, ip
        )


def test_has_address_requires_consistent_ip_namespace_and_scope_and_one_edge():
    endpoint, address = entity(NODE_LABELS.ENDPOINT), entity(NODE_LABELS.IP_ADDRESS)
    link = edge(
        EDGE_TYPES.HAS_ADDRESS,
        endpoint,
        address,
        network_scope_id="lab-a",
        origin_kind="derived",
    )
    graph.validate_projection_unit([endpoint, address], [link])
    with pytest.raises(graph.GraphSchemaError, match="one HAS_ADDRESS"):
        graph.validate_projection_unit([endpoint, address], [])
    for target in (
        entity(NODE_LABELS.IP_ADDRESS, scope="lab-b"),
        entity(NODE_LABELS.IP_ADDRESS, namespace="other"),
    ):
        with pytest.raises(graph.GraphSchemaError, match="provenance differs"):
            graph.validate_relationship(
                replace(link, end_id=graph.validate_node(target)), endpoint, target
            )


def test_ddl_matches_approved_names_and_document():
    cli = runpy.run_path(str(GRAPH_CLI))
    definitions = cli["definitions"]()
    by_kind = Counter(item.kind for item in definitions)
    assert by_kind == {"UNIQUENESS": 4, "RELATIONSHIP_UNIQUENESS": 5, "RANGE": 2}
    spec = (PROJECT_ROOT / "docs/graph_schema_v1.md").read_text(encoding="utf-8")
    assert all(item.ddl + ";" in spec for item in definitions)


@pytest.fixture
def disposable_neo4j():
    if os.environ.get("SOC_TEST_GRAPH_SCHEMA_NEO4J") != "1":
        pytest.skip(
            "Set SOC_TEST_GRAPH_SCHEMA_NEO4J=1 to use a disposable Neo4j container"
        )
    run_id = uuid4().hex[:12]
    label = f"soc.int08a2.owner={run_id}"
    started = subprocess.run(
        [
            "docker",
            "run",
            "--pull=never",
            "--rm",
            "-d",
            "--name",
            f"soc-int08a2-{run_id}",
            "--label",
            label,
            "-p",
            "127.0.0.1::7687",
            "-e",
            "NEO4J_AUTH=none",
            "-e",
            "NEO4J_server_memory_heap_initial__size=256m",
            "-e",
            "NEO4J_server_memory_heap_max__size=256m",
            "-e",
            "NEO4J_server_memory_pagecache_size=128m",
            "neo4j:5.26.34",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    container = started.stdout.strip()
    assert re.fullmatch(r"[0-9a-f]{64}", container)
    try:
        port = subprocess.check_output(
            ["docker", "port", container, "7687/tcp"], text=True, timeout=10
        ).strip()
        assert re.fullmatch(r"127\.0\.0\.1:[0-9]+", port)
        uri = f"bolt://{port}"
        settings = Settings(
            _env_file=None,
            neo4j_uri=uri,
            neo4j_username="neo4j",
            neo4j_password="disposable-test",
        )
        deadline = monotonic() + 65
        while True:
            try:
                with open_driver(settings) as driver:
                    driver.verify_connectivity()
                    with driver.session(database="neo4j") as session:
                        session.run("RETURN 1").consume()
                break
            except (DriverError, Neo4jError):
                if monotonic() >= deadline:
                    pytest.fail("Disposable Neo4j did not become reachable")
                sleep(1)
        yield settings
    finally:
        subprocess.run(
            ["docker", "stop", "--timeout", "20", container],
            check=True,
            capture_output=True,
            timeout=30,
        )
        deadline = monotonic() + 10
        while subprocess.check_output(
            ["docker", "ps", "-a", "--filter", f"label={label}", "--format", "{{.ID}}"],
            text=True,
            timeout=10,
        ).strip():
            if monotonic() >= deadline:
                pytest.fail("Docker did not auto-remove the disposable Neo4j container")
            sleep(0.25)


def test_real_neo4j_schema_initialize_check_drift_and_uniqueness(disposable_neo4j):
    settings = disposable_neo4j
    cli = runpy.run_path(str(GRAPH_CLI))
    definitions = cli["definitions"]()

    def call(*flags):
        result = subprocess.run(
            [sys.executable, "-B", str(GRAPH_CLI), "--database", "neo4j", *flags],
            cwd=PROJECT_ROOT,
            env={
                **os.environ,
                "SOC_NEO4J_URI": settings.neo4j_uri,
                "SOC_NEO4J_USERNAME": settings.neo4j_username,
                "SOC_NEO4J_PASSWORD": settings.neo4j_password.get_secret_value(),
            },
            check=False,
            capture_output=True,
            text=True,
            timeout=45,
        )
        return result.returncode, result.stdout

    with open_driver(settings) as driver, driver.session(database="neo4j") as session:

        def execute(query, **params):
            session.run(query, **params).consume()

        empty = cli["read_catalog"](session)
        assert empty[0] == {}
        assert call("--check")[0] == 1
        assert cli["read_catalog"](session) == empty

        execute(
            "CREATE CONSTRAINT kg_refers_rel_id FOR ()-[r:WRONG_TYPE]-() REQUIRE r.rel_id IS UNIQUE"
        )
        occupied = cli["read_catalog"](session)
        failed, output = call("--apply")
        assert (
            failed == 1
            and "kg_refers_rel_id" in output
            and "definition differs" in output
        )
        assert cli["read_catalog"](session) == occupied
        execute("DROP CONSTRAINT kg_refers_rel_id")

        execute(
            "CREATE RANGE INDEX alternate_range FOR (n:EntityRef) ON (n.environment_id, n.ip_value)"
        )
        execute(
            next(item.ddl for item in definitions if item.name == "kg_ref_scope_ip")
        )
        occupied = cli["read_catalog"](session)
        assert "kg_ref_scope_ip" not in occupied[1]
        failed, output = call("--apply")
        assert (
            failed == 1 and "alternate_range already occupies its definition" in output
        )
        assert cli["read_catalog"](session) == occupied
        execute("DROP INDEX alternate_range")

        successful, output = call("--apply")
        assert (
            successful == 0
            and "Neo4j 5.26.34 community" in output
            and "DDL submitted: 11" in output
        ), output
        constraints, indexes = physical = cli["read_catalog"](session)
        assert set(constraints) == {
            item.name for item in definitions if item.kind != "RANGE"
        }
        assert (
            sum(index["owningConstraint"] is not None for index in indexes.values())
            == 9
        )
        assert {
            name
            for name, index in indexes.items()
            if index["type"] == "RANGE" and index["owningConstraint"] is None
        } == {
            "kg_record_scope_time",
            "kg_ref_scope_ip",
        }
        assert set(
            state
            for index in indexes.values()
            if index["type"] == "RANGE"
            for state in (index["state"],)
        ) == {"ONLINE"}
        repeated, replay_output = call("--apply")
        assert repeated == 0 and "DDL submitted: 0" in replay_output
        read, read_output = call("--check")
        assert read == 0 and "DDL submitted: 0" in read_output
        assert cli["read_catalog"](session) == physical

        # Deliberately minimal fixture rows show that uniqueness alone does not validate shape.
        execute(
            "CREATE (:NormalizedRecord {record_id: $id}), (:NormalizedRecord), (:Fixture {k: 0}), (:Fixture {k: 1})",
            id=FLOW_ID,
        )
        with pytest.raises(Neo4jError, match="already exists"):
            execute("CREATE (:NormalizedRecord {record_id: $id})", id=FLOW_ID)
        relationship_fixture = (
            "MATCH (a:Fixture {k: 0}), (b:Fixture {k: 1}) "
            "CREATE (a)-[:HAS_PARTICIPANT {rel_id: $id}]->(b)"
        )
        execute(relationship_fixture, id="a" * 64)
        with pytest.raises(Neo4jError) as duplicate:
            execute(relationship_fixture, id="a" * 64)
        assert duplicate.value.code.endswith("ConstraintValidationFailed")
        assert cli["read_catalog"](session) == physical
