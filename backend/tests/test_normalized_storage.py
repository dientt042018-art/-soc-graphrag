import json
import runpy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from shutil import copyfile
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from cdm_core.test_toolkit_adapter import FakeToolkit, mock_toolkit
from test_mapping_input_builder import FLOW
from test_raw_persistence import migrate, persist, provision, snapshot

from soc_graphrag.cdm_core.mapping_engine.processing_decision import ProcessingStatus
from soc_graphrag.cdm_core.resources import WORKSPACE_ROOT
from soc_graphrag.infrastructure.migrations import MIGRATIONS_DIR
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.event_builder import EventBuilderService
from soc_graphrag.modules.normalization.mapping import MappingRegistry, MappingService
from soc_graphrag.modules.normalization.mapping_input import (
    BuildContext,
    MappingInputBuilder,
)
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
)
from soc_graphrag.modules.normalization.source_adapter import SourceAdapterService
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry
from soc_graphrag.modules.normalization.validation import ValidationService
from soc_graphrag.modules.normalized_storage import (
    NormalizedEventRepository,
    NormalizedIdentityConflict,
    NormalizedIntegrityError,
    NormalizedStorageService,
    NormalizedStorageUnavailable,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService

ARCHIVE = runpy.run_path(str(WORKSPACE_ROOT / "scripts/verify-source-adapter.py"))
TABLES = ("normalized_events", "normalized_event_raw_refs")


@pytest.fixture(scope="module")
def registry():
    return MappingRegistry.from_directory(allow_draft=True)


@pytest.fixture
def prepared(tmp_path, registry):
    path = tmp_path / "scope.sqlite3"
    archive, contexts = ARCHIVE["open_temporary_archive"](path)
    fixture = ARCHIVE["FixtureRecord"](
        "suricata-01", "application/json", "flow", FLOW
    )
    ids = ARCHIVE["archive"](archive, [fixture, fixture], contexts)
    resources = WORKSPACE_ROOT / "resources"
    parser = ParserService(
        ParserRegistry.defaults(),
        ParserConfigRegistry.from_directory(resources / "parser_configs"),
    )
    decoder = PayloadDecoder()
    adapter = SourceAdapterService(
        ProfileRegistry.from_directory(resources / "source_profiles")
    )
    builder = MappingInputBuilder()
    mapping = MappingService(registry)
    event_builder = EventBuilderService(registry)

    def validate(ordinal=0, unit="unit-1", run="run-1"):
        with archive.read() as reader:
            raw = reader.get_raw_record(ids[ordinal])
        parsed = parser.parse(adapter.adapt(decoder.decode(raw)))
        built = builder.build(
            parsed,
            BuildContext(
                processing_run_id=run,
                processing_unit_id=unit,
            ),
        )
        candidate = event_builder.build(mapping.map(built))
        with mock_toolkit(FakeToolkit()) as toolkit:
            result = ValidationService(toolkit).validate(candidate)
        assert result.processing_status is ProcessingStatus.READY
        return result

    database = SQLiteDatabase(path)
    return (
        database,
        NormalizedStorageService(NormalizedEventRepository(database)),
        validate,
    )


def test_ready_preserves_validated_bytes_report_and_lineage(prepared):
    database, service, validate = prepared
    result = validate()
    stored = service.persist(result)
    decision = result.decision
    event = stored.event
    assert stored.status == "STORED"
    assert stored.processing_status == "READY"
    assert event.event_id.version == 5
    assert service.get_event(event.event_id) == event
    assert (
        event.payload_json.encode("utf-8") == decision.toolkit_result.final.json_bytes
    )
    assert event.payload_sha256 == decision.validation_payload_sha256
    assert event.validation_report == decision.toolkit_report_reference.report_json
    assert event.validation_report_sha256 == decision.toolkit_report_reference.sha256
    assert (
        event.validation_correlation_id
        == decision.toolkit_report_reference.correlation_id
    )
    assert event.validation_status == decision.schema_validation_status
    assert event.mapping_ref == decision.mapping_ref
    assert event.graph_eligible is decision.eligible_for_primary_knowledge_graph
    assert event.evidence_policy_id == decision.evidence_quality.policy_id
    assert (event.processing_run_id, event.processing_unit_id) == ("run-1", "unit-1")
    assert event.transform_revisions == decision.provenance.transform_revisions
    assert event.class_uid == 4001
    assert event.event_time == json.loads(event.payload_json)["time"]
    (ref,) = service.list_raw_references(event.event_id)
    assert ref.ordinal == 0 and json.loads(ref.reference_json) == decision.raw_refs[0]
    with RawRepository(database).read() as reader:
        assert reader.get_raw_record(ref.raw_record_id).raw_payload == FLOW
        assert reader.get_processing_state(ref.raw_record_id).status == "PENDING"
    with database.read_only() as db:
        row = db.execute(
            "SELECT typeof(payload_json), typeof(validation_report) FROM normalized_events"
        ).fetchone()
        assert row == ("text", "blob")


@pytest.mark.parametrize("status", [ProcessingStatus.HOLD, ProcessingStatus.RETRY])
def test_ineligible_is_skipped(prepared, status):
    database, service, validate = prepared
    ready = validate()
    result = service.persist(
        replace(ready, decision=replace(ready.decision, processing_status=status))
    )
    assert (result.status, result.processing_status, result.event) == (
        "SKIPPED",
        status,
        None,
    )
    assert snapshot(database, TABLES) == {name: [] for name in TABLES}


def _with_refs(ready, refs):
    decision = ready.decision
    provenance = replace(decision.provenance, raw_refs=refs)
    toolkit = replace(decision.toolkit_result, provenance=provenance)
    built = replace(
        ready.build, native=replace(ready.build.native, provenance=provenance)
    )
    return replace(
        ready,
        build=built,
        decision=replace(decision, input=replace(decision.input, toolkit=toolkit)),
    )


@pytest.mark.parametrize("case", ["missing", "scope", "digest"])
def test_raw_references_fail_integrity(prepared, case):
    database, service, validate = prepared
    ready = validate()
    (ref,) = ready.decision.raw_refs
    if case == "scope":
        # The reference claims the expected scope, but the raw row belongs to another source.
        _, _, other_scope = provision(database)
        other = persist(RawRepository(database), other_scope, raw=FLOW, offset=90)
        changed = {**ref, "raw_record_id": str(other.receipt.raw_record_id)}
    elif case == "missing":
        changed = {**ref, "raw_record_id": str(uuid4())}
    else:
        changed = {**ref, "sha256": "a" * 64}
    with pytest.raises(
        NormalizedIntegrityError,
        match={"missing": "does not exist", "scope": "scope", "digest": "digest"}[case],
    ):
        service.persist(_with_refs(ready, (changed,)))
    assert snapshot(database, TABLES) == {name: [] for name in TABLES}


@pytest.mark.parametrize("field", ["report_sha", "report_input", "payload_sha"])
def test_rejects_inconsistent_validation_digests(prepared, field):
    database, service, validate = prepared
    ready = validate()
    toolkit = ready.decision.toolkit_result
    validation = toolkit.validation
    if field == "payload_sha":
        validation = replace(validation, payload_sha256="0" * 64)
    else:
        name = "sha256" if field == "report_sha" else "input_sha256"
        validation = replace(
            validation,
            report_reference=replace(validation.report_reference, **{name: "0" * 64}),
        )
    tampered_input = replace(
        ready.decision.input, toolkit=replace(toolkit, validation=validation)
    )
    with pytest.raises(NormalizedIntegrityError, match="integrity"):
        service.persist(
            replace(ready, decision=replace(ready.decision, input=tampered_input))
        )
    assert snapshot(database, TABLES) == {name: [] for name in TABLES}


def test_identity_replay_and_distinct_units(prepared):
    database, service, validate = prepared
    original = service.persist(validate())
    reread = validate()
    assert (
        reread.decision.toolkit_report_reference.correlation_id
        != original.event.validation_correlation_id
    )
    replay = service.persist(reread)
    assert replay.status == "ALREADY_STORED" and replay.event == original.event
    different_unit = service.persist(validate(unit="unit-2")).event
    different_run = service.persist(validate(run="run-2")).event
    assert (
        different_unit.payload_sha256
        == different_run.payload_sha256
        == original.event.payload_sha256
    )
    assert (
        len({original.event.event_id, different_unit.event_id, different_run.event_id})
        == 3
    )
    before = snapshot(database, TABLES)
    with pytest.raises(NormalizedIdentityConflict):
        service.persist(validate(ordinal=1))
    assert snapshot(database, TABLES) == before


def test_graph_handoff_paginates_fixed_set_and_preserves_payload_and_provenance(
    prepared,
):
    database, service, validate = prepared
    first = validate()
    second_ref = validate(ordinal=1).decision.raw_refs[0]
    raw_refs = (second_ref, *first.decision.raw_refs)
    with_two_refs = service.persist(_with_refs(first, raw_refs)).event
    events = [
        with_two_refs,
        *(service.persist(validate(unit=f"handoff-{i}")).event for i in range(5)),
    ]
    expected = sorted(events, key=lambda event: event.event_id)
    tables = (*TABLES, "raw_records", "raw_processing_state", "raw_delivery_receipts")
    before = snapshot(database, tables)
    seen = []
    cursor = None
    for size in (2, 2, 2):
        page = service.read_graph_events(
            with_two_refs.environment_id, limit=size, after_event_id=cursor
        )
        assert len(page.items) == size
        seen.extend(page.items)
        cursor = page.next_after_event_id
        if len(seen) < len(events):
            assert cursor == seen[-1].event.event_id
    assert cursor is None
    assert [item.event for item in seen] == expected
    assert len({item.event.event_id for item in seen}) == len(events)
    assert len({item.event.event_time for item in seen}) == 1
    for item in seen:
        event = item.event
        assert (
            sha256(event.payload_json.encode("utf-8")).hexdigest()
            == event.payload_sha256
        )
        assert item.raw_references == service.list_raw_references(event.event_id)
    two_ref_item = next(item for item in seen if item.event == with_two_refs)
    assert tuple(ref.ordinal for ref in two_ref_item.raw_references) == (0, 1)
    assert (
        tuple(json.loads(ref.reference_json) for ref in two_ref_item.raw_references)
        == raw_refs
    )
    assert snapshot(database, tables) == before


def test_graph_handoff_filters_environment_source_and_eligibility(prepared):
    database, service, validate = prepared
    origin = service.persist(validate()).event
    first_ref = service.list_raw_references(origin.event_id)[0]
    archive = RawRepository(database)
    with archive.read() as reader:
        original_raw = reader.get_raw_record(first_ref.raw_record_id)
    with SourceRepository.transaction(database, write=True) as registry:
        other_source = registry.create_source(
            environment_id=origin.environment_id,
            metadata=SourceMetadata(name="Other source"),
        )
        registry.create_binding(
            environment_id=origin.environment_id,
            client_id=original_raw.source.client_id,
            source_id=other_source.source_id,
            external_source_id="handoff-other",
        )
    registry_service = SourceRegistryService(database)
    credential = registry_service.issue_credential(original_raw.source.client_id)
    same_env = registry_service.authorize_ingestion(credential.api_key, "handoff-other")
    _, _, other_env = provision(database)
    repository = NormalizedEventRepository(database)

    def store_fixture(context, offset, *, eligible):
        raw_id = persist(
            archive, context, raw=FLOW, offset=offset, message_id=f"handoff-{offset}"
        ).receipt.raw_record_id
        ref = {
            **json.loads(first_ref.reference_json),
            "raw_record_id": str(raw_id),
            "environment_id": str(context.environment_id),
            "source_id": str(context.source_id),
        }
        event = replace(
            origin,
            event_id=uuid5(NAMESPACE_URL, str(raw_id)),
            processing_unit_id=f"scope-{offset}",
            environment_id=context.environment_id,
            source_id=context.source_id,
            graph_eligible=eligible,
        )
        repository.store(
            event,
            (replace(first_ref, raw_record_id=raw_id, reference_json=json.dumps(ref)),),
        )
        return event

    neighbor = store_fixture(same_env, 10, eligible=True)
    excluded = store_fixture(same_env, 11, eligible=False)
    foreign = store_fixture(other_env, 12, eligible=True)
    assert service.get_event(excluded.event_id) == excluded
    assert {
        item.event.event_id: item.event
        for item in service.read_graph_events(origin.environment_id).items
    } == {origin.event_id: origin, neighbor.event_id: neighbor}
    (item,) = service.read_graph_events(
        origin.environment_id, source_id=origin.source_id
    ).items
    assert item.event == origin
    (item,) = service.read_graph_events(foreign.environment_id).items
    assert item.event == foreign
    assert (
        service.read_graph_events(
            origin.environment_id, source_id=foreign.source_id
        ).items
        == ()
    )


def test_graph_handoff_empty_and_uncommitted_eligibility(prepared):
    database, service, validate = prepared
    assert service.read_graph_events(uuid4()).items == ()
    event = service.persist(validate()).event
    assert (
        service.read_graph_events(
            event.environment_id, after_event_id=event.event_id
        ).next_after_event_id
        is None
    )
    with database.connect(immediate=True) as connection:
        connection.execute("UPDATE normalized_events SET graph_eligible = 0")
    with database.connect(immediate=True) as connection:
        connection.execute("UPDATE normalized_events SET graph_eligible = 1")
        empty = service.read_graph_events(event.environment_id)
        assert empty.items == () and empty.next_after_event_id is None
    assert service.read_graph_events(event.environment_id).items[0].event == event


@pytest.mark.parametrize("limit", [0, 101, True])
def test_graph_handoff_validates_limits(prepared, limit):
    _, service, _ = prepared
    with pytest.raises(ValueError, match="limit"):
        service.read_graph_events(uuid4(), limit=limit)


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        ("UPDATE normalized_events SET payload_sha256 = printf('%064d', 0)", "digest"),
        (
            "UPDATE normalized_events SET validation_report_sha256 = printf('%064d', 0)",
            "digest",
        ),
        ("UPDATE normalized_event_raw_refs SET ordinal = 2", "incomplete"),
        (
            "UPDATE normalized_event_raw_refs SET raw_ref_json = json_remove(raw_ref_json, '$.source_id')",
            "metadata",
        ),
    ],
)
def test_graph_handoff_fails_closed_on_corrupt_stored_data(
    prepared, statement, message
):
    database, service, validate = prepared
    event = service.persist(validate()).event
    with database.connect(immediate=True) as connection:
        connection.execute(statement)
    with pytest.raises(NormalizedIntegrityError, match=message):
        service.read_graph_events(event.environment_id)


def test_preserves_snapshot_representation_and_detects_payload_conflict(prepared):
    database, service, validate = prepared
    ready = validate()
    toolkit = ready.decision.toolkit_result
    # The accepted snapshot can have representation differences such as JSON whitespace.
    final = replace(toolkit.final, json_bytes=b" " + toolkit.final.json_bytes + b"\n")
    digest = sha256(final.json_bytes).hexdigest()
    validation = replace(
        toolkit.validation,
        payload_sha256=digest,
        report_reference=replace(
            toolkit.validation.report_reference, input_sha256=digest
        ),
    )
    alternate = replace(toolkit, final=final, validation=validation)
    fresh = replace(
        ready,
        decision=replace(
            ready.decision, input=replace(ready.decision.input, toolkit=alternate)
        ),
    )
    stored = service.persist(fresh)
    assert (
        service.get_event(stored.event.event_id).payload_json.encode("utf-8")
        == final.json_bytes
    )
    with pytest.raises(NormalizedIdentityConflict):
        service.persist(ready)
    assert len(snapshot(database, TABLES)["normalized_events"]) == 1


def test_concurrent_replay_has_one_commit(prepared):
    _, service, validate = prepared
    result = validate()
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(service.persist, (result, result)))
    assert {outcome.status for outcome in outcomes} == {"STORED", "ALREADY_STORED"}
    assert outcomes[0].event == outcomes[1].event


def test_rolls_back_on_second_reference_write_failure(prepared):
    database, service, validate = prepared
    ready = validate()
    (other_ref,) = validate(ordinal=1).decision.raw_refs
    with database.connect(immediate=True) as connection:
        connection.execute("""
            CREATE TRIGGER fail_second_ref BEFORE INSERT ON normalized_event_raw_refs
            WHEN NEW.ordinal = 1 BEGIN SELECT RAISE(ABORT, 'test rollback'); END
        """)
    two_refs = _with_refs(ready, (*ready.decision.raw_refs, other_ref))
    with pytest.raises(NormalizedStorageUnavailable):
        service.persist(two_refs)
    assert two_refs.processing_status == "READY"
    assert snapshot(database, TABLES) == {name: [] for name in TABLES}
    with database.connect(immediate=True) as connection:
        connection.execute("DROP TRIGGER fail_second_ref")
    saved = service.persist(two_refs).event
    assert (
        tuple(
            json.loads(row.reference_json)
            for row in service.list_raw_references(saved.event_id)
        )
        == two_refs.decision.raw_refs
    )


def test_upgrade_from_0002_preserves_raw_and_history(tmp_path):
    database = SQLiteDatabase(tmp_path / "v2.sqlite3")
    old = tmp_path / "old"
    old.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql"))[:2]:
        copyfile(path, old / path.name)
    assert migrate(database, old) == (1, 2)
    _, _, source = provision(database)
    persist(RawRepository(database), source)
    tables = (
        "raw_records",
        "raw_delivery_receipts",
        "raw_processing_state",
        "schema_migrations",
    )
    before = snapshot(database, tables)
    v3 = tmp_path / "v3"
    v3.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql"))[:3]:
        copyfile(path, v3 / path.name)
    assert migrate(database, v3) == (3,)
    after = snapshot(database, tables)
    assert after["schema_migrations"].pop()[0] == 3
    assert after == before
    assert migrate(database, v3) == ()
