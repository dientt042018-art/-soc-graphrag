import base64
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import ExternalMessage, build_envelope
from soc_graphrag.modules.source_registry.errors import Conflict
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.provisioning import load_config, provision_sources
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.scope import SCOPE_KEY, ScopePlan, apply_scopes, scope_metadata
from soc_graphrag.modules.source_registry.service import SourceRegistryService

# Test also works in an extracted source-only layout used for offline review.
ROOT = next(p for p in Path(__file__).resolve().parents if (p / "resources/source_registry/development-ds02.json").is_file())


@pytest.fixture
def plan():
    return ScopePlan.model_validate_json((ROOT / "resources/source_registry/development-ds02-scopes.json").read_bytes())


@pytest.fixture
def db(tmp_path):
    db = SQLiteDatabase(tmp_path / "registry.sqlite3")
    with db.connect(immediate=True) as conn:
        apply_migrations(conn)
        provision_sources(SourceRepository(conn), load_config(ROOT / "resources/source_registry/development-ds02.json"))
    return db


def test_scope_plan_coverage_and_roles(plan):
    assert len(plan.assignments) == 17
    assert sum(a.record_count for a in plan.assignments) == 266
    contexts = {(a.producer, a.host_partition): scope_metadata(plan, a) for a in plan.assignments}
    assert sum(a.record_count for a in plan.assignments if "sensor_scope" in scope_metadata(plan, a)) == 83
    assert sum(a.record_count for a in plan.assignments if "host_scope" in scope_metadata(plan, a)) == 183
    assert sum(a.record_count for a in plan.assignments if "account_observation_scope" in scope_metadata(plan, a)) == 87
    for host in ("mail", "intranet_server"):
        ssh, audit = contexts["openssh", host], contexts["linux_audit", host]
        assert ssh["host_scope"] == audit["host_scope"]
        assert ssh["account_observation_scope"] == audit["account_observation_scope"]
    assert contexts["openssh", "intranet_server"]["evidence"]["observed_ssh_hostnames"] == ["intranet-server"]
    assert contexts["openssh", "mail"]["account_observation_scope"] != contexts["openssh", "intranet_server"]["account_observation_scope"]
    assert contexts["suricata", "mail"]["sensor_scope"] != contexts["suricata", "intranet_server"]["sensor_scope"]
    assert all("account_namespace" not in c and "network_scope" not in c for c in contexts.values())
    other = plan.model_copy(update={"environment_id": uuid4()})
    assert scope_metadata(other, plan.assignments[0])["host_scope"] != scope_metadata(plan, plan.assignments[0])["host_scope"]


def test_dry_run_apply_idempotency_and_metadata(db, plan):
    a = plan.assignments[0]
    with db.connect(immediate=True) as conn:
        repo = SourceRepository(conn)
        old = repo.get_source(a.source_id)
        repo.update_source_metadata(a.source_id, SourceMetadata(name=old.name, producer_hint=old.producer_hint, source_type_hint=old.source_type_hint, source_config={"existing": "keep"}))
    with db.read_only() as conn:
        repo = SourceRepository(conn)
        assert apply_scopes(repo, plan) == 17
        assert SCOPE_KEY not in repo.get_source(a.source_id).source_config
    with db.connect(immediate=True) as conn:
        repo = SourceRepository(conn)
        assert apply_scopes(repo, plan, dry_run=False) == 17
        current = repo.get_source(a.source_id)
        assert current.source_config["existing"] == "keep"
        assert apply_scopes(repo, plan, dry_run=False) == 0
        assert repo.get_source(a.source_id) == current
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_conflict_preflight_no_partial_writes(db, plan):
    bad = plan.assignments[-1].model_copy(update={"binding_id": uuid4()})
    broken = plan.model_copy(update={"assignments": (*plan.assignments[:-1], bad)})
    with db.connect(immediate=True) as conn:
        repo = SourceRepository(conn)
        with pytest.raises(Conflict):
            apply_scopes(repo, broken, dry_run=False)
        assert all(SCOPE_KEY not in repo.get_source(a.source_id).source_config for a in plan.assignments)


def test_existing_scope_conflict(db, plan):
    a = plan.assignments[0]
    with db.connect(immediate=True) as conn:
        repo = SourceRepository(conn)
        apply_scopes(repo, plan, dry_run=False)
        source = repo.get_source(a.source_id)
        config = dict(source.source_config)
        config[SCOPE_KEY]["schema_version"] = 2
        repo.update_source_metadata(a.source_id, SourceMetadata(name=source.name, producer_hint=source.producer_hint, source_type_hint=source.source_type_hint, source_config=config))
        with pytest.raises(Conflict):
            apply_scopes(repo, plan, dry_run=False)


def test_reprovision_and_authorized_snapshot(db, plan):
    service = SourceRegistryService(db)
    key = service.issue_credential(plan.client_id).api_key
    a = next(a for a in plan.assignments if a.producer == "openssh")
    before = service.authorize_ingestion(key, a.external_source_id)
    with db.connect(immediate=True) as conn:
        repo = SourceRepository(conn)
        apply_scopes(repo, plan, dry_run=False)
        result = provision_sources(repo, load_config(ROOT / "resources/source_registry/development-ds02.json"))
        assert result.created == 0 and result.unchanged == 36
    after = service.authorize_ingestion(key, a.external_source_id)
    assert SCOPE_KEY not in before.source_config
    assert after.source_config[SCOPE_KEY] == scope_metadata(plan, a)
    message = ExternalMessage(contract_version="1.0", message_id="scope-fixture", external_source_id=a.external_source_id, log_type_hint="login_success", content_type="text/plain", payload_encoding="base64", payload=base64.b64encode(b"fixture").decode())
    envelope = build_envelope(message, after, received_at=datetime.now(UTC))
    assert envelope.source_config[SCOPE_KEY] == after.source_config[SCOPE_KEY]


def test_reject_invalid_plan_version_and_duplicate_json(tmp_path, plan):
    from pydantic import ValidationError

    from soc_graphrag.modules.source_registry.scope import load_scope_plan

    with pytest.raises(ValidationError):
        ScopePlan.model_validate({**plan.model_dump(), "schema_version": True})
    path = tmp_path / "plan.json"
    path.write_text('{"schema_version": 1, "schema_version": 1}', encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        load_scope_plan(path)


def test_dataset_digest_mismatch(tmp_path, plan):
    from soc_graphrag.modules.source_registry.scope import verify_dataset

    (tmp_path / "provenance.jsonl").write_bytes(b"{}\n")
    with pytest.raises(ValueError, match="provenance digest mismatch"):
        verify_dataset(plan, tmp_path)


def test_disabled_source_rejected(db, plan):
    with db.connect(immediate=True) as conn:
        repo = SourceRepository(conn)
        repo.disable_source(plan.assignments[-1].source_id)
        with pytest.raises(Conflict):
            apply_scopes(repo, plan, dry_run=False)
        assert all(SCOPE_KEY not in repo.get_source(a.source_id).source_config for a in plan.assignments)
