"""Verify MappingInput and SourceEvidence with local samples and disposable SQLite."""

import argparse
import json
import runpy
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.contracts import (
    ClassificationEngine,
    MappingInput,
)
from soc_graphrag.modules.normalization.decoder.models import DecodeStatus
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.mapping import MappingRegistry
from soc_graphrag.modules.normalization.mapping_input import (
    BuildContext,
    BuildStatus,
    MappingInputBuilder,
)
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
)
from soc_graphrag.modules.normalization.parsers.models import ParseStatus
from soc_graphrag.modules.normalization.source_adapter import (
    AdaptStatus,
    SourceAdapterService,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry

ROOT = Path(__file__).resolve().parents[1]
PARSER_VERIFIER = runpy.run_path(str(ROOT / "scripts/verify-parsers.py"))
ARCHIVE_VERIFIER = PARSER_VERIFIER["ADAPTER_VERIFIER"]


def classifier() -> ClassificationEngine:
    return MappingRegistry.from_directory(allow_draft=True).classifier()


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def verify_records(
    fixtures,
    database_path: Path,
    run_id: str,
    *,
    engine: ClassificationEngine | None = None,
    check_input: Callable[[MappingInput], None] | None = None,
) -> dict:
    archive, contexts = ARCHIVE_VERIFIER["open_temporary_archive"](database_path)
    ids = ARCHIVE_VERIFIER["archive"](archive, fixtures, contexts)
    before = ARCHIVE_VERIFIER["read_snapshot"](archive, ids)
    profiles = ProfileRegistry.from_directory(ROOT / "resources/source_profiles")
    configs = ParserConfigRegistry.from_directory(ROOT / "resources/parser_configs")
    parser = ParserService(ParserRegistry.defaults(), configs)
    require(not parser.preflight(profiles), "Parser profile preflight failed")
    adapter = SourceAdapterService(profiles)
    decoder = PayloadDecoder()
    builder = MappingInputBuilder()
    engine = classifier() if engine is None else engine

    counts = defaultdict(Counter)
    errors = defaultdict(Counter)
    classifications = defaultdict(Counter)
    issues = defaultdict(Counter)
    for index, (fixture, raw_id, snapshot) in enumerate(
        zip(fixtures, ids, before, strict=True)
    ):
        raw, state, receipts = snapshot
        source = fixture.source
        ARCHIVE_VERIFIER["check_record"](
            raw, state, receipts, raw_id, fixture, contexts[source], index
        )
        counts[source]["ARCHIVED"] += 1
        decoded = decoder.decode(raw)
        counts[source]["DECODED"] += decoded.status is DecodeStatus.DECODED
        adapted = adapter.adapt(decoded)
        counts[source]["ADAPTED"] += adapted.status is AdaptStatus.ADAPTED
        parsed = parser.parse(adapted)
        counts[source]["PARSED"] += parsed.status is ParseStatus.PARSED
        context = BuildContext(
            processing_run_id=run_id, processing_unit_id=f"{run_id}/{index}"
        )
        result = builder.build(parsed, context)
        issues[source].update(issue.code for issue in result.issues)
        if result.status is not BuildStatus.BUILT:
            require(
                result.mapping_input is None and result.source_evidence is None,
                "Build failed with partial output",
            )
            reason = (
                parsed.error_code.value
                if parsed.error_code is not None
                else result.issues[-1].code
            )
            errors[source][f"{result.status.value}/{reason}"] += 1
            continue
        counts[source]["BUILT"] += 1
        value = result.mapping_input
        evidence = result.source_evidence
        trace = result.trace
        wire = value.model_dump(exclude_unset=True)
        raw_ref = value.provenance.raw_refs[0]
        require(
            isinstance(value, MappingInput)
            and MappingInput.model_validate(wire) == value
            and evidence.context is value.source_context
            and evidence.provenance is value.provenance
            and value.provenance.processing_run_id == context.processing_run_id
            and value.provenance.processing_unit_id == context.processing_unit_id
            and raw_ref == trace.raw_reference
            and raw_ref
            == {
                "kind": "cdm.raw.record.v1",
                "raw_record_id": str(raw_id),
                "environment_id": str(raw.source.environment_id),
                "source_id": str(raw.source.source_id),
                "sha256": raw.payload_sha256,
                "adaptation_pointer": "",
            }
            and len(value.provenance.raw_refs) == 1
            and trace.profile_reference is parsed.parsed_record.profile_reference
            and trace.parser_config_reference
            is parsed.parsed_record.parser_config_reference
            and value.source_context.original_event_type
            == parsed.parsed_record.original_event_type
            and value.source_context.producer_type is None
            and evidence.attribution_refs == (),
            "CDM5 contract or raw lineage mismatch",
        )
        upstream_data = parsed.parsed_record.data
        if source == "ansible-01":
            require(
                value.parsed_record.data["ansible_hostname"]
                == upstream_data["hostname"]
                and value.parsed_record.data["ansible_date_time"]["iso8601"]
                == upstream_data["date_time"]["iso8601"]
                and "ansible_hostname" not in upstream_data
                and len(trace.aliases) == 8,
                "Ansible alias or input preservation mismatch",
            )
        else:
            require(
                value.parsed_record.data == upstream_data and not trace.aliases,
                "Builder rewrote source data",
            )
        if check_input is not None:
            check_input(value)
        decision = engine.classify(wire)
        require(
            decision.status == "SOURCE_UNVERIFIED",
            "Dataset records were classified without attribution",
        )
        classifications[source][decision.status] += 1

    require(
        ARCHIVE_VERIFIER["read_snapshot"](archive, ids) == before,
        "Archive, receipts, or PENDING changed",
    )
    columns = ("ARCHIVED", "DECODED", "ADAPTED", "PARSED", "BUILT")
    return {
        "sources": {
            source: {
                **{key: counts[source][key] for key in columns},
                "errors": dict(errors[source]),
                "classification": dict(classifications[source]),
                "issues": dict(issues[source]),
            }
            for source in sorted(counts)
        },
        "unchanged_pending": len(ids),
    }


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--sample", type=Path, required=True)
    cli.add_argument("--archive", type=Path, required=True)
    args = cli.parse_args()
    fixtures, digest = ARCHIVE_VERIFIER["read_sample"](args.sample)
    snapshots = PARSER_VERIFIER["read_host_snapshots"](args.archive)
    snapshot_records = [
        ARCHIVE_VERIFIER["FixtureRecord"](
            "ansible-01", "application/json", "ansible-facts", item.raw
        )
        for item in snapshots
    ]
    with TemporaryDirectory(prefix="soc-mapping-input-") as directory:
        temp = Path(directory)
        sample = verify_records(fixtures, temp / "sample.sqlite3", "verify-pack")
        supplemental = verify_records(
            snapshot_records, temp / "facts.sqlite3", "verify-facts"
        )
    result = {
        "sample_sha256": digest,
        "sample": sample,
        "supplemental": supplemental,
        "archive_spans": [
            {
                "member": item.member,
                "start": item.start,
                "end": item.end,
                "sha256": item.sha256,
                "member_sha256": item.member_sha256,
            }
            for item in snapshots
        ],
    }
    print(json.dumps(result, indent=2))
    built = {source: results["BUILT"] for source, results in sample["sources"].items()}
    return int(
        built != {"suricata-01": 100, "linux-auth-01": 29, "ansible-01": 0}
        or sample["sources"]["ansible-01"]["errors"]
        != {"UPSTREAM_FAILED/INVALID_RECORD_STRUCTURE": 6}
        or supplemental["sources"]["ansible-01"]["BUILT"] != 2
    )


if __name__ == "__main__":
    raise SystemExit(main())
