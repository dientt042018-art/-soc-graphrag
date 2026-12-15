"""Graph projection acceptance against an isolated Neo4j Community container."""

import json
import os
import runpy
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from neo4j.exceptions import IncompleteCommit
from test_entity_extraction import with_payload
from test_entity_resolution import _OTHER_ENV, _REGISTRY, entry, fixture, registry
from test_graph_projection import approved, build, refs
from test_graph_schema import GRAPH_CLI, PROJECT_ROOT
from test_graph_schema import disposable_neo4j as disposable_neo4j

from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.modules.knowledge_graph.projection import (
    CommitOutcomeUnknown,
    GraphProjectionRepository,
    GraphProjectionService,
    ProjectionArtifacts,
    ProjectionConflict,
    ProjectionIntegrityError,
    ProjectionStatus,
    ProjectionStorageError,
)


def initialize(settings):
    result = subprocess.run(
        [sys.executable, "-B", str(GRAPH_CLI), "--database", "neo4j", "--apply"],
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
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Neo4j 5.26.34 community" in result.stdout


def state(session):
    nodes = session.run("""
        MATCH (n) RETURN labels(n) AS labels, properties(n) AS props
        ORDER BY coalesce(n.ref_id, n.entity_id, n.observation_id, n.record_id)
    """).data()
    edges = session.run("""
        MATCH (a)-[r]->(b)
        RETURN type(r) AS kind, properties(r) AS props,
          coalesce(a.ref_id, a.entity_id, a.observation_id, a.record_id) AS start,
          coalesce(b.ref_id, b.entity_id, b.observation_id, b.record_id) AS end
        ORDER BY r.rel_id
    """).data()
    return nodes, edges


def project(service, pair, snapshot, **params):
    item, raw = pair
    return service.project(item, snapshot, {raw.raw_record_id: raw}.get, **params)


def _cross_source(session, flow, inventory, separated, foreign):
    match = """
        MATCH (f:Event {record_id:$f})-[:HAS_PARTICIPANT {role:'source_endpoint'}]->(:EntityRef)
          -[:RESOLVED_TO]->(:Endpoint)-[:HAS_ADDRESS]->(ip:IPAddress)
          <-[w:RESOLVED_TO]-(ref:EntityRef)<-[:HAS_PARTICIPANT {role:'inventory_address'}]-(v:NormalizedRecord {record_id:$v})
        RETURN ip.entity_id AS address, ref.resolution_status AS status, w.evidence_refs AS evidence
    """
    arguments = {"f": str(flow[0].event.event_id)}
    row = session.run(match, **arguments, v=str(inventory[0].event.event_id)).single(
        strict=True
    )
    assert row["status"] == "RESOLVED" and row["evidence"]
    [proof] = [json.loads(line) for line in row["evidence"]]
    for pair in (separated, foreign):
        assert (
            session.run(match, **arguments, v=str(pair[0].event.event_id)).single()
            is None
        )
    actual = session.run(
        """
        MATCH (n:NormalizedRecord {record_id:$id})-[:HAS_PARTICIPANT {role:'inventory_subject'}]->(ref)
        RETURN ref.resolution_status AS status, n.payload_sha256 AS digest, n.raw_reference_pins AS raw
    """,
        id=str(inventory[0].event.event_id),
    ).single(strict=True)
    assert actual["status"] == "UNRESOLVED"
    assert (
        actual["digest"] == sha256(inventory[0].event.payload_json.encode()).hexdigest()
    )
    pin = json.loads(actual["raw"][0])
    assert pin["raw_record_id"] == str(inventory[1].raw_record_id)
    assert pin["sha256"] == sha256(inventory[1].raw_payload).hexdigest()
    return proof, row["address"]


def _reference_state(session, pair):
    return session.run(
        """
        MATCH (:Event {record_id:$id})-[:HAS_PARTICIPANT {role:'source_endpoint'}]->(ref)
        OPTIONAL MATCH (ref)-[r:RESOLVED_TO]->(target)
        RETURN properties(ref) AS ref, collect(r.rel_id) AS resolution, collect(target.entity_id) AS targets
    """,
        id=str(pair[0].event.event_id),
    ).single(strict=True)


def test_transactional_projection_and_synthetic_cross_source(
    disposable_neo4j, tmp_path
):
    initialize(disposable_neo4j)
    artifacts = ProjectionArtifacts(tmp_path / "artifacts")
    flow = fixture("db-synth-flow")
    inventory = fixture("db-synth-inventory", inventory=True)
    separated = fixture("db-synth-separate", inventory=True, interface="tap-other")
    other_registry = registry(_OTHER_ENV)
    foreign = fixture("db-synth-other-env", other_registry, inventory=True)
    home_flow = entry("flow", flow)
    home_inventory = entry(
        "inventory",
        inventory,
        conditions={"vantage_id": "fixture:local", "interface_uid": "tap-local"},
    )
    # Distinct source contexts for the two same-environment inventory occurrences.
    inventory_item, inventory_raw = inventory
    inventory = (
        with_payload(
            inventory_item,
            device={
                "hostname": "synthetic-host",
                "ip": "192.0.2.20",
                "interface_uid": "tap-local",
            },
        ),
        inventory_raw,
    )
    separate_policy = entry(
        "separate",
        separated,
        scope="lab:other",
        conditions={"vantage_id": "fixture:other", "interface_uid": "tap-other"},
    )
    verified = approved(
        artifacts,
        home_flow,
        home_inventory,
        separate_policy,
        entry("foreign", foreign),
        registries=(_REGISTRY, other_registry),
    )
    empty = approved(artifacts)
    with (
        open_driver(disposable_neo4j) as driver,
        driver.session(database="neo4j") as session,
    ):
        repository = GraphProjectionRepository(driver, artifacts)
        service = GraphProjectionService(repository)
        for pair in (flow, inventory, separated, foreign):
            assert project(service, pair, verified).status is ProjectionStatus.CREATED
        before = state(session)
        for pair in (flow, inventory, separated, foreign):
            assert project(service, pair, verified).status is ProjectionStatus.UNCHANGED
        assert state(session) == before
        proof, common_ip = _cross_source(session, flow, inventory, separated, foreign)
        assert (
            json.loads(artifacts.read(proof["policy"]["sha256"]))["policy_id"]
            == "inventory"
        )
        evidence = json.loads(artifacts.read(proof["artifact"]["artifact_sha256"]))
        assert (
            evidence[proof["artifact"]["pointer"].lstrip("/")] == "synthetic segments"
        )
        assert (
            session.run(
                "MATCH (n:IPAddress {entity_id:$id}) RETURN count(n) AS c", id=common_ip
            ).single()["c"]
            == 1
        )

        # Change only resolution, while preserving the shared address from inventory.
        current = build(flow, verified).fingerprint
        original = _reference_state(session, flow)
        rel_id = original["resolution"][0]
        alternative = approved(artifacts, entry("next", flow, scope="lab:next"))
        replacement = project(
            service, flow, alternative, expected_current_fingerprint=current
        )
        assert replacement.status is ProjectionStatus.REPLACED
        new = _reference_state(session, flow)
        assert new["resolution"] == [rel_id] and new["targets"] != original["targets"]
        assert new["ref"]["network_scope_id"] == "lab:next"
        assert (
            project(
                service, flow, alternative, expected_current_fingerprint=current
            ).status
            is ProjectionStatus.UNCHANGED
        )
        with pytest.raises(ProjectionConflict):
            project(service, flow, verified, expected_current_fingerprint=current)
        assert _reference_state(session, flow) == new

        unresolved = project(
            service, flow, empty, expected_current_fingerprint=replacement.fingerprint
        )
        assert unresolved.status is ProjectionStatus.REPLACED
        removed = _reference_state(session, flow)
        assert (
            removed["ref"]["resolution_status"] == "UNRESOLVED"
            and "network_scope_id" not in removed["ref"]
        )
        assert removed["resolution"] == []
        assert (
            session.run(
                "MATCH (n:IPAddress {entity_id:$id}) RETURN count(n) AS c", id=common_ip
            ).single()["c"]
            == 1
        )

        restored = project(
            service, flow, verified, expected_current_fingerprint=unresolved.fingerprint
        )
        assert restored.status is ProjectionStatus.REPLACED
        ambiguous = approved(
            artifacts, home_flow, entry("other", flow, scope="lab:ambiguous")
        )
        result = project(
            service, flow, ambiguous, expected_current_fingerprint=restored.fingerprint
        )
        changed = _reference_state(session, flow)
        assert (
            changed["ref"]["resolution_status"] == "AMBIGUOUS"
            and len(changed["ref"]["resolution_evidence"]) == 2
        )
        assert changed["targets"] == [] and "network_scope_id" not in changed["ref"]
        same_target = project(
            service, flow, alternative, expected_current_fingerprint=result.fingerprint
        )
        assert same_target.status is ProjectionStatus.REPLACED
        evidence_only = approved(artifacts, entry("new-proof", flow, scope="lab:next"))
        after = project(
            service,
            flow,
            evidence_only,
            expected_current_fingerprint=same_target.fingerprint,
        )
        state_now = _reference_state(session, flow)
        assert after.status is ProjectionStatus.REPLACED
        assert state_now["targets"] == new["targets"] and state_now["resolution"] == [
            rel_id
        ]
        assert (
            json.loads(state_now["ref"]["resolution_evidence"][0])["policy"][
                "policy_id"
            ]
            == "new-proof"
        )

        _check_rollback(
            driver, artifacts, session, service, flow, after.fingerprint, verified
        )
        _check_identity_conflicts(session, service, flow, foreign, evidence_only, empty)
        _check_conflicts(
            session, service, flow, after.fingerprint, evidence_only, empty
        )


def _check_rollback(driver, artifacts, session, service, flow, fingerprint, verified):
    class FailingRepository(GraphProjectionRepository):
        def _write_transaction(self, tx, unit, expected):
            super()._write_transaction(tx, unit, expected)
            tx.run(
                "CREATE (:NormalizedRecord {record_id:$id})", id=unit.record_id
            ).consume()
            raise AssertionError("Neo4j did not enforce the uniqueness constraint")

    failing = GraphProjectionService(FailingRepository(driver, artifacts))
    initial = state(session)
    fresh = fixture("db-rollback-new")
    for pair, expected in ((fresh, None), (flow, fingerprint)):
        with pytest.raises(ProjectionStorageError) as rejected:
            project(failing, pair, verified, expected_current_fingerprint=expected)
        assert not rejected.value.retryable
        assert state(session) == initial

    class AckLostDriver:
        def session(self, **params):
            return self.Session(driver.session(**params))

        class Session:
            def __init__(self, real):
                self.real = real

            def __enter__(self):
                self.real.__enter__()
                return self

            def __exit__(self, *exc):
                return self.real.__exit__(*exc)

            def execute_write(self, callback):
                self.real.execute_write(callback)
                raise IncompleteCommit(
                    "synthetic lost acknowledgement after real commit"
                )

    uncertain = GraphProjectionService(
        GraphProjectionRepository(AckLostDriver(), artifacts)
    )
    with pytest.raises(CommitOutcomeUnknown):
        project(uncertain, flow, verified, expected_current_fingerprint=fingerprint)
    assert (
        project(
            service, flow, verified, expected_current_fingerprint=fingerprint
        ).status
        is ProjectionStatus.UNCHANGED
    )
    restored = project(service, flow, verified).fingerprint
    prior = approved(artifacts, entry("new-proof", flow, scope="lab:next"))
    assert (
        project(service, flow, prior, expected_current_fingerprint=restored).fingerprint
        == fingerprint
    )


def _check_identity_conflicts(session, service, flow, foreign, verified, empty):
    current_id = str(flow[0].event.event_id)
    foreign_id = str(foreign[0].event.event_id)
    result = _reference_state(session, flow)
    ref_id = result["ref"]["ref_id"]
    endpoint_id = result["targets"][0]
    pending = fixture("db-rel-conflict")
    pending_unit = build(pending, empty)
    wrong_id = next(
        edge.properties["rel_id"]
        for edge in pending_unit.relationships
        if edge.properties["role"] == "source_endpoint"
    )
    session.run(
        """
        MATCH (n:NormalizedRecord {record_id:$foreign}), (ref:EntityRef {ref_id:$ref})
        CREATE (n)-[:HAS_PARTICIPANT {rel_id:$wrong}]->(ref)
    """,
        foreign=foreign_id,
        ref=ref_id,
        wrong=wrong_id,
    ).consume()
    bad = state(session)
    with pytest.raises(ProjectionConflict, match="relationship ID"):
        project(service, pending, empty)
    with pytest.raises(ProjectionIntegrityError):
        project(service, flow, verified)
    assert state(session) == bad
    session.run(
        "MATCH ()-[r:HAS_PARTICIPANT {rel_id:$wrong}]->() DELETE r", wrong=wrong_id
    ).consume()

    session.run(
        "MATCH (n:Entity {entity_id:$id}) SET n.identity_namespace = 'changed-issuer'",
        id=endpoint_id,
    ).consume()
    bad = state(session)
    with pytest.raises(ProjectionIntegrityError, match="identity contract"):
        project(service, flow, verified)
    assert state(session) == bad
    session.run(
        "MATCH (n:Entity {entity_id:$id}) SET n.identity_namespace = 'lab:network-authority'",
        id=endpoint_id,
    ).consume()
    session.run(
        "MATCH (n:EntityRef {ref_id:$id}) SET n.occurrence_index = 1", id=ref_id
    ).consume()
    bad = state(session)
    with pytest.raises(ProjectionIntegrityError, match="identity contract"):
        project(service, flow, verified)
    assert state(session) == bad
    session.run(
        "MATCH (n:EntityRef {ref_id:$id}) SET n.occurrence_index = 0", id=ref_id
    ).consume()
    session.run(
        "MATCH (n:NormalizedRecord {record_id:$id}) SET n:Unexpected", id=current_id
    ).consume()
    bad = state(session)
    with pytest.raises(ProjectionIntegrityError, match="label"):
        project(service, flow, verified)
    assert state(session) == bad
    session.run(
        "MATCH (n:NormalizedRecord {record_id:$id}) REMOVE n:Unexpected", id=current_id
    ).consume()


def _check_conflicts(session, service, flow, fingerprint, verified, empty):
    item, raw = flow
    old = state(session)
    with pytest.raises(ProjectionConflict, match="lineage"):
        project(
            service,
            (with_payload(item, status_id=1), raw),
            verified,
            expected_current_fingerprint=fingerprint,
        )
    assert state(session) == old
    with pytest.raises(ProjectionConflict, match="fingerprint"):
        project(service, flow, empty)

    unit = build(flow, verified)
    ref_id = refs(unit)["/src_endpoint"]["ref_id"]
    session.run(
        "MATCH (n:EntityRef {ref_id:$id}) SET n.observed_name = 'outside-change'",
        id=ref_id,
    ).consume()
    bad = state(session)
    with pytest.raises(ProjectionIntegrityError, match="fingerprint"):
        project(service, flow, verified)
    assert state(session) == bad
    session.run(
        "MATCH (n:EntityRef {ref_id:$id}) REMOVE n.observed_name", id=ref_id
    ).consume()
    session.run(
        "MATCH (:Event)-[r:HAS_PARTICIPANT]->(:EntityRef {ref_id:$id}) DELETE r",
        id=ref_id,
    ).consume()
    damaged = state(session)
    with pytest.raises(ProjectionIntegrityError):
        project(service, flow, verified)
    assert state(session) == damaged


def test_real_dataset_projection(disposable_neo4j, russell_sample, russell_archive):
    initialize(disposable_neo4j)
    verifier = runpy.run_path(str(PROJECT_ROOT / "scripts/verify-graph-projection.py"))
    with (
        open_driver(disposable_neo4j) as driver,
        TemporaryDirectory(prefix="soc-int08d-") as folder,
    ):
        result = verifier["verify_dataset"](
            driver, Path(folder), russell_sample, russell_archive
        )
    print(json.dumps(result, sort_keys=True), flush=True)
