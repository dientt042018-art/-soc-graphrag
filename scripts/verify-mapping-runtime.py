"""Verify the CDM5 mapping runtime against pinned local RussellMitchell artifacts."""

import argparse
import json
import re
import runpy
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from soc_graphrag.cdm_core.resources import WORKSPACE_ROOT
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.mapping import (
    MappingRegistry,
    MappingResult,
    MappingService,
)
from soc_graphrag.modules.normalization.mapping_input import (
    BuildContext,
    BuildStatus,
    MappingInputBuilder,
)
from soc_graphrag.modules.normalization.mapping_input.models import (
    EvidenceScope,
    ProducerAttestation,
)
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
)
from soc_graphrag.modules.normalization.parsers.models import ParsedRecord, ParseStatus
from soc_graphrag.modules.normalization.source_adapter import SourceAdapterService
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry

ROOT = WORKSPACE_ROOT
PARSER = runpy.run_path(str(ROOT / "scripts/verify-parsers.py"))
ARCHIVE = PARSER["ADAPTER_VERIFIER"]
require = PARSER["require"]
PACK_DIGEST = "2830ab19389ea8c4bc483f91aaafb1c974c6271376ef819e743a7713ec5b10cd"
ZIP_DIGEST = "51a03f51daea0fbbdcfe9b8abe0dbbe10633716f4f98074f861204a162ee1978"
POLICY = "russellmitchell-archive-v1"
EVE = "gather/mail/logs/suricata/eve.json"
ROLE = "environment/provisioning/ansible/roles/kyoushi-gather"
DOCUMENTS = {
    "dataset": (
        "dataset.yaml",
        "fba756deba1ccc5db4cb3e7674026c9d6aa8ba07ba5e601396abc0f81fb1a5e5",
    ),
    "eve-config": (
        "gather/mail/configs/suricata/suricata.yaml",
        "27d7be4a3a446cd6278571c06898c20a8cb6a9c4e61b9e2e731fd26944161f94",
    ),
    "mail-gather": (
        "environment/provisioning/ansible/host_vars/mail/kyoushi_gather.yml",
        "67da2e3a3e7d6ac7be8acc0e2a29ef2fcb0a361a81b063426893443f29f01bd0",
    ),
    "gather-fetch": (
        f"{ROLE}/tasks/fetch.yml",
        "41c231b072a66fdbe44ec33acb63992dbae08575286d52ac30b54d9e7f93cfe4",
    ),
    "facts-writer": (
        f"{ROLE}/tasks/facts.yml",
        "ed496d4e507e9b7f14601cd604788cab9806c7119f395353422a86f899f44216",
    ),
    "facts-template": (
        f"{ROLE}/defaults/main.yml",
        "146f3c8f95b84c05bcd8fbdf9b7f961563cc792222b2eba26db69aea4b4b2d91",
    ),
}
LOCATION = re.compile(r"(?:(/ansible_facts/(?:lsb|memory_mb));)?bytes:(\d+):(\d+)")
MAX_MEMBER_PREFIX = 1_048_576
MAX_MANIFEST = 8192


@dataclass(frozen=True, slots=True)
class ArchiveSpan:
    member: str
    start: int
    end: int
    sha256: str
    record_index: int | None = None
    pointer: str | None = None

    def reference(self) -> str:
        return f"rm-member:{self.member}:{self.start}:{self.end}:{self.sha256}"


def _read_pack(sample: Path) -> tuple[list, list[ArchiveSpan]]:
    fixtures, digest = ARCHIVE["read_sample"](sample)
    with sample.open("rb") as file:
        wire = file.read(ARCHIVE["MAX_SAMPLE_BYTES"] + 1)
    with sample.with_name("manifest.json").open("rb") as file:
        manifest = json.loads(file.read(MAX_MANIFEST + 1))
    require(
        digest == PACK_DIGEST == sha256(wire).hexdigest() == manifest["records_sha256"]
        and manifest["source"] == "russellmitchell_no-pcaps.zip"
        and manifest["dataset_id"] == "russellmitchell-sample"
        and manifest["record_count"] == len(fixtures),
        "Record pack or manifest differs from the audited artifact",
    )
    spans = []
    for line, fixture in zip(wire.splitlines(), fixtures, strict=True):
        provenance = json.loads(line)["provenance"]
        match = LOCATION.fullmatch(provenance["locator"])
        require(match is not None, "Unsupported record pack locator")
        pointer, start, end = match.groups()
        require(
            0 <= int(start) < int(end) <= MAX_MEMBER_PREFIX,
            "Archive locator outside verifier limits",
        )
        require(
            (pointer is not None) == (fixture.source == "ansible-01"),
            "Unexpected record boundary type",
        )
        spans.append(
            ArchiveSpan(
                provenance["original_file"],
                int(start),
                int(end),
                provenance["raw_sha256"],
                provenance["record_index"],
                pointer,
            )
        )
    return fixtures, spans


def load_verified_archive(
    sample: Path, archive: Path
) -> tuple[list, list[ArchiveSpan]]:
    """Check record bytes against the original ZIP and pin the provenance documents."""
    fixtures, spans = _read_pack(sample)
    with archive.open("rb") as file:
        require(
            file_digest(file, "sha256").hexdigest() == ZIP_DIGEST,
            "Unexpected ZIP digest",
        )
    with ZipFile(archive) as source:
        names = Counter(source.namelist())
        relevant = {span.member for span in spans} | {
            path for path, _ in DOCUMENTS.values()
        }
        require(
            all(names[name] == 1 for name in relevant),
            "Missing or duplicate archive member",
        )
        for path, digest in DOCUMENTS.values():
            with source.open(path) as file:
                require(
                    sha256(file.read(MAX_MEMBER_PREFIX + 1)).hexdigest() == digest,
                    "Provenance document changed",
                )

        members = defaultdict(list)
        for fixture, span in zip(fixtures, spans, strict=True):
            members[span.member].append((fixture, span))
        for member, entries in members.items():
            end = max(span.end for _, span in entries)
            info = source.getinfo(member)
            with source.open(info) as file:
                wire = file.read(min(end + 1, MAX_MEMBER_PREFIX + 1))
            for fixture, span in entries:
                piece = wire[span.start : span.end]
                require(
                    piece == fixture.raw and sha256(piece).hexdigest() == span.sha256,
                    "Pack bytes or archive span differ",
                )
                if span.pointer is None:
                    require(
                        wire.count(b"\n", 0, span.start) == span.record_index
                        and (
                            span.start == 0
                            or wire[span.start - 1 : span.start] == b"\n"
                        )
                        and (piece.endswith(b"\n") or span.end == info.file_size),
                        "Invalid original line boundary",
                    )
                else:
                    require(
                        info.file_size <= MAX_MEMBER_PREFIX, "Facts member exceeds cap"
                    )
                    if len(wire) != info.file_size:
                        with source.open(info) as file:
                            wire = file.read(MAX_MEMBER_PREFIX + 1)
                    key = span.pointer.rsplit("/", 1)[1]
                    require(
                        json.loads(piece) == json.loads(wire)["ansible_facts"][key],
                        "Facts fragment pointer mismatch",
                    )

    for item in PARSER["read_host_snapshots"](archive):
        fixtures.append(
            ARCHIVE["FixtureRecord"](
                "ansible-01", "application/json", "ansible-facts", item.raw
            )
        )
        spans.append(
            ArchiveSpan(
                item.member, item.start, item.end, item.sha256, pointer="/ansible_facts"
            )
        )
    return fixtures, spans


def scoped_attestation(
    record: ParsedRecord, span: ArchiveSpan
) -> ProducerAttestation | None:
    """Apply the audited artifact policy after archive verification, for this run only."""
    if span.member == EVE and span.pointer is None:
        producer, event = "suricata", "flow"
        documents = ("dataset", "eve-config", "mail-gather", "gather-fetch")
    elif span.member in PARSER["SNAPSHOT_MEMBERS"] and span.pointer == "/ansible_facts":
        producer, event = "ansible", "host_facts_snapshot"
        documents = ("dataset", "facts-writer", "facts-template")
    else:
        return None
    raw = record.raw_record
    source = raw.source
    require(
        raw.payload_sha256 == span.sha256,
        "Archive attestation digest differs from the raw record",
    )
    rule = record.evidence.original_event_type_rule
    require(
        rule is not None and record.parser_config_reference is not None,
        "Archive attestation lacks parser evidence",
    )
    return ProducerAttestation(
        scope=EvidenceScope(
            environment_id=source.environment_id,
            source_id=source.source_id,
            raw_record_id=raw.raw_record_id,
            payload_sha256=span.sha256,
            binding_id=source.binding_id,
            valid_from=source.received_at,
            valid_until=source.received_at + timedelta(minutes=1),
        ),
        origin="trusted_internal_caller",
        producer_type=producer,
        original_event_type=event,
        parser_config_reference=record.parser_config_reference,
        semantic_rule=rule,
        references=(
            f"rm-policy:{POLICY}",
            f"rm-archive:{ZIP_DIGEST}",
            span.reference(),
            *(
                f"rm-doc:{DOCUMENTS[name][0]}:{DOCUMENTS[name][1]}"
                for name in documents
            ),
        ),
    )


def expected_syslog_time(raw: bytes, year: int, utc_offset: str) -> int:
    stamp = raw[:15].decode("ascii")
    instant = datetime.strptime(
        f"{year:04d} {stamp} {utc_offset}", "%Y %b %d %H:%M:%S %z"
    )
    return int(instant.timestamp()) * 1000


def _verify_execution(outcome, built, fixture) -> None:
    execution = outcome.execution
    envelope = built.mapping_input
    reference = outcome.classification.selected_mapping_ref
    provenance = execution.provenance
    require(
        execution.mapping_ref == reference
        and provenance.raw_refs == tuple(envelope.provenance.raw_refs)
        and provenance.processing_run_id == envelope.provenance.processing_run_id
        and provenance.processing_unit_id == envelope.provenance.processing_unit_id
        and provenance.environment_id == envelope.source_context.environment_id
        and provenance.source_id == envelope.source_context.source_id
        and provenance.transform_revisions
        and execution.rule_trace
        and all(
            write.rule_id in {trace.rule_id for trace in execution.rule_trace}
            for write in execution.staged_writes
        ),
        "Runtime lost a mapping ref, provenance or trace",
    )
    writes = {write.target_path: write.value for write in execution.staged_writes}
    if fixture.source == "suricata-01":
        token = envelope.parsed_record.data["proto"]
        require(
            writes.get("connection_info.protocol_num")
            == {"TCP": 6, "UDP": 17, "IPv6-ICMP": 58}[token],
            "Unexpected protocol",
        )
        if token == "IPv6-ICMP":
            require(
                "src_endpoint.port" not in writes and "dst_endpoint.port" not in writes,
                "ICMP emitted a port",
            )
    elif fixture.source == "ansible-01":
        if "hostname" not in envelope.parsed_record.data:
            require(
                execution.status.value == "MISSING_DATA" and not execution.committable,
                "Partial Ansible facts unexpectedly became a complete snapshot",
            )
            return
        require(
            writes.get("device.hostname") == envelope.parsed_record.data["hostname"],
            "Ansible native hostname differs",
        )
    elif fixture.source == "linux-auth-01":
        require(
            writes.get("user.name") == envelope.parsed_record.data["user"]
            and "src_endpoint.ip" in writes
            and fixture.time_context is not None
            and writes.get("time")
            == expected_syslog_time(
                fixture.raw,
                fixture.time_context["year"],
                fixture.time_context["utc_offset"],
            ),
            "OpenSSH staged fields or timestamp differ from the archive",
        )


def verify_records(
    fixtures: list,
    spans: list[ArchiveSpan],
    database: Path,
    *,
    allow_draft: bool,
    allow_attribution: bool,
    registry: MappingRegistry | None = None,
    observe_mapping: Callable[[str, MappingResult], None] | None = None,
) -> dict:
    repository, contexts = ARCHIVE["open_temporary_archive"](database)
    ids = ARCHIVE["archive"](repository, fixtures, contexts)
    before = ARCHIVE["read_snapshot"](repository, ids)
    profiles = ProfileRegistry.from_directory(ROOT / "resources/source_profiles")
    configs = ParserConfigRegistry.from_directory(ROOT / "resources/parser_configs")
    parser = ParserService(ParserRegistry.defaults(), configs)
    require(not parser.preflight(), "Parser profile preflight failed")
    adapter = SourceAdapterService(profiles)
    decoder = PayloadDecoder()
    builder = MappingInputBuilder()
    if registry is None:
        registry = MappingRegistry.from_directory(allow_draft=allow_draft)
    service = MappingService(registry)
    rows = defaultdict(
        lambda: {
            name: Counter()
            for name in (
                "pipeline",
                "classification",
                "execution",
                "issues",
                "attribution",
            )
        }
    )

    for index, (fixture, span, raw_id, snapshot) in enumerate(
        zip(fixtures, spans, ids, before, strict=True)
    ):
        raw, state, receipts = snapshot
        ARCHIVE["check_record"](
            raw, state, receipts, raw_id, fixture, contexts[fixture.source], index
        )
        row = rows[fixture.source]
        row["pipeline"]["ARCHIVED"] += 1
        parsed = parser.parse(adapter.adapt(decoder.decode(raw)))
        if parsed.status is not ParseStatus.PARSED:
            row["issues"][parsed.error_code.value] += 1
            continue
        row["pipeline"]["PARSED"] += 1
        context = BuildContext(
            processing_run_id="int07c-archive",
            processing_unit_id=f"int07c-archive/{index}",
        )
        no_evidence = builder.build(parsed, context)
        require(
            no_evidence.status is BuildStatus.BUILT,
            "Unexpected unattributed build failure",
        )
        baseline = service.map(no_evidence)
        require(
            baseline.classification.status == "CLASSIFIED"
            and baseline.execution is not None
            and not baseline.source_evidence.attribution_refs
            and baseline.preparation.producer_attestation is None,
            "Recognized source did not map without independent attribution",
        )
        row["pipeline"]["BASELINE_CLASSIFIED"] += 1
        attestation = (
            scoped_attestation(parsed.parsed_record, span)
            if allow_attribution
            else None
        )
        if attestation is not None:
            row["attribution"]["ARCHIVE_SCOPED"] += 1
            context = BuildContext(
                processing_run_id=context.processing_run_id,
                processing_unit_id=context.processing_unit_id,
                producer=attestation,
            )
            built = builder.build(parsed, context)
            require(
                built.status is BuildStatus.BUILT,
                "Archive-scoped evidence rejected by Builder",
            )
            outcome = service.map(built)
            require(
                outcome.classification.status == "CLASSIFIED"
                and outcome.execution is not None,
                "Archive-scoped input did not reach the CDM5 runtime",
            )
        else:
            row["attribution"]["UNVERIFIED"] += 1
            built, outcome = no_evidence, baseline

        row["pipeline"]["BUILT"] += 1
        row["classification"][outcome.classification.status] += 1
        row["issues"].update(issue.code for issue in outcome.input_issues)
        row["issues"].update(issue.code for issue in outcome.classification.issues)
        if outcome.integration_issue is not None:
            row["issues"][outcome.integration_issue.code] += 1
        if outcome.execution is not None:
            _verify_execution(outcome, built, fixture)
            row["execution"][outcome.execution.status.value] += 1
            row["issues"].update(
                issue.code for issue in outcome.execution.mapping_issues
            )
        if observe_mapping is not None:
            observe_mapping(fixture.source, outcome)

    require(
        ARCHIVE["read_snapshot"](repository, ids) == before,
        "Raw records, receipts or PENDING changed",
    )
    return {
        "schema_sha256": registry.schema.sha256,
        "mappings": [ref.model_dump() for ref in registry.references],
        "sources": dict(rows),
        "unchanged_pending": len(ids),
    }


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--sample", type=Path, required=True)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--allow-draft", action="store_true")
    cli.add_argument("--allow-archive-attribution", action="store_true")
    args = cli.parse_args()
    fixtures, spans = load_verified_archive(args.sample, args.archive)
    with TemporaryDirectory(prefix="soc-mapping-runtime-") as directory:
        outcome = verify_records(
            fixtures,
            spans,
            Path(directory) / "runtime.sqlite3",
            allow_draft=args.allow_draft,
            allow_attribution=args.allow_archive_attribution,
        )
    print(
        json.dumps(
            {
                "evidence_policy": POLICY if args.allow_archive_attribution else None,
                **outcome,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
