"""Schema guards and runtime scope integration (no live Neo4j writes)."""

import json
import runpy
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from test_kg08r3_scope_handoff import _archive, _store, case  # noqa: F401

from soc_graphrag.cdm_core.contracts import MappingReference
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.resolution_v21 import (
    ObservationPolicy,
    ScopedIdentityResolver,
)
from soc_graphrag.modules.normalized_storage.repository import NormalizedEventRepository
from soc_graphrag.modules.normalized_storage.runtime_scope import (
    RuntimeScopeError,
    RuntimeScopeReader,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def cli():
    return runpy.run_path(str(ROOT / "scripts/init-graph-schema.py"))


class Result:
    def __init__(self, rows):
        self.rows = rows

    def data(self):
        return self.rows


class Session:
    def __init__(self, constraints=(), indexes=(), *, present=False, identity="test-id"):
        self.constraints = list(constraints)
        self.indexes = list(indexes)
        self.present = present
        self.identity = identity

    def run(self, query):
        text = str(query)
        if text.startswith("SHOW CONSTRAINTS"):
            return Result(self.constraints)
        if text.startswith("SHOW INDEXES"):
            return Result(self.indexes)
        if text.startswith("CALL db.info()"):
            return Result([{"id": self.identity, "name": "neo4j"}])
        if text.startswith("MATCH (n)"):
            return Result([{"present": 1}] if self.present else [])
        raise AssertionError("unexpected query or write")


def catalog(defs):
    constraints, indexes = [], []
    for d in defs:
        row = dict(name=d.name, entityType=d.entity, labelsOrTypes=[d.label], properties=list(d.properties))
        if d.kind != "RANGE":
            constraints.append(dict(row, type=d.kind, ownedIndex=d.name))
        indexes.append(dict(row, type="RANGE", state="ONLINE",
                            owningConstraint=d.name if d.kind != "RANGE" else None))
    return constraints, indexes


def test_definition_versions(cli):
    assert len(cli["definitions"]()) == 11
    assert Counter(d.kind for d in cli["definitions"]("2.1")) == {
        "UNIQUENESS": 2, "RELATIONSHIP_UNIQUENESS": 13, "RANGE": 4,
    }


def test_empty_catalog_and_complete_catalog(cli):
    defs = cli["definitions"]("2.1")
    assert cli["inspect_catalog"](Session(), defs) == (defs, {})
    missing, states = cli["inspect_catalog"](Session(*catalog(defs)), defs)
    assert not missing and len(states) == 19 and set(states.values()) == {"ONLINE"}


def test_legacy_catalog_blocks_v21(cli):
    with pytest.raises(cli["SchemaError"], match="Legacy or foreign"):
        cli["inspect_catalog"](Session(*catalog(cli["definitions"]())), cli["definitions"]("2.1"))


def test_v21_catalog_blocks_v1(cli):
    with pytest.raises(cli["SchemaError"], match="v1 schema operations are blocked"):
        cli["inspect_catalog"](Session(*catalog(cli["definitions"]("2.1"))), cli["definitions"]())


def test_wrong_index_shape_blocks_v21(cli):
    defs = cli["definitions"]("2.1")
    cs, ix = catalog(defs)
    ix[-1]["properties"] = ["wrong"]
    with pytest.raises(cli["SchemaError"], match="Schema conflict"):
        cli["inspect_catalog"](Session(cs, ix), defs)


def test_foreign_index_blocks_v21(cli):
    ix = [dict(name="foreign", type="RANGE")]
    with pytest.raises(cli["SchemaError"], match="Legacy or foreign"):
        cli["inspect_catalog"](Session(indexes=ix), cli["definitions"]("2.1"))


def test_partial_catalog_and_nonempty_guard(cli):
    defs = cli["definitions"]("2.1")
    s = Session(*catalog(defs[:1]), present=True)
    missing, _ = cli["inspect_catalog"](s, defs)
    assert missing == defs[1:]
    with pytest.raises(cli["SchemaError"], match="Nonempty graph"):
        cli["require_empty_for_v21_apply"](s, missing)
    cli["require_empty_for_v21_apply"](s, ())  # complete catalog: no write
    cli["require_empty_for_v21_apply"](Session(), missing)


def test_database_identity_guard(cli):
    assert cli["database_identity"](Session(), "neo4j", None) == "test-id"
    with pytest.raises(cli["SchemaError"], match="identity mismatch"):
        cli["database_identity"](Session(), "neo4j", "wrong-id")


def test_no_scope_returns_archived_lineage(case):  # noqa: F811
    db, _, _, plan, _, raws, before, _, _ = case
    original = _store(db, before, raws[0], _archive(db, before, raws[0], 1), 1)
    runtime = RuntimeScopeReader(db)
    item = runtime.read_graph_event(original.event.event_id, plan.environment_id)
    assert item.handoff == original
    assert item.scope.status == "MISSING_SCOPE"
    assert item.scope.reason == "ARCHIVED_SCOPE_ABSENT"
    assert item.scope.host_scope is None and item.scope.provenance_sha256 is None
    assert item.scope.evidence[0].dataset_record_ids == ()
    assert len(item.scope.evidence[0].source_snapshot_sha256) == 64
    assert runtime.read_graph_event(original.event.event_id, uuid4()) is None
    assert runtime.read_graph_event(original.event.event_id, plan.environment_id, uuid4()) is None


def test_verified_scope_keeps_exact_existing_contract(case):  # noqa: F811
    db, _, _, plan, dataset, raws, _, contexts, replay = case
    original = _store(db, contexts[0], raws[0], _archive(db, contexts[0], raws[0], 1), 1)
    runtime = RuntimeScopeReader(db, replay_plan=plan, replay_dataset=dataset)
    assert runtime.read_graph_event(original.event.event_id, plan.environment_id).scope == replay.resolve(original)


def test_claim_without_proof_is_rejected(case):  # noqa: F811
    db, _, _, plan, _, raws, _, contexts, _ = case
    original = _store(db, contexts[0], raws[0], _archive(db, contexts[0], raws[0], 1), 1)
    with pytest.raises(RuntimeScopeError, match="REPLAY_SCOPE_PROOF_REQUIRED"):
        RuntimeScopeReader(db).read_graph_event(original.event.event_id, plan.environment_id)


def test_claim_with_wrong_raw_partition_is_rejected(case):  # noqa: F811
    db, _, _, plan, dataset, raws, _, contexts, _ = case
    original = _store(db, contexts[0], raws[1], _archive(db, contexts[0], raws[1], 1), 1)
    with pytest.raises(RuntimeScopeError, match="RAW_NOT_IN_DECLARED_PARTITION"):
        RuntimeScopeReader(db, replay_plan=plan, replay_dataset=dataset).read_graph_event(
            original.event.event_id, plan.environment_id)


def test_pagination_mixed_unscoped_and_verified(case):  # noqa: F811
    db, _, _, plan, dataset, raws, before, contexts, _ = case
    _store(db, before, raws[0], _archive(db, before, raws[0], 1), 1)
    _store(db, contexts[1], raws[1], _archive(db, contexts[1], raws[1], 2), 2)
    runtime = RuntimeScopeReader(db, replay_plan=plan, replay_dataset=dataset)
    first = runtime.read_graph_events(plan.environment_id, limit=1)
    second = runtime.read_graph_events(plan.environment_id, limit=1, after_event_id=first.next_after_event_id)
    assert len(first.items) == len(second.items) == 1 and second.next_after_event_id is None
    assert {i.scope.status for i in first.items + second.items} == {"MISSING_SCOPE", "VERIFIED_REPLAY_SCOPE"}


def test_plan_dataset_required_together(case):  # noqa: F811
    db, _, _, plan, dataset, _, _, _, _ = case
    with pytest.raises(ValueError, match="together"):
        RuntimeScopeReader(db, replay_plan=plan)
    with pytest.raises(ValueError, match="together"):
        RuntimeScopeReader(db, replay_dataset=dataset)


def test_new_unscoped_log_maps_without_inventing_shared_entities(case):  # noqa: F811
    db, _, _, plan, dataset, _, before, _, _ = case
    raw = b"Jan 24 12:00:00 new-host sshd[51]: Accepted password for fixture from 192.0.2.2 port 12345 ssh2\n"
    original = _store(db, before, raw, _archive(db, before, raw, 1), 1)
    engine = GraphMappingEngine(ROOT / "resources/graph_mappings", ROOT / "resources/ocsf/ocsf-1.7.0.compiled.json")
    mapping = "linux_auth.ssh_login_accepted"
    pin = engine.configs[3002][0]["source_mappings"][mapping]
    activity = pin["activities"][0]
    payload = json.dumps({"class_uid": 3002, "activity_id": activity,
                          "type_uid": 300200 + activity, "time": original.event.event_time,
                          "user": {"name": "fixture"}, "src_endpoint": {"ip": "192.0.2.2"},
                          "unmapped": {"openssh_observed_hostname": "new-host", "openssh_sshd_pid": 51}})
    event = replace(original.event, event_id=uuid5(NAMESPACE_URL, "int01b-new-event"),
                    processing_unit_id="int01b-new-event", payload_json=payload,
                    payload_sha256=sha256(payload.encode()).hexdigest(),
                    schema_sha256=engine.schema_sha256,
                    mapping_ref=MappingReference(mapping_id=mapping, mapping_version=pin["version"],
                        config_sha256=pin["digests"][0], config_format_version=1, schema_version="1.7.0",
                        class_uid=3002, activity_id=activity, type_uid=300200 + activity))
    NormalizedEventRepository(db).store(event, original.raw_references)
    item = RuntimeScopeReader(db, replay_plan=plan, replay_dataset=dataset).read_graph_event(
        event.event_id, plan.environment_id)
    preview = ScopedIdentityResolver(engine, policy=ObservationPolicy.DS02_OBSERVED_LABEL).resolve(item)
    assert preview.mapping.event_properties["scope_status"] == "MISSING_SCOPE"
    assert preview.mapping.event_properties["observed_ips"] == ["192.0.2.2"]
    assert preview.mapping.event_properties["observed_account_labels"] == ["fixture"]
    assert preview.decisions and all(d.status == "FALLBACK_ONLY" for d in preview.decisions)
    assert not preview.entities and not preview.relationships and not preview.writable


def test_bad_reference_never_downgrades_to_missing_scope(case):  # noqa: F811
    db, _, _, _, _, raws, before, _, _ = case
    original = _store(db, before, raws[0], _archive(db, before, raws[0], 1), 1)
    ref = original.raw_references[0]
    wrong = replace(ref, reference_json=json.dumps({**json.loads(ref.reference_json), "sha256": "0" * 64}))
    with RawRepository(db).read() as reader, pytest.raises(RuntimeScopeError, match="RAW_REFERENCE_INTEGRITY_MISMATCH"):
        RuntimeScopeReader(db)._resolve(reader, replace(original, raw_references=(wrong,)))
