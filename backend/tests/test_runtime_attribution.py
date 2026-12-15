import base64
import json
import os
import runpy
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
from cdm_core.test_toolkit_adapter import FakeToolkit, mock_toolkit
from test_mapping_input_builder import FACTS, FLOW, ssh
from test_normalization_worker import ARCHIVE, state_for

from soc_graphrag.cdm_core.mapping_engine.toolkit_adapter import ToolkitAdapter
from soc_graphrag.cdm_core.resources import (
    RESOURCE_ROOT,
    TOOLKIT_EXECUTABLE,
    WORKSPACE_ROOT,
)
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import (
    IngestionError,
    validate_external_message,
)
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.mapping import MappingRegistry
from soc_graphrag.modules.normalization.mapping_input.attribution import (
    APPROVAL_KEY,
    AppliedApproval,
    resolve_producer_attribution,
)
from soc_graphrag.modules.normalization.models import Outcome, ProcessingIdentity, Stage
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
)
from soc_graphrag.modules.normalization.pipeline import NormalizationPipeline
from soc_graphrag.modules.normalization.source_adapter import SourceAdapterService
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry
from soc_graphrag.modules.normalization.state import NormalizationStateRepository
from soc_graphrag.modules.normalization.validation import ValidationService
from soc_graphrag.modules.normalized_storage import (
    NormalizedEventRepository,
    NormalizedStorageService,
    NormalizedStorageUnavailable,
)
from soc_graphrag.modules.source_registry.errors import Conflict
from soc_graphrag.modules.source_registry.provisioning import (
    apply_producer_approval,
    load_config,
    provision_sources,
)
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService
from soc_graphrag.worker.normalization_worker import NormalizationWorker

VERIFY = runpy.run_path(str(WORKSPACE_ROOT / "scripts/verify-normalization-worker.py"))
CONFIG_PATH = WORKSPACE_ROOT / "resources/source_registry/development.json"


@pytest.fixture(scope="module")
def registry():
    return MappingRegistry.from_directory(allow_draft=True)


@pytest.fixture(scope="module")
def parse():
    profiles = SourceAdapterService(
        ProfileRegistry.from_directory(RESOURCE_ROOT / "source_profiles")
    )
    parser = ParserService(
        ParserRegistry.defaults(),
        ParserConfigRegistry.from_directory(RESOURCE_ROOT / "parser_configs"),
    )
    decoder = PayloadDecoder()

    def parsed(raw):
        result = parser.parse(profiles.adapt(decoder.decode(raw)))
        assert result.parsed_record is not None
        return result.parsed_record

    return parsed


def archive_record(raw_repo, contexts, source="suricata-01", *, offset=0, payload=None):
    data, media, hint = {
        "suricata-01": (FLOW, "application/json", "flow"),
        "ansible-01": (FACTS, "application/json", "host_facts_snapshot"),
        "linux-auth-01": (ssh(), "text/plain", "ssh_login_accepted"),
    }[source]
    fixture = ARCHIVE["FixtureRecord"](
        source, media, hint, data if payload is None else payload
    )
    (raw_id,) = ARCHIVE["archive"](raw_repo, [fixture], contexts, start_offset=offset)
    with raw_repo.read() as reader:
        return reader.get_raw_record(raw_id)


@pytest.fixture
def approved_raw(tmp_path):
    approvals = tuple(VERIFY["replay_approvals"]())
    repo, contexts = ARCHIVE["open_temporary_archive"](
        tmp_path / "attribution.sqlite3", approvals=approvals
    )
    return archive_record(repo, contexts), archive_record(
        repo, contexts, "ansible-01", offset=1
    )


@pytest.mark.parametrize(("index", "producer"), [(0, "suricata"), (1, "ansible")])
def test_approval_resolves_with_scoped_identity(approved_raw, parse, index, producer):
    raw = approved_raw[index]
    parsed = parse(raw)
    resolved = resolve_producer_attribution(parsed, raw)
    attestation = resolved.attestation
    assert resolved.diagnostic is None
    assert attestation.origin == "approved_configuration"
    assert attestation.producer_type == producer
    assert attestation.scope.raw_record_id == raw.raw_record_id
    assert attestation.scope.payload_sha256 == raw.payload_sha256
    assert attestation.scope.binding_id == raw.source.binding_id
    assert attestation.scope.environment_id == raw.source.environment_id
    assert attestation.scope.source_id == raw.source.source_id
    assert attestation.parser_config_reference == parsed.parser_config_reference
    assert attestation.semantic_rule == parsed.evidence.original_event_type_rule
    applied = AppliedApproval.model_validate(raw.source.source_config[APPROVAL_KEY])
    assert attestation.references == (
        applied.approval.approval_reference,
        applied.reference(),
    )


@pytest.mark.parametrize(
    "field", ["environment_id", "source_id", "client_id", "binding_id"]
)
def test_scope_mismatch(approved_raw, parse, field):
    raw = approved_raw[0]
    altered = raw.model_copy(
        update={"source": raw.source.model_copy(update={field: uuid4()})}
    )
    result = resolve_producer_attribution(parse(raw), altered)
    assert result.attestation is None
    assert result.diagnostic == "PRODUCER_APPROVAL_SCOPE_MISMATCH"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("raw_payload", b"other payload"),
        ("payload_sha256", "1" * 64),
        ("raw_record_id", None),
    ],
)
def test_wrong_raw_identity_or_digest(approved_raw, parse, field, value):
    raw = approved_raw[0]
    result = resolve_producer_attribution(
        parse(raw), raw.model_copy(update={field: uuid4() if value is None else value})
    )
    assert result.attestation is None
    assert result.diagnostic == "PRODUCER_APPROVAL_RAW_MISMATCH"


@pytest.mark.parametrize(
    "field", ["candidate", "implementation", "config_bytes", "semantic_rule"]
)
def test_parser_mismatch(approved_raw, parse, field):
    raw = approved_raw[0]
    record = parse(raw)
    changes = {
        "candidate": {"adapted": replace(record.adapted, producer_candidate="ansible")},
        "implementation": {
            "parser_reference": record.parser_reference.model_copy(
                update={"version": "2.0.0"}
            )
        },
        "config_bytes": {
            "parser_config_reference": record.parser_config_reference.model_copy(
                update={"sha256": "1" * 64}
            )
        },
        "semantic_rule": {
            "evidence": replace(record.evidence, original_event_type_rule="other.rule")
        },
    }[field]
    result = resolve_producer_attribution(replace(record, **changes), raw)
    assert result.attestation is None
    assert result.diagnostic == "PRODUCER_APPROVAL_PARSER_MISMATCH"


def test_missing_invalid_and_outside_approval(approved_raw, parse):
    raw = approved_raw[0]
    parsed = parse(raw)
    applied = AppliedApproval.model_validate(raw.source.source_config[APPROVAL_KEY])
    cases = [
        (
            raw.source.model_copy(update={"source_config": {}}),
            "PRODUCER_APPROVAL_MISSING",
        ),
        (
            raw.source.model_copy(update={"source_config": {APPROVAL_KEY: {}}}),
            "PRODUCER_APPROVAL_INVALID",
        ),
        (
            raw.source.model_copy(
                update={"received_at": applied.applied_at - timedelta(microseconds=1)}
            ),
            "PRODUCER_APPROVAL_OUTSIDE_WINDOW",
        ),
        (
            raw.source.model_copy(
                update={"authorized_at": applied.approval.valid_until}
            ),
            "PRODUCER_APPROVAL_OUTSIDE_WINDOW",
        ),
    ]
    for source, code in cases:
        result = resolve_producer_attribution(
            parsed, raw.model_copy(update={"source": source})
        )
        assert result.attestation is None and result.diagnostic == code


def test_external_metadata_cannot_grant_approval(tmp_path, parse, registry):
    message = {
        "contract_version": "1.0",
        "message_id": "untrusted-metadata",
        "external_source_id": "suricata-01",
        "content_type": "application/json",
        "payload_encoding": "base64",
        "payload": base64.b64encode(FLOW).decode(),
    }
    approval = next(VERIFY["replay_approvals"]()).model_dump(mode="json")
    with pytest.raises(IngestionError):
        validate_external_message(
            {**message, "source_config": {APPROVAL_KEY: approval}}
        )

    database = SQLiteDatabase(tmp_path / "worker.sqlite3")
    raw_repo, contexts = ARCHIVE["open_temporary_archive"](database.path)
    raw = archive_record(
        raw_repo,
        contexts,
        payload=json.dumps({**json.loads(FLOW), APPROVAL_KEY: approval}).encode(),
    )
    parsed = parse(raw)
    assert APPROVAL_KEY in parsed.data and raw.source.source_config == {}
    with mock_toolkit(FakeToolkit()) as toolkit:
        pipeline = NormalizationPipeline(
            registry,
            NormalizedStorageService(NormalizedEventRepository(database)),
            validator=ValidationService(toolkit),
        )
        claim = NormalizationStateRepository(database).claim(
            raw.raw_record_id, datetime.now(UTC), pipeline.snapshot_sha256
        )
        result = pipeline.process(raw, claim.identity)
    assert result.quality_decision == "READY"
    assert "PRODUCER_APPROVAL_MISSING" in result.diagnostics
    assert result.validation.build.mapping.preparation.producer_attestation is None
    assert result.validation.build.mapping.source_evidence.attribution_refs == ()


@pytest.mark.parametrize(
    ("change", "diagnostic"),
    [
        ("scope", "PRODUCER_APPROVAL_SCOPE_MISMATCH"),
        ("parser", "PRODUCER_APPROVAL_PARSER_MISMATCH"),
    ],
)
def test_pipeline_rejects_conflicting_archived_approval(
    registry, approved_raw, change, diagnostic
):
    raw = approved_raw[0]
    config = dict(raw.source.source_config)
    applied = AppliedApproval.model_validate(config[APPROVAL_KEY])
    updates = (
        {"binding_id": uuid4()}
        if change == "scope"
        else {
            "parser_config_reference": applied.approval.parser_config_reference.model_copy(
                update={"sha256": "f" * 64}
            ),
        }
    )
    approval = applied.approval.model_copy(update=updates)
    config[APPROVAL_KEY] = applied.model_copy(update={"approval": approval}).model_dump(
        mode="json"
    )
    raw = raw.model_copy(
        update={"source": raw.source.model_copy(update={"source_config": config})}
    )
    toolkit = Mock(spec=ToolkitAdapter)
    storage = Mock(spec=NormalizedStorageService)
    pipeline = NormalizationPipeline(
        registry, storage, validator=ValidationService(toolkit)
    )
    result = pipeline.process(
        raw, ProcessingIdentity("fixture-run", str(raw.raw_record_id))
    )
    assert (result.stage, result.outcome) == (Stage.BUILD_INPUT, Outcome.FAILED)
    assert result.diagnostics == (diagnostic,)
    assert result.validation is None and result.persistence is None
    toolkit.validate.assert_not_called()
    storage.persist.assert_not_called()


def test_update_preserves_snapshots_on_storage_retry_and_restart(tmp_path, registry):
    path = tmp_path / "worker.sqlite3"
    database = SQLiteDatabase(path)
    approval = next(VERIFY["replay_approvals"]())
    raw_repo, before_contexts = ARCHIVE["open_temporary_archive"](path)
    before = archive_record(raw_repo, before_contexts)
    with SourceRepository.transaction(database, write=True) as source_repo:
        assert apply_producer_approval(source_repo, approval)
        assert not apply_producer_approval(source_repo, approval)
        assert provision_sources(source_repo, load_config(CONFIG_PATH)).unchanged == 8
    service = SourceRegistryService(database)
    credential = service.issue_credential(approval.client_id)

    def authorized():
        return {
            "suricata-01": service.authorize_ingestion(
                credential.api_key, "suricata-01"
            )
        }

    original = archive_record(raw_repo, authorized(), offset=1)
    repository = NormalizedEventRepository(database)
    failing = Mock(spec=NormalizedStorageService)
    failing.persist.side_effect = NormalizedStorageUnavailable()
    state = NormalizationStateRepository(database)
    first_time = datetime.now(UTC)
    with mock_toolkit(FakeToolkit()) as toolkit:
        first_pipeline = NormalizationPipeline(
            registry, failing, validator=ValidationService(toolkit)
        )
        claim = state.claim(
            original.raw_record_id, first_time, first_pipeline.snapshot_sha256
        )
        worker = NormalizationWorker(
            Settings(_env_file=None), database, first_pipeline, clock=lambda: first_time
        )
        retry = worker._process(claim)
        worker._finish(claim, retry)
        assert retry.stage is Stage.PERSIST and retry.outcome is Outcome.RETRY
        first_mapping = retry.validation.build.mapping

        with SourceRepository.transaction(database, write=True) as source_repo:
            updated = approval.model_copy(
                update={"revision": 2, "approval_reference": "verification:replacement"}
            )
            assert apply_producer_approval(source_repo, updated)
            with pytest.raises(Conflict):
                apply_producer_approval(source_repo, approval)
        new = archive_record(raw_repo, authorized(), offset=2)
        assert (
            AppliedApproval.model_validate(
                new.source.source_config[APPROVAL_KEY]
            ).approval.revision
            == 2
        )

        second_time = first_time + timedelta(seconds=3)
        restarted = NormalizationPipeline(
            registry,
            NormalizedStorageService(repository),
            validator=ValidationService(toolkit),
        )
        restart_worker = NormalizationWorker(
            Settings(_env_file=None), database, restarted, clock=lambda: second_time
        )
        next_claim = state.claim(
            original.raw_record_id, second_time, restarted.snapshot_sha256
        )
        done = restart_worker._process(next_claim)
        restart_worker._finish(next_claim, done)
        assert next_claim.identity == claim.identity
        assert done.quality_decision == "READY"
        second_mapping = done.validation.build.mapping
        assert (
            first_mapping.preparation.producer_attestation
            == second_mapping.preparation.producer_attestation
        )
        assert (
            first_mapping.source_evidence.attribution_refs
            == second_mapping.source_evidence.attribution_refs
        )
        assert (
            first_mapping.preparation.input_sha256
            == second_mapping.preparation.input_sha256
        )
        assert state_for(raw_repo, original.raw_record_id).attempt_count == 2
        stored = done.persistence.event
        assert [
            ref.raw_record_id for ref in repository.list_raw_references(stored.event_id)
        ] == [original.raw_record_id]
        assert (
            restarted.process(original, next_claim.identity).persistence.event.event_id
            == stored.event_id
        )
        before_claim = state.claim(
            before.raw_record_id, second_time, restarted.snapshot_sha256
        )
        recognized = restarted.process(before, before_claim.identity)
        assert recognized.quality_decision == "READY"
        assert (
            recognized.validation.build.mapping.source_evidence.attribution_refs == ()
        )
    with raw_repo.read() as reader:
        assert reader.get_raw_record(before.raw_record_id) == before
        assert reader.get_raw_record(original.raw_record_id) == original


@pytest.mark.skipif(
    not TOOLKIT_EXECUTABLE.is_file(), reason="Pinned Toolkit artifact not provisioned"
)
def test_openssh_approval_does_not_supply_trusted_time(tmp_path, registry):
    database = SQLiteDatabase(tmp_path / "ssh.sqlite3")
    repo, contexts = ARCHIVE["open_temporary_archive"](
        database.path, approvals=VERIFY["replay_approvals"](("linux-auth-01",))
    )
    raw = archive_record(repo, contexts, "linux-auth-01")
    pipeline = NormalizationPipeline(
        registry,
        NormalizedStorageService(NormalizedEventRepository(database)),
    )
    claim = NormalizationStateRepository(database).claim(
        raw.raw_record_id, datetime.now(UTC), pipeline.snapshot_sha256
    )
    result = pipeline.process(raw, claim.identity)
    assert (result.stage, result.outcome) == (Stage.MAP, Outcome.FAILED)
    assert result.validation is None and result.persistence is None
    assert {"REQUIRED_TARGET_MISSING", "TRUSTED_SYSLOG_TIME_MISSING"} <= set(result.diagnostics)
    with repo.read() as reader:
        assert reader.get_raw_record(raw.raw_record_id) == raw


def test_operator_cli_dry_run_apply_and_scope_validation(tmp_path):
    path = tmp_path / "operator.sqlite3"
    ARCHIVE["open_temporary_archive"](path)
    approval = next(VERIFY["replay_approvals"]())
    path_to_approval = tmp_path / "approval.json"
    backup = tmp_path / "backup.sqlite3"
    database = SQLiteDatabase(path)

    def cli(*extra):
        return subprocess.run(
            [
                sys.executable,
                "-B",
                str(WORKSPACE_ROOT / "scripts/provision-sources.py"),
                "--expect-database",
                str(path),
                "--producer-approval",
                str(path_to_approval),
                *extra,
            ],
            cwd=WORKSPACE_ROOT,
            env={**os.environ, "SOC_SQLITE_PATH": str(path)},
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )

    path_to_approval.write_text(approval.model_dump_json(), encoding="utf-8")
    plan = cli("--dry-run")
    assert plan.returncode == 0 and "would_update=1" in plan.stdout
    with SourceRepository.transaction(database) as repo:
        before = repo.get_source(approval.source_id)
        binding = repo.get_binding(approval.binding_id)
    assert before.source_config == {}
    wrong_scope = approval.model_copy(update={"scope": "production_source"})
    path_to_approval.write_text(wrong_scope.model_dump_json(), encoding="utf-8")
    assert cli("--dry-run").returncode == 1
    path_to_approval.write_text(approval.model_dump_json(), encoding="utf-8")
    result = cli("--backup", str(backup))
    assert result.returncode == 0 and "updated=1" in result.stdout and backup.is_file()
    assert "would_update=0" in cli("--dry-run").stdout
    with SourceRepository.transaction(database) as repo:
        current = repo.get_source(approval.source_id)
        assert (
            current.source_id == before.source_id
            and repo.get_binding(approval.binding_id) == binding
        )
        assert (
            AppliedApproval.model_validate(current.source_config[APPROVAL_KEY]).approval
            == approval
        )
