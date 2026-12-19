"""Scope handoff tests: real SQLite/raw archive, synthetic normalized-event fixtures."""

import base64
import json
import os
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pytest

from soc_graphrag.cdm_core.contracts import MappingReference
from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import (
    build_envelope, build_partition_key, serialize_envelope, validate_external_message,
)
from soc_graphrag.modules.normalized_storage.models import (
    NormalizedEvent, NormalizedRawReference,
)
from soc_graphrag.modules.normalized_storage.repository import NormalizedEventRepository
from soc_graphrag.modules.normalized_storage.scope_handoff import ReplayScopeReader
from soc_graphrag.modules.raw_ingestion.models import KafkaStreamIdentity
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.provisioning import load_config, provision_sources
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.scope import SCOPE_KEY, apply_scopes, load_scope_plan
from soc_graphrag.modules.source_registry.service import SourceRegistryService

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "resources/source_registry/development-ds02.json").is_file())
CONFIG = ROOT / "resources/source_registry"
STREAM = KafkaStreamIdentity(cluster_id="test-scope-cluster", topic_incarnation="test-scope-topic")


def _digest(data):
    return sha256(data).hexdigest()


def _db(tmp_path, plan):
    database = SQLiteDatabase(tmp_path / "scope.sqlite3")
    with database.connect(immediate=True) as conn:
        apply_migrations(conn)
        provision_sources(SourceRepository(conn), load_config(CONFIG / "development-ds02.json"))
    service = SourceRegistryService(database)
    key = service.issue_credential(plan.client_id).api_key
    return database, service, key


def _apply(database, plan):
    with database.connect(immediate=True) as conn:
        apply_scopes(SourceRepository(conn), plan, dry_run=False)


def _archive(database, context, raw, ordinal):
    message = validate_external_message({
        "contract_version": "1.0", "message_id": f"scope-test-{ordinal}",
        "external_source_id": context.external_source_id, "content_type": "application/octet-stream",
        "payload_encoding": "base64", "payload": base64.b64encode(raw).decode("ascii"),
    })
    envelope = build_envelope(message, context, received_at=context.authorized_at)
    record = KafkaRecord("scope-test", 0, ordinal, build_partition_key(context.environment_id, context.source_id), serialize_envelope(envelope), None)
    result = RawRepository(database).persist_validated(STREAM, record, envelope)
    assert result.durable and result.receipt.raw_record_id is not None
    return result.receipt.raw_record_id


def _store(database, context, raw, raw_id, ordinal):
    # Deliberately synthetic normalized event: this tests storage/handoff, not OCSF validation.
    payload = '{"class_uid":3002,"time":1642723200000}'
    report = b'{"fixture":true}'
    event = NormalizedEvent(
        event_id=uuid5(NAMESPACE_URL, f"scope-handoff-test-{ordinal}"),
        processing_run_id="scope-handoff-test", processing_unit_id=str(ordinal),
        environment_id=context.environment_id, source_id=context.source_id,
        class_uid=3002, event_time=1642723200000, payload_json=payload,
        payload_sha256=_digest(payload.encode()), mapping_ref=MappingReference(
            mapping_id="fixture", mapping_version="1", config_format_version=1,
            schema_version="1.7.0", config_sha256="0" * 64, class_uid=3002,
            activity_id=1, type_uid=300201,
        ), schema_version="1.7.0", schema_compile_version=1, schema_sha256="0" * 64,
        transform_revisions=(), validation_report=report, validation_report_sha256=_digest(report),
        validation_correlation_id="fixture", validation_status="VALID", toolkit_version="fixture",
        evidence_quality_status="NOT_ASSESSED", evidence_policy_id="technical-integrity", evidence_policy_version="1.0.0",
        decision_policy_version="2.0.0", graph_eligible=True, stored_at=datetime.now(UTC),
    )
    ref = NormalizedRawReference(raw_id, 0, json.dumps({
        "kind": "cdm.raw.record.v1", "raw_record_id": str(raw_id),
        "environment_id": str(context.environment_id), "source_id": str(context.source_id),
        "sha256": _digest(raw), "adaptation_pointer": "",
    }))
    repo = NormalizedEventRepository(database)
    status, _ = repo.store(event, (ref,))
    assert status == "STORED"
    return repo.read_graph_event(event.event_id, context.environment_id, context.source_id)


@pytest.fixture
def case(tmp_path):
    original = load_scope_plan(CONFIG / "development-ds02-scopes.json")
    selected = [next(a for a in original.assignments if a.producer == p and a.host_partition == "intranet_server") for p in ("openssh", "linux_audit", "suricata")]
    dataset = tmp_path / "dataset"
    (dataset / "raw").mkdir(parents=True)
    raws = [b"Jan 23 16:30:46 intranet-server sshd[42]: Accepted password for fixture from 192.0.2.1 port 12345 ssh2\n", b'type=USER_ACCT msg=audit(1642723200.0:1): pid=42\n', b'{"event_type":"flow","flow_id":42}\n']
    rows, assignments = [], []
    for i, (assignment, raw) in enumerate(zip(selected, raws, strict=True)):
        member = f"gather/intranet_server/logs/fixture-{i}"
        file = f"raw/fixture-{i}"
        (dataset / file).write_bytes(raw)
        row = dict(record_id=f"{member}:1", archive_member=member, source=assignment.producer,
                   host=assignment.host_partition, file=file, offset=0, bytes=len(raw), sha256=_digest(raw))
        if assignment.producer == "suricata":
            row["sensor"] = assignment.host_partition
        rows.append(row)
        assignments.append(assignment.model_copy(update={"record_count": 1, "archive_members": (member,)}))
    provenance = "".join(json.dumps(row) + "\n" for row in rows).encode()
    (dataset / "provenance.jsonl").write_bytes(provenance)
    plan = original.model_copy(update={"provenance_sha256": _digest(provenance), "assignments": tuple(assignments)})
    database, service, key = _db(tmp_path, plan)
    before = service.authorize_ingestion(key, assignments[0].external_source_id)
    _apply(database, plan)
    contexts = [service.authorize_ingestion(key, a.external_source_id) for a in assignments]
    reader = ReplayScopeReader(database, plan, dataset)
    return database, service, key, plan, dataset, raws, before, contexts, reader


def test_page_and_shared_host(case):
    db, _, _, plan, _, raws, _, contexts, reader = case
    for i, (raw, context) in enumerate(zip(raws, contexts, strict=True)):
        _store(db, context, raw, _archive(db, context, raw, i), i)
    page = reader.read_graph_events(plan.environment_id, limit=2)
    assert len(page.items) == 2 and page.next_after_event_id is not None
    last = reader.read_graph_events(plan.environment_id, limit=2, after_event_id=page.next_after_event_id)
    assert len(last.items) == 1 and last.next_after_event_id is None
    scopes = {item.scope.source_id: item.scope for item in (*page.items, *last.items)}
    ssh, audit, suricata = (scopes[a.source_id] for a in plan.assignments)
    assert all(s.status == "VERIFIED_REPLAY_SCOPE" and len(s.evidence) == 1 for s in scopes.values())
    assert ssh.host_scope == audit.host_scope and ssh.account_observation_scope == audit.account_observation_scope
    assert suricata.sensor_scope and not suricata.host_scope and not suricata.account_observation_scope
    assert ssh.evidence[0].dataset_record_ids == (plan.assignments[0].archive_members[0] + ":1",)
    assert len(ssh.evidence[0].source_snapshot_sha256) == 64


def test_authorized_before_provision_does_not_gain_scope(case):
    db, _, _, _, _, raws, before, _, reader = case
    # Authorization snapshot was issued before scope provisioning; archival keeps it unchanged.
    item = _store(db, before, raws[0], _archive(db, before, raws[0], 1), 1)
    scope = reader.resolve(item)
    assert scope.status == "MISSING_SCOPE" and scope.reason == "ARCHIVED_SCOPE_ABSENT"
    assert scope.host_scope is None


def test_current_config_change_does_not_change_archived_scope(case):
    db, _, _, _, _, raws, _, contexts, reader = case
    context = contexts[0]
    item = _store(db, context, raws[0], _archive(db, context, raws[0], 1), 1)
    prior = reader.resolve(item)
    with db.connect(immediate=True) as conn:
        repo = SourceRepository(conn)
        source = repo.get_source(context.source_id)
        repo.update_source_metadata(context.source_id, SourceMetadata(name=source.name, producer_hint=source.producer_hint, source_type_hint=source.source_type_hint, source_config={}))
    assert reader.resolve(item) == prior


def test_wrong_partition_rejected(case):
    db, _, _, _, _, raws, _, contexts, reader = case
    context = contexts[0]
    item = _store(db, context, raws[1], _archive(db, context, raws[1], 1), 1)
    scope = reader.resolve(item)
    assert scope.reason == "RAW_NOT_IN_DECLARED_PARTITION" and scope.host_scope is None


def test_modified_snapshot_scope_rejected(case):
    db, service, key, _, _, raws, _, contexts, reader = case
    context = contexts[0]
    # Archive a deliberately inconsistent operator configuration; do not edit immutable raw rows.
    with db.connect(immediate=True) as conn:
        repo = SourceRepository(conn)
        source = repo.get_source(context.source_id)
        config = dict(source.source_config)
        config[SCOPE_KEY]["host_scope"] = "forged"
        repo.update_source_metadata(context.source_id, SourceMetadata(name=source.name, producer_hint=source.producer_hint, source_type_hint=source.source_type_hint, source_config=config))
    changed = service.authorize_ingestion(key, context.external_source_id)
    item = _store(db, changed, raws[0], _archive(db, changed, raws[0], 1), 1)
    assert reader.resolve(item).reason == "ARCHIVED_SCOPE_OR_BINDING_MISMATCH"


def test_wrong_reference_digest_rejected(case):
    db, _, _, _, _, raws, _, contexts, reader = case
    context = contexts[0]
    item = _store(db, context, raws[0], _archive(db, context, raws[0], 1), 1)
    ref = item.raw_references[0]
    broken = replace(item, raw_references=(replace(ref, reference_json=json.dumps({**json.loads(ref.reference_json), "sha256": "0" * 64})),))
    assert reader.resolve(broken).reason == "RAW_REFERENCE_INTEGRITY_MISMATCH"


def test_missing_reference_does_not_emit_scope(case):
    db, _, _, _, _, raws, _, contexts, reader = case
    context = contexts[0]
    item = _store(db, context, raws[0], _archive(db, context, raws[0], 1), 1)
    assert reader.resolve(replace(item, raw_references=())).status == "REJECTED_SCOPE"


def test_real_ds02_raw_scope_coverage(tmp_path):
    path = os.getenv("SOC_TEST_DS02_DEVELOPMENT")
    if not path:
        pytest.skip("Set SOC_TEST_DS02_DEVELOPMENT to the verified DS.02 development directory")
    dataset = Path(path)
    plan = load_scope_plan(CONFIG / "development-ds02-scopes.json")
    db, service, key = _db(tmp_path, plan)
    _apply(db, plan)
    reader = ReplayScopeReader(db, plan, dataset)
    contexts = {(a.producer, a.host_partition): service.authorize_ingestion(key, a.external_source_id) for a in plan.assignments}
    for i, line in enumerate((dataset / "provenance.jsonl").read_bytes().splitlines()):
        row = json.loads(line)
        with (dataset / row["file"]).open("rb") as stream:
            stream.seek(row["offset"])
            raw = stream.read(row["bytes"])
        context = contexts[row["source"], row["host"]]
        _store(db, context, raw, _archive(db, context, raw, i), i)
    counts = Counter()
    cursor = None
    while True:
        page = reader.read_graph_events(plan.environment_id, limit=50, after_event_id=cursor)
        for item in page.items:
            scope = item.scope
            assert scope.status == "VERIFIED_REPLAY_SCOPE"
            counts["total"] += 1
            counts["sensor"] += bool(scope.sensor_scope)
            counts["host"] += bool(scope.host_scope)
            counts["account"] += bool(scope.account_observation_scope)
        cursor = page.next_after_event_id
        if cursor is None:
            break
    assert counts == {"total": 266, "sensor": 83, "host": 183, "account": 87}
    with db.read_only() as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_mixed_raw_references_rejected(case):
    db, _, _, _, _, raws, _, contexts, reader = case
    left = _store(db, contexts[0], raws[0], _archive(db, contexts[0], raws[0], 1), 1)
    right = _store(db, contexts[1], raws[1], _archive(db, contexts[1], raws[1], 2), 2)
    mixed = replace(left, raw_references=(*left.raw_references, replace(right.raw_references[0], ordinal=1)))
    assert reader.resolve(mixed).reason == "RAW_REFERENCE_INTEGRITY_MISMATCH"


def test_partial_scope_is_not_emitted(case):
    db, _, _, _, _, raws, before, contexts, reader = case
    left = _store(db, contexts[0], raws[0], _archive(db, contexts[0], raws[0], 1), 1)
    right = _store(db, before, raws[0], _archive(db, before, raws[0], 2), 2)
    mixed = replace(left, raw_references=(*left.raw_references, replace(right.raw_references[0], ordinal=1)))
    scope = reader.resolve(mixed)
    assert scope.status == "MISSING_SCOPE" and scope.host_scope is None and not scope.evidence


def test_dataset_digest_changed_rejected(case):
    db, _, _, plan, dataset, _, _, _, _ = case
    with (dataset / "provenance.jsonl").open("ab") as stream:
        stream.write(b"\n")
    with pytest.raises(ValueError, match="Dataset provenance digest mismatch"):
        ReplayScopeReader(db, plan, dataset)
