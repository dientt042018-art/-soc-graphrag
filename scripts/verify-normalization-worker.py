"""Run the normalization worker with local RussellMitchell evaluation artifacts."""

import argparse
import json
import runpy
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep

from soc_graphrag.cdm_core.resources import RESOURCE_ROOT, WORKSPACE_ROOT
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.normalization.mapping import MappingRegistry
from soc_graphrag.modules.normalization.mapping_input.attribution import (
    APPROVAL_KEY,
    AppliedApproval,
    ApprovedSourceConfiguration,
)
from soc_graphrag.modules.normalization.models import NormalizationEvidence
from soc_graphrag.modules.normalization.parsers import ParserConfigRegistry
from soc_graphrag.modules.normalization.parsers.models import ParserReference
from soc_graphrag.modules.normalization.pipeline import NormalizationPipeline
from soc_graphrag.modules.normalized_storage import (
    NormalizedEventRepository,
    NormalizedStorageService,
)
from soc_graphrag.modules.source_registry.provisioning import load_config
from soc_graphrag.worker.normalization_worker import NormalizationWorker

RUNTIME = runpy.run_path(str(WORKSPACE_ROOT / "scripts/verify-mapping-runtime.py"))
ARCHIVE = RUNTIME["ARCHIVE"]
require = RUNTIME["require"]


def verify_graph_handoff(storage, environment_id, expected):
    def collect(source_id=None):
        items = []
        cursor = None
        pages = 0
        while True:
            page = storage.read_graph_events(
                environment_id, source_id=source_id, limit=17, after_event_id=cursor
            )
            pages += 1
            items.extend(page.items)
            if page.next_after_event_id is None:
                break
            require(
                cursor is None or page.next_after_event_id > cursor,
                "Graph handoff cursor did not advance",
            )
            cursor = page.next_after_event_id
        scoped_ids = sorted(
            event_id
            for event_id, (event, _) in expected.items()
            if source_id is None or event.source_id == source_id
        )
        require(
            [item.event.event_id for item in items] == scoped_ids,
            "Graph handoff omitted, duplicated, or included an out-of-scope event",
        )
        require(
            all(
                (item.event, item.raw_references) == expected[item.event.event_id]
                for item in items
            ),
            "Graph handoff changed the persisted event or raw references",
        )
        return {"events": len(items), "pages": pages}

    summary = collect()
    sources = {event.source_id for event, _ in expected.values()}
    summary["sources"] = {str(source): collect(source) for source in sorted(sources)}
    return summary


def replay_approvals(sources=("suricata-01", "ansible-01")):
    """Generate an explicit approval for each selected binding in verifier SQLite."""
    config = load_config(WORKSPACE_ROOT / "resources/source_registry/development.json")
    parsers = ParserConfigRegistry.from_directory(RESOURCE_ROOT / "parser_configs")
    bindings = {binding.external_source_id: binding for binding in config.bindings}
    channels = {
        "suricata-01": ("suricata", "eve_json", "suricata.eve.flow", "suricata.flow"),
        "ansible-01": (
            "ansible",
            "gathered_facts_json",
            "ansible.facts.host",
            "ansible.host-facts",
        ),
        "linux-auth-01": (
            "openssh",
            "syslog_text",
            "openssh.auth.accepted",
            "openssh.accepted.password",
        ),
    }
    now = datetime.now(UTC)
    for external_id in sources:
        producer, channel, config_id, rule = channels[external_id]
        binding = bindings[external_id]
        config_entry = parsers.get(config_id)
        family = config_entry.config.family
        yield ApprovedSourceConfiguration(
            policy_id=f"verification.{producer}",
            revision=1,
            producer_type=producer,
            source_channel=channel,
            environment_id=binding.environment_id,
            source_id=binding.source_id,
            client_id=binding.client_id,
            binding_id=binding.binding_id,
            parser_reference=ParserReference(
                family=family,
                implementation_id=f"{family}.generic",
                version="1.0.0",
            ),
            parser_config_reference=config_entry.reference,
            semantic_rule=rule,
            approval_reference=f"verification:fix-attr01/{external_id}",
            trust_basis="operator_approved_client_binding",
            scope="development_replay",
            valid_from=now,
            valid_until=now + timedelta(hours=1),
        )


def verify(
    sample: Path,
    archive: Path,
    database_path: Path,
    *,
    attribution: bool,
    runtime_approval: bool = False,
    graph_handoff: bool = False,
) -> dict:
    fixtures, spans = RUNTIME["load_verified_archive"](sample, archive)
    approvals = tuple(replay_approvals()) if runtime_approval else ()
    raw_repo, contexts = ARCHIVE["open_temporary_archive"](
        database_path, approvals=approvals
    )
    raw_ids = ARCHIVE["archive"](raw_repo, fixtures[:-1], contexts)
    # All archive evidence is opt-in and bound to these stored raw IDs.
    raw_spans = dict(zip(raw_ids, spans[:-1], strict=True))

    def evidence(parsed):
        span = raw_spans.get(parsed.raw_record_id)
        if span is None:
            # Match the late record even if the worker reads it immediately after commit.
            if (
                parsed.raw_record.message_id
                != f"source-adapter-verification-{len(fixtures) - 1}"
            ):
                return None
            span = spans[-1]
        return NormalizationEvidence(
            producer=RUNTIME["scoped_attestation"](parsed, span)
        )

    database = SQLiteDatabase(database_path)
    repository = NormalizedEventRepository(database)
    storage = NormalizedStorageService(repository)
    registry = MappingRegistry.from_directory(allow_draft=True)
    pipeline = NormalizationPipeline(
        registry,
        storage,
        evidence_provider=evidence if attribution else None,
    )
    worker = NormalizationWorker(Settings(_env_file=None), database, pipeline)
    stop = Event()
    terminal = ("COMPLETED", "FAILED")

    def wait_for(minimum, *, raw_id=None):
        deadline = monotonic() + 300
        while monotonic() < deadline:
            if future.done():
                future.result()
                raise RuntimeError("Normalization worker exited before draining")
            with database.read_only() as connection:
                if raw_id is None:
                    count = connection.execute(
                        "SELECT count(*) FROM raw_processing_state WHERE status IN (?, ?)",
                        terminal,
                    ).fetchone()[0]
                else:
                    count = connection.execute(
                        "SELECT count(*) FROM raw_processing_state WHERE raw_record_id = ? AND status IN (?, ?)",
                        (str(raw_id), *terminal),
                    ).fetchone()[0]
            if count >= minimum:
                return
            sleep(0.05)
        raise TimeoutError("Timed out waiting for normalization")

    started = monotonic()
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(worker.run, stop)
        try:
            wait_for(1)
            (late_id,) = ARCHIVE["archive"](
                raw_repo, fixtures[-1:], contexts, start_offset=len(fixtures) - 1
            )
            raw_ids.append(late_id)
            wait_for(1, raw_id=late_id)
            wait_for(len(raw_ids))
        finally:
            stop.set()
        future.result()
    elapsed = monotonic() - started

    rows = defaultdict(Counter)
    normalized_ids = set()
    approval_references = set()
    graph_eligible = {}
    for ordinal, (fixture, raw_id, record) in enumerate(
        zip(fixtures, raw_ids, ARCHIVE["read_snapshot"](raw_repo, raw_ids), strict=True)
    ):
        raw, state, receipts = record
        require(
            raw.raw_payload == fixture.raw
            and raw.payload_size_bytes == len(fixture.raw),
            "Raw payload changed",
        )
        require(
            len(receipts) == 1
            and receipts[0].raw_record_id == raw_id
            and receipts[0].coordinates.offset == ordinal,
            "Raw receipt changed",
        )
        require(
            state.attempt_count == 1 and state.processing_unit_id == str(raw_id),
            "Unexpected retry or processing identity",
        )
        rows[fixture.source][state.status] += 1
        rows[fixture.source][state.quality_decision] += 1
        if state.normalized_event_id is not None:
            event = repository.get_event(state.normalized_event_id)
            refs = repository.list_raw_references(event.event_id)
            require(
                len(refs) == 1
                and refs[0].raw_record_id == raw_id
                and event.processing_run_id == state.processing_run_id
                and event.processing_unit_id == state.processing_unit_id,
                "Event identity or lineage differs from worker state",
            )
            normalized_ids.add(event.event_id)
            if graph_handoff and event.graph_eligible:
                graph_eligible[event.event_id] = (event, refs)
        if runtime_approval and fixture.source != "linux-auth-01":
            applied = AppliedApproval.model_validate(
                raw.source.source_config[APPROVAL_KEY]
            )
            require(
                applied.approval.source_id == event.source_id
                and applied.approval.binding_id == raw.source.binding_id
                and applied.approval.client_id == raw.source.client_id
                and applied.effective_from
                <= raw.source.received_at
                < applied.approval.valid_until
                and event.validation_status in {"VALID", "VALID_WITH_WARNINGS"},
                "Runtime event lacks the applied approval snapshot or Toolkit validation",
            )
            approval_references.add(applied.reference())

    before = ARCHIVE["read_snapshot"](raw_repo, raw_ids)
    worker.run(stop)
    require(
        ARCHIVE["read_snapshot"](raw_repo, raw_ids) == before,
        "Restart changed terminal state",
    )
    with database.read_only() as connection:
        count = connection.execute("SELECT count(*) FROM normalized_events").fetchone()[
            0
        ]
        require(count == len(normalized_ids), "Duplicate normalized events")
    if runtime_approval:
        require(
            bool(rows["suricata-01"]["READY"])
            and bool(rows["ansible-01"]["READY"])
            and rows["linux-auth-01"]["READY"] == 29
            and len(approval_references) == len(approvals),
            "Expected real READY events scoped to both approved bindings",
        )
    summary = {
        "archive_attribution": attribution,
        "runtime_approval": runtime_approval,
        "approval_references": sorted(approval_references),
        "sources": dict(rows),
        "normalized_events": count,
        "raw_records": len(raw_ids),
        "late_record_processed": True,
        "elapsed_seconds": round(elapsed, 3),
        "raw_records_per_second": round(len(raw_ids) / elapsed, 3),
    }
    if graph_handoff:
        environment_id = next(iter(contexts.values())).environment_id
        summary["graph_handoff"] = verify_graph_handoff(
            storage, environment_id, graph_eligible
        )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--allow-draft", action="store_true", required=True)
    evidence = parser.add_mutually_exclusive_group()
    evidence.add_argument("--allow-archive-attribution", action="store_true")
    evidence.add_argument("--use-runtime-approval", action="store_true")
    parser.add_argument("--verify-graph-handoff", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="soc-normalization-worker-") as directory:
        outcome = verify(
            args.sample,
            args.archive,
            Path(directory) / "worker.sqlite3",
            attribution=args.allow_archive_attribution,
            runtime_approval=args.use_runtime_approval,
            graph_handoff=args.verify_graph_handoff,
        )
    print(json.dumps(outcome, indent=2), flush=True)


if __name__ == "__main__":
    main()
