"""Verify the RussellMitchell graph in the existing disposable Neo4j test harness."""

import argparse
import json
import os
import runpy
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from threading import Event
from uuid import uuid4

from soc_graphrag.cdm_core.resources import TOOLKIT_EXECUTABLE, WORKSPACE_ROOT
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.knowledge_graph.projection import (
    GraphProjectionRepository,
    GraphProjectionService,
    ProjectionArtifacts,
    ProjectionStatus,
)
from soc_graphrag.modules.knowledge_graph.synchronization import (
    GraphSyncRepository,
    GraphSyncService,
    Neo4jSyncTarget,
)
from soc_graphrag.modules.knowledge_graph.synchronization.models import (
    compatibility_pin,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.provisioning import load_config

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_EMPTY_POLICY = b'{"schema_version":1,"as_of":"2026-12-13T00:00:00Z","policies":[],"registry_sha256":[],"artifacts":[]}'


def _read_graph(session):
    nodes = session.run("""
        MATCH (n) RETURN labels(n) AS labels, properties(n) AS props,
          coalesce(n.ref_id, n.entity_id, n.observation_id, n.record_id) AS id ORDER BY id
    """).data()
    edges = session.run("""
        MATCH (a)-[r]->(b) RETURN type(r) AS kind, properties(r) AS props,
          coalesce(a.ref_id, a.entity_id, a.observation_id, a.record_id) AS start,
          coalesce(b.ref_id, b.entity_id, b.observation_id, b.record_id) AS end
        ORDER BY r.rel_id
    """).data()
    return nodes, edges


def _components(nodes, edges):
    neighbors = defaultdict(set)
    for edge in edges:
        neighbors[edge["start"]].add(edge["end"])
        neighbors[edge["end"]].add(edge["start"])
    remaining = {node["id"] for node in nodes}
    count = 0
    while remaining:
        count += 1
        pending = [remaining.pop()]
        while pending:
            unseen = neighbors[pending.pop()] & remaining
            remaining -= unseen
            pending.extend(unseen)
    return count


def _check_graph(graph, handoffs, raw_reader, fingerprints, require):
    nodes, edges = graph
    labels = Counter(label for node in nodes for label in node["labels"])
    relationships = Counter(edge["kind"] for edge in edges)
    require(
        len(nodes) == 395
        and labels
        == {"NormalizedRecord": 131, "Event": 129, "EntityRef": 262, "Observation": 2},
        "Wrong physical node counts",
    )
    require(
        relationships == {"HAS_PARTICIPANT": 262, "HAS_OBSERVATION": 2, "REFERS_TO": 2},
        "Wrong relationship counts",
    )
    components = _components(nodes, edges)
    require(components == 131, "Wrong connected component count")
    index = {node["id"]: node for node in nodes}
    by_record = {str(item.event.event_id): item for item in handoffs}
    role_counts = Counter()
    for edge in edges:
        start, end = index[edge["start"]], index[edge["end"]]
        require(
            start["props"]["environment_id"]
            == end["props"]["environment_id"]
            == edge["props"]["environment_id"],
            "Cross-environment edge",
        )
        if edge["kind"] == "HAS_PARTICIPANT":
            role = edge["props"]["role"]
            role_counts[role] += 1
            path = {
                "source_endpoint": "/src_endpoint",
                "destination_endpoint": "/dst_endpoint",
                "authenticated_user": "/user",
                "inventory_subject": "/device",
                "inventory_address": "/device/ip",
            }[role]
            require(
                edge["props"]["object_path"] == end["props"]["object_path"] == path,
                "Wrong participant role or locator",
            )
            payload = json.loads(by_record[edge["start"]].event.payload_json)
            mention = payload[path.split("/")[1]]
            require(
                end["props"]["resolution_status"] == "UNRESOLVED"
                and "network_scope_id" not in end["props"],
                "Unverified scope was projected",
            )
            if role == "authenticated_user":
                require(
                    end["props"]["candidate_kind"] == "account"
                    and end["props"]["observed_name"] == mention["name"],
                    "Wrong authenticated account occurrence",
                )
            elif role != "inventory_subject":
                require(
                    end["props"]["ip_value"] == mention["ip"], "Wrong participant IP"
                )
        elif edge["kind"] == "REFERS_TO":
            require(
                end["props"]["object_path"] == "/device",
                "Observation lost its Device subject",
            )

    require(
        role_counts
        == {
            "source_endpoint": 129,
            "destination_endpoint": 100,
            "authenticated_user": 29,
            "inventory_subject": 2,
            "inventory_address": 2,
        },
        "Wrong participant role counts",
    )
    require(
        {node["id"] for node in nodes if "NormalizedRecord" in node["labels"]}
        == by_record.keys(),
        "Graph did not match the READY handoff",
    )
    for record_id, item in by_record.items():
        event = item.event
        props = index[record_id]["props"]
        payload = json.loads(event.payload_json)
        require(
            props["environment_id"] == str(event.environment_id)
            and props["source_id"] == str(event.source_id)
            and props["payload_sha256"]
            == sha256(event.payload_json.encode()).hexdigest()
            and props["mapping_sha256"] == event.mapping_ref.config_sha256
            and props["ocsf_schema_sha256"] == event.schema_sha256
            and props["projection_fingerprint"] == fingerprints[record_id],
            "Graph record provenance differs from the normalized snapshot",
        )
        if event.class_uid == 3002:
            require(
                event.event_time == payload["time"]
                and props["record_time"].to_native()
                == _EPOCH + timedelta(milliseconds=event.event_time)
                and props["time_kind"] == "activity_reported"
                and props["record_kind"] == "authentication_activity"
                and "Event" in index[record_id]["labels"],
                "OpenSSH authentication time differs from normalized time",
            )
        else:
            require(
                props["record_time"].to_native()
                == _EPOCH + timedelta(milliseconds=payload["time"]),
                "Graph record time differs from normalized time",
            )
        if event.class_uid == 4001:
            require(
                all(
                    props[field].to_native()
                    == _EPOCH + timedelta(milliseconds=payload[field])
                    for field in ("start_time", "end_time")
                ),
                "Wrong normalized flow interval",
            )
            require(
                props["cumulative_bytes"] == payload["cumulative_traffic"]["bytes"]
                and props["cumulative_packets"]
                == payload["cumulative_traffic"]["packets"],
                "Wrong flow traffic projection",
            )
        for ordinal, (wire, link) in enumerate(
            zip(props["raw_reference_pins"], item.raw_references, strict=True)
        ):
            pin = json.loads(wire)
            raw = raw_reader.get_raw_record(link.raw_record_id)
            require(
                pin["ordinal"] == ordinal == link.ordinal
                and pin["raw_record_id"] == str(raw.raw_record_id)
                and pin["sha256"] == sha256(raw.raw_payload).hexdigest()
                and pin["locator_sha256"]
                == sha256(link.reference_json.encode()).hexdigest(),
                "Graph-to-raw evidence round trip differs",
            )
    return {
        "physical_nodes": len(nodes),
        "labels": labels,
        "relationships": relationships,
        "total_relationships": len(edges),
        "components": components,
        "roles": role_counts,
        "unresolved_refs": 262,
        "canonical_entities": 0,
    }


def _retain_empty_policy(artifacts):
    return artifacts.retain_snapshot(
        _EMPTY_POLICY,
        approved_sha256=sha256(_EMPTY_POLICY).hexdigest(),
        policy_documents={},
        registry_documents={},
        evidence_artifacts={},
    )


def verify_sync(driver, database, folder):
    extraction = runpy.run_path(
        str(WORKSPACE_ROOT / "scripts/verify-entity-extraction.py")
    )
    schema = runpy.run_path(str(WORKSPACE_ROOT / "scripts/init-graph-schema.py"))
    require = extraction["require"]
    environment = load_config(
        WORKSPACE_ROOT / "resources/source_registry/development.json"
    ).environment.environment_id
    handoffs = tuple(extraction["read_handoff"](database, environment))
    require(
        len(handoffs) == 131,
        "Expected 131 eligible normalized events from the HTTP workload",
    )
    artifacts = ProjectionArtifacts(folder / "retained-artifacts")
    snapshot = _retain_empty_policy(artifacts)
    repository = GraphSyncRepository(database)
    service = GraphSyncService(
        repository,
        GraphProjectionService(GraphProjectionRepository(driver, artifacts)),
        Neo4jSyncTarget(driver, "neo4j"),
    )
    target_id = uuid4()
    with driver.session(database="neo4j") as graph:
        require(_read_graph(graph) == ([], []), "Expected an empty disposable graph")
        version, edition = schema["_server"](graph)
        schema["require_online"](graph, schema["definitions"](), 30)
        approved = snapshot.reference.sha256
        initial = service.create_job(
            target_id, environment, approved_sha256=approved, initialize_target=True
        )
        require(
            initial.counts == {"PENDING": 131}
            and initial.job.compatibility == compatibility_pin(),
            "Unexpected membership or compatibility pin",
        )
        done = service.run_job(initial.job.job_id, Event())
        require(
            done.job.status == "COMPLETED" and done.counts == {"PROJECTED": 131},
            "Graph sync did not project the full workload",
        )
        before = _read_graph(graph)
        nodes = [node for node in before[0] if "GraphSyncTarget" not in node["labels"]]
        require(
            len(before[0]) - len(nodes) == 1, "Expected one target ownership marker"
        )
        with database.read_only() as connection:
            fingerprints = dict(
                connection.execute(
                    "SELECT event_id, fingerprint FROM graph_projection_state WHERE target_id=?",
                    (str(target_id),),
                )
            )
        with RawRepository(database).read() as raw:
            counts = _check_graph(
                (nodes, before[1]), handoffs, raw, fingerprints, require
            )
        replay = service.create_job(target_id, environment, approved_sha256=approved)
        require(
            not replay.counts
            and service.run_job(replay.job.job_id, Event()).job.status == "COMPLETED",
            "Replay selected an already projected event",
        )
        audit = service.verify_target(target_id)
        require(
            (audit.confirmed, audit.present, audit.pending, audit.findings)
            == (131, 131, 0, ()),
            "Target audit disagrees with SQLite",
        )

        legacy = service.create_job(target_id, environment, approved_sha256=approved)
        old_pin = json.loads(legacy.job.compatibility)
        old_pin["extraction"]["ocsf.authentication.logon"] = "1.0.0"
        with database.connect(immediate=True) as connection:
            connection.execute(
                "UPDATE graph_sync_jobs SET compatibility=? WHERE job_id=?",
                (
                    json.dumps(old_pin, sort_keys=True, separators=(",", ":")),
                    str(legacy.job.job_id),
                ),
            )
        blocked = service.run_job(legacy.job.job_id, Event(), resume=True)
        require(
            blocked.job.status == "BLOCKED"
            and blocked.job.block_reason == "INCOMPATIBLE_JOB_PIN",
            "Legacy pin was not blocked",
        )
        require(
            _read_graph(graph) == before,
            "Replay or old job changed Neo4j records or relationships",
        )
    return {
        "status": "PASS",
        "neo4j_version": version,
        "neo4j_edition": edition,
        "normalized_records": len(handoffs),
        "administrative_nodes": 1,
        "replayed_items": 0,
        "old_pin": blocked.job.block_reason,
        "confirmed": audit.confirmed,
        **counts,
    }


def verify_dataset(driver, folder, sample, archive):
    extraction = runpy.run_path(
        str(WORKSPACE_ROOT / "scripts/verify-entity-extraction.py")
    )
    worker = runpy.run_path(
        str(WORKSPACE_ROOT / "scripts/verify-normalization-worker.py")
    )
    resolution = runpy.run_path(
        str(WORKSPACE_ROOT / "scripts/verify-entity-resolution.py")
    )
    environment = load_config(
        WORKSPACE_ROOT / "resources/source_registry/development.json"
    ).environment.environment_id
    require = extraction["require"]
    database_path = folder / "projection.sqlite3"
    worker["verify"](sample, archive, database_path, attribution=False)
    database = SQLiteDatabase(database_path)
    resolution["verify"](database, environment, extraction)
    artifacts = ProjectionArtifacts(folder / "retained-artifacts")
    snapshot = _retain_empty_policy(artifacts)
    require(
        snapshot == resolution["fixture_snapshot"](),
        "Identity policy differs from INT.08C.2",
    )
    service = GraphProjectionService(GraphProjectionRepository(driver, artifacts))
    with database.read_only() as connection:
        before = tuple(connection.iterdump())

    with (
        driver.session(database="neo4j") as graph,
        RawRepository(database).read() as raw,
    ):
        require(
            _read_graph(graph) == ([], []),
            "The verifier requires an empty disposable graph",
        )
        info = graph.run(
            "CALL dbms.components() YIELD versions, edition RETURN versions[0] AS version, edition"
        ).single(strict=True)
        require(
            (info["version"], info["edition"]) == ("5.26.34", "community"),
            "Wrong Neo4j version or edition",
        )
        handoffs = tuple(extraction["read_handoff"](database, environment))
        fingerprints = {}
        for item in handoffs:
            result = service.project(item, snapshot, raw.get_raw_record)
            require(
                result.status is ProjectionStatus.CREATED,
                "Initial projection was not CREATED",
            )
            fingerprints[result.record_id] = result.fingerprint
        created = _read_graph(graph)
        counts = _check_graph(created, handoffs, raw, fingerprints, require)
        for item in reversed(handoffs):
            result = service.project(item, snapshot, raw.get_raw_record)
            require(
                result.status is ProjectionStatus.UNCHANGED
                and result.fingerprint == fingerprints[result.record_id],
                "Replay changed projection",
            )
        require(_read_graph(graph) == created, "Replay changed the actual graph")
    with database.read_only() as connection:
        require(
            tuple(connection.iterdump()) == before,
            "Projection changed temporary SQLite",
        )
    return {
        "status": "PASS",
        "neo4j_version": info["version"],
        "neo4j_edition": info["edition"],
        **counts,
        "created": len(fingerprints),
        "unchanged": len(fingerprints),
        "sqlite_unchanged": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--allow-draft", action="store_true", required=True)
    args = parser.parse_args()
    if not all(
        path.is_file() for path in (args.sample, args.archive, TOOLKIT_EXECUTABLE)
    ):
        parser.exit(
            2, "BLOCKED: sample, archive and pinned Toolkit executable are required.\n"
        )
    return subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "-q",
            "-s",
            "-p",
            "no:cacheprovider",
            "backend/tests/test_graph_projection_integration.py::test_real_dataset_projection",
        ],
        cwd=WORKSPACE_ROOT,
        env={
            **os.environ,
            "SOC_TEST_GRAPH_SCHEMA_NEO4J": "1",
            "SOC_TEST_RUSSELL_SAMPLE": str(args.sample.resolve()),
            "SOC_TEST_RUSSELL_ARCHIVE": str(args.archive.resolve()),
        },
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
