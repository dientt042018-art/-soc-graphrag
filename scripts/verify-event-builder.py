"""Verify OCSF candidates with the pinned RussellMitchell archive and SOC mappings."""

import argparse
import json
import runpy
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.contracts import EventBuildStatus
from soc_graphrag.cdm_core.resources import WORKSPACE_ROOT
from soc_graphrag.modules.normalization.event_builder import EventBuilderService
from soc_graphrag.modules.normalization.mapping import MappingRegistry, MappingResult

RUNTIME = runpy.run_path(str(WORKSPACE_ROOT / "scripts/verify-mapping-runtime.py"))
require = RUNTIME["require"]


def verify_candidates(
    sample: Path,
    archive: Path,
    database: Path,
    *,
    allow_draft: bool,
    allow_attribution: bool,
) -> dict:
    registry = MappingRegistry.from_directory(allow_draft=allow_draft)
    service = EventBuilderService(registry)
    fixtures, spans = RUNTIME["load_verified_archive"](sample, archive)
    statuses = defaultdict(Counter)
    issues = defaultdict(Counter)

    def observe(source: str, mapped: MappingResult) -> None:
        built = service.build(mapped)
        statuses[source][built.event_build_status.value] += 1
        issues[source].update(issue.code for issue in built.event_build_issues)
        if built.event_build_status is not EventBuildStatus.BUILT:
            require(
                built.candidate_event is None and built.processing_status == "HOLD",
                "Rejected result exposed a candidate",
            )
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
                and event["device"]["os"]["type_id"] == 200
                and mapped.preparation.aliases,
                "Ansible device or alias lineage differs",
            )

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
        not statuses["linux-auth-01"]["BUILT"],
        "Unverified OpenSSH produced a candidate",
    )
    if not allow_attribution:
        require(
            all(not status["BUILT"] for status in statuses.values()),
            "Unattributed input produced a candidate",
        )
    return outcome


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--sample", type=Path, required=True)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--allow-draft", action="store_true")
    cli.add_argument("--allow-archive-attribution", action="store_true")
    args = cli.parse_args()
    with TemporaryDirectory(prefix="soc-event-builder-") as directory:
        checked = verify_candidates(
            args.sample,
            args.archive,
            Path(directory) / "candidates.sqlite3",
            allow_draft=args.allow_draft,
            allow_attribution=args.allow_archive_attribution,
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


if __name__ == "__main__":
    main()
