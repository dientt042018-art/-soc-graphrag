"""Verify OCSF candidates with the pinned RussellMitchell archive and SOC mappings."""

import argparse
import json
import runpy
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from soc_graphrag.cdm_core.contracts import EventBuildStatus
from soc_graphrag.cdm_core.mapping_engine.toolkit_adapter import EventSnapshot
from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import SchemaValidationStatus
from soc_graphrag.cdm_core.resources import WORKSPACE_ROOT
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.normalization.event_builder import (
    EventBuilderService,
)
from soc_graphrag.modules.normalization.event_builder.models import EventBuildResult
from soc_graphrag.modules.normalization.mapping import MappingRegistry, MappingResult
from soc_graphrag.modules.normalized_storage import (
    NormalizedEventRepository,
    NormalizedStorageService,
    PersistenceStatus,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository

RUNTIME = runpy.run_path(str(WORKSPACE_ROOT / "scripts/verify-mapping-runtime.py"))
require = RUNTIME["require"]


def verify_candidates(
    sample: Path,
    archive: Path,
    database: Path,
    *,
    allow_draft: bool,
    allow_attribution: bool,
    validate: bool = False,
    persist: bool = False,
) -> dict:
    registry = MappingRegistry.from_directory(allow_draft=allow_draft)
    service = EventBuilderService(registry)
    fixtures, spans = RUNTIME["load_verified_archive"](sample, archive)
    statuses = defaultdict(Counter)
    issues = defaultdict(Counter)

    validator = None
    if validate or persist:
        from soc_graphrag.modules.normalization.validation import ValidationService

        validator = ValidationService()

    db = SQLiteDatabase(database)
    storage = (
        NormalizedStorageService(NormalizedEventRepository(db)) if persist else None
    )
    persistence_stats = defaultdict(Counter)

    gate_stats = defaultdict(lambda: defaultdict(Counter))
    gate_seconds = 0.0
    completed_gate_seconds = 0.0
    completed_cli_seconds = 0.0
    attempted = 0
    completed = 0

    def observe_validation(source: str, built: EventBuildResult) -> None:
        nonlocal gate_seconds, completed_gate_seconds, completed_cli_seconds
        nonlocal attempted, completed
        if validator is None:
            return

        candidate = built.candidate_event
        original = EventSnapshot.capture(candidate) if candidate is not None else None
        started = perf_counter()
        result = validator.validate(built)
        elapsed = perf_counter() - started
        gate_seconds += elapsed
        stats = gate_stats[source]
        stats["decision"][result.processing_status.value] += 1
        stats["schema_validation"][result.schema_validation_status.value] += 1
        stats["evidence_quality"][result.evidence_quality_status.value] += 1

        require(result.build is built, "Validation lost the upstream result")
        ready = result.processing_status.value == "READY"
        require(
            result.eligible_for_normalized_storage == ready
            and result.eligible_for_primary_knowledge_graph == ready,
            "Eligibility differs from current processing policy",
        )
        if storage is not None:
            saved = storage.persist(result)
            counts = persistence_stats[source]
            counts[saved.status.value] += 1
            if ready:
                decision = result.decision
                event = saved.event
                require(
                    saved.status is PersistenceStatus.STORED and event is not None,
                    "Expected a new normalized event",
                )
                retrieved = storage.get_event(event.event_id)
                require(
                    retrieved == event
                    and retrieved.payload_json.encode("utf-8")
                    == decision.toolkit_result.final.json_bytes
                    and retrieved.validation_report
                    == decision.toolkit_report_reference.report_json,
                    "Stored payload or report does not match validation",
                )
                refs = storage.list_raw_references(event.event_id)
                require(
                    tuple(json.loads(ref.reference_json) for ref in refs)
                    == decision.raw_refs
                    and [ref.ordinal for ref in refs] == list(range(len(refs))),
                    "Stored raw references differ from provenance",
                )
                with RawRepository(db).read() as reader:
                    for ref in refs:
                        raw = reader.get_raw_record(ref.raw_record_id)
                        require(
                            raw is not None
                            and sha256(raw.raw_payload).hexdigest()
                            == json.loads(ref.reference_json)["sha256"],
                            "Normalized event could not be traced to its original raw bytes",
                        )
                        counts["raw_refs_resolved"] += 1
                replay = storage.persist(result)
                require(
                    replay.status is PersistenceStatus.ALREADY_STORED
                    and replay.event == event,
                    "Replay changed or duplicated a normalized event",
                )
                counts["replay_already_stored"] += 1
            else:
                require(
                    saved.status is PersistenceStatus.SKIPPED,
                    "Ineligible event reached storage",
                )

        if built.event_build_status is not EventBuildStatus.BUILT:
            require(
                result.decision is None
                and result.processing_status.value == "HOLD"
                and result.schema_validation_status.value == "NOT_RUN",
                "Rejected build crossed the validation boundary",
            )
            stats["reasons"].update(i.code for i in built.event_build_issues)
            return

        attempted += 1
        decision = result.decision
        require(decision is not None, "BUILT candidate has no processing decision")
        toolkit = decision.toolkit_result
        stats["reasons"].update(decision.decision_reason_codes)
        stats["operational_errors"].update(e.code for e in toolkit.operational_errors)
        stats["toolkit_findings"].update(
            finding.code for finding in decision.toolkit_findings
        )

        require(
            decision.input.build is built.native
            and decision.input.classification is built.mapping.classification
            and decision.input.source is built.mapping.source_evidence
            and decision.processing_run_id == built.provenance.processing_run_id
            and decision.processing_unit_id == built.provenance.processing_unit_id
            and decision.environment_id == built.provenance.environment_id
            and decision.source_id == built.provenance.source_id
            and decision.raw_refs == built.provenance.raw_refs
            and decision.mapping_ref == built.provenance.mapping_ref
            and toolkit.schema_sha256 == built.mapping.schema_sha256
            and toolkit.original == toolkit.final == original
            and EventSnapshot.capture(built.candidate_event) == original,
            "Validation changed the payload or lost upstream provenance",
        )
        if result.schema_validation_status in {
            SchemaValidationStatus.VALID,
            SchemaValidationStatus.VALID_WITH_WARNINGS,
            SchemaValidationStatus.INVALID,
        }:
            report = decision.toolkit_report_reference
            execution = toolkit.validation.execution
            require(
                execution is not None
                and report is not None
                and report.correlation_id == toolkit.validation.correlation_id
                and original.sha256
                == decision.validation_payload_sha256
                == report.input_sha256
                and sha256(report.report_json).hexdigest() == report.sha256,
                "Completed validation lacks a matching CLI execution, report or payload digest",
            )
            completed += 1
            completed_gate_seconds += elapsed
            completed_cli_seconds += execution.elapsed_seconds

    def observe(source: str, mapped: MappingResult) -> None:
        built = service.build(mapped)
        statuses[source][built.event_build_status.value] += 1
        issues[source].update(issue.code for issue in built.event_build_issues)
        if built.event_build_status is not EventBuildStatus.BUILT:
            require(
                built.candidate_event is None and built.processing_status == "HOLD",
                "Rejected result exposed a candidate",
            )
            observe_validation(source, built)
            return

        event = built.candidate_event
        execution = mapped.execution
        ref = execution.mapping_ref
        provenance = built.provenance
        schema = registry.schema
        require(
            built.native.schema_validation_status == "NOT_RUN"
            and built.native.evidence_quality_status == "NOT_ASSESSED"
            and built.processing_status == "PENDING_VALIDATION"
            and built.mapping.source_evidence is mapped.source_evidence
            and built.mapping.preparation is mapped.preparation
            and mapped.schema_sha256 == schema.sha256
            and built.native.mapping_result is execution
            and provenance.mapping_ref == ref
            and provenance.raw_refs == execution.provenance.raw_refs
            and provenance.raw_refs is not execution.provenance.raw_refs
            and provenance.transform_revisions
            == execution.provenance.transform_revisions
            and provenance.processing_run_id == execution.provenance.processing_run_id
            and provenance.processing_unit_id == execution.provenance.processing_unit_id
            and event["class_uid"] == ref.class_uid
            and event["activity_id"] == ref.activity_id
            and event["type_uid"] == ref.type_uid
            and event["category_uid"]
            == schema.registry.get_class_by_uid(ref.class_uid)["category_uid"]
            and event["metadata"]["version"] == schema.version
            and {
                "source_evidence",
                "raw_refs",
                "rule_trace",
                "preparation",
                "mapping_ref",
            }.isdisjoint(event),
            "Candidate identifiers or provenance differ from the execution",
        )
        writes = {write.target_path: write.value for write in execution.staged_writes}
        if source == "suricata-01":
            require(
                event["cumulative_traffic"]
                == {
                    "bytes": writes["cumulative_traffic.bytes"],
                    "packets": writes["cumulative_traffic.packets"],
                }
                and event["connection_info"]["protocol_num"] in {6, 17, 58}
                and set(event["unmapped"]) == {"suricata_flow_id"},
                "Suricata traffic, protocol or unmapped shape differs",
            )
            if event["connection_info"]["protocol_num"] == 58:
                require(
                    "port" not in event["src_endpoint"]
                    and "port" not in event["dst_endpoint"],
                    "IPv6-ICMP candidate unexpectedly contains a port",
                )
        elif source == "ansible-01":
            require(
                event["device"]["hostname"] == writes["device.hostname"]
                and event["device"]["os"]["type_id"] == 200,
                "Ansible device fields differ",
            )
        elif source == "linux-auth-01":
            require(
                type(event["time"]) is int and event["time"] == writes["time"]
                and event["user"]["name"] == writes["user.name"]
                and event["src_endpoint"]["ip"] == writes["src_endpoint.ip"],
                "OpenSSH candidate changed participant fields or staged timestamp",
            )
        observe_validation(source, built)

    outcome = RUNTIME["verify_records"](
        fixtures,
        spans,
        database,
        allow_draft=allow_draft,
        allow_attribution=allow_attribution,
        registry=registry,
        observe_mapping=observe,
    )
    for source, row in outcome["sources"].items():
        row["candidate"] = dict(statuses[source])
        row["candidate_issues"] = dict(issues[source])
    require(
        outcome["unchanged_pending"] == 137,
        "Archive count differs from the verification pack",
    )
    require(
        {source: dict(row) for source, row in statuses.items()}
        == {
            "suricata-01": {"BUILT": 100},
            "linux-auth-01": {"BUILT": 29},
            "ansible-01": {"BUILT": 2, "REJECTED": 6},
        },
        "Unexpected candidate counts for recognized sources",
    )
    if validate or persist:
        for source, row in outcome["sources"].items():
            row["validation_gate"] = {
                key: dict(counts) for key, counts in gate_stats[source].items()
            }
        outcome["validation_summary"] = {
            "status": (
                "NOT_EXERCISED"
                if attempted == 0
                else "COMPLETED"
                if completed == attempted
                else "INCOMPLETE"
            ),
            "observed_build_results": sum(
                sum(counts["decision"].values()) for counts in gate_stats.values()
            ),
            "candidate_validation_attempts": attempted,
            "candidate_validation_completed": completed,
            "gate_elapsed_seconds": round(gate_seconds, 6),
            "completed_candidate_gate_seconds": round(completed_gate_seconds, 6),
            "completed_candidate_cli_seconds": round(completed_cli_seconds, 6),
            "completed_candidates_per_gate_second": (
                round(completed / completed_gate_seconds, 3)
                if completed_gate_seconds
                else None
            ),
            # Gate timing includes rejected builds and evidence/decision work.
            "observed_results_per_second": (
                round(
                    sum(sum(c["decision"].values()) for c in gate_stats.values())
                    / gate_seconds,
                    3,
                )
                if gate_seconds
                else None
            ),
        }
    if persist:
        for source, row in outcome["sources"].items():
            row["normalized_persistence"] = dict(persistence_stats[source])
        with db.read_only() as connection:
            stored = connection.execute(
                "SELECT count(*) FROM normalized_events"
            ).fetchone()[0]
            linked = connection.execute(
                "SELECT count(*) FROM normalized_event_raw_refs"
            ).fetchone()[0]
            require(
                not connection.execute("PRAGMA foreign_key_check").fetchall(),
                "Invalid foreign keys",
            )
        require(
            stored == sum(counts["decision"]["READY"] for counts in gate_stats.values())
            and linked
            == sum(
                counts["raw_refs_resolved"] for counts in persistence_stats.values()
            ),
            "Unexpected normalized row count after replay",
        )
        outcome["persistence_summary"] = {
            "stored_events": stored,
            "raw_references": linked,
        }
    return outcome


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--sample", type=Path, required=True)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--allow-draft", action="store_true")
    cli.add_argument("--allow-archive-attribution", action="store_true")
    cli.add_argument("--validate", action="store_true", help="Exercise INT.07E")
    cli.add_argument(
        "--persist", action="store_true", help="Exercise INT.07E and INT.07F"
    )
    args = cli.parse_args()
    with TemporaryDirectory(prefix="soc-event-builder-") as directory:
        checked = verify_candidates(
            args.sample,
            args.archive,
            Path(directory) / "candidates.sqlite3",
            allow_draft=args.allow_draft,
            allow_attribution=args.allow_archive_attribution,
            validate=args.validate,
            persist=args.persist,
        )
    print(
        json.dumps(
            {
                "evidence_policy": RUNTIME["POLICY"]
                if args.allow_archive_attribution
                else None,
                **checked,
            },
            indent=2,
        )
    )

    if args.validate or args.persist:
        status = checked["validation_summary"]["status"]
        if status == "INCOMPLETE" or (
            status == "NOT_EXERCISED"
            and args.allow_draft
            and args.allow_archive_attribution
        ):
            raise SystemExit(2)


if __name__ == "__main__":
    main()
