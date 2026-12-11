"""Exercise configured parsers through a disposable SQLite archive."""

import argparse
import hashlib
import json
import re
import runpy
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from soc_graphrag.modules.acquisition.limits import MAX_RAW_PAYLOAD_BYTES
from soc_graphrag.modules.normalization.decoder.models import DecodeStatus
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
)
from soc_graphrag.modules.normalization.parsers.models import ParseStatus, RecordKind
from soc_graphrag.modules.normalization.source_adapter import (
    AdaptStatus,
    SourceAdapterService,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry

ROOT = Path(__file__).resolve().parents[1]
ADAPTER_VERIFIER = runpy.run_path(str(ROOT / "scripts/verify-source-adapter.py"))
FixtureRecord = ADAPTER_VERIFIER["FixtureRecord"]
PROFILE_DIR = ROOT / "resources/source_profiles"
CONFIG_DIR = ROOT / "resources/parser_configs"
MAX_FACTS_MEMBER_BYTES = 1_048_576
SNAPSHOT_MEMBERS = ("gather/inet-dns/facts.json", "gather/davey_mail/facts.json")
ANSIBLE_KEYS = (
    "hostname",
    "date_time",
    "default_ipv4",
    "system",
    "distribution",
    "distribution_version",
)
EXPECTED_EVENTS = {
    "suricata-01": "flow",
    "linux-auth-01": "ssh_login_accepted",
    "ansible-01": "host_facts_snapshot",
}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


@dataclass(frozen=True, slots=True)
class HostSnapshot:
    member: str
    start: int
    end: int
    sha256: str
    member_sha256: str
    raw: bytes = field(repr=False)


def read_host_snapshots(path: Path) -> tuple[HostSnapshot, ...]:
    """Read two known data members and retain the exact nested host-object spans."""
    snapshots = []
    with ZipFile(path) as archive:
        for name in SNAPSHOT_MEMBERS:
            member = archive.getinfo(name)
            require(
                member.file_size <= MAX_FACTS_MEMBER_BYTES,
                "Host facts member exceeds read cap",
            )
            with archive.open(member) as file:
                wire = file.read(MAX_FACTS_MEMBER_BYTES + 1)
            require(len(wire) == member.file_size, "Host facts member size mismatch")
            root = json.loads(wire.decode("utf-8"))
            starts = list(re.finditer(rb'"ansible_facts"\s*:\s*(?=\{)', wire))
            require(len(starts) == 1, "Expected one host facts object boundary")
            start = starts[0].end()
            suffix = wire[start:].decode("utf-8")
            data, end_chars = json.JSONDecoder().raw_decode(suffix)
            end = start + len(suffix[:end_chars].encode("utf-8"))
            raw = wire[start:end]
            require(
                data == root["ansible_facts"],
                "Host facts span does not match source object",
            )
            require(
                0 < len(raw) <= MAX_RAW_PAYLOAD_BYTES,
                "Host facts span exceeds raw payload cap",
            )
            require(
                all(
                    key in data and data[key] == root.get(f"ansible_{key}")
                    for key in ANSIBLE_KEYS
                ),
                "Host facts aliases disagree for draft-relevant fields",
            )
            snapshots.append(
                HostSnapshot(
                    name,
                    start,
                    end,
                    hashlib.sha256(raw).hexdigest(),
                    hashlib.sha256(wire).hexdigest(),
                    raw,
                )
            )
    return tuple(snapshots)


def check_mapping_shape(source, parsed, raw):
    """Check the fields read by the drafts, without executing any mapping."""
    data = parsed.data
    require(
        parsed.original_event_type == EXPECTED_EVENTS[source], "Unexpected event type"
    )
    if source == "suricata-01":
        require(data == json.loads(raw), "Parser changed the EVE object")
        require(
            all(
                key in data
                for key in (
                    "event_type",
                    "timestamp",
                    "src_ip",
                    "dest_ip",
                    "proto",
                    "flow",
                )
            ),
            "Flow draft input is missing",
        )
    elif source == "linux-auth-01":
        timestamp, remainder = raw.decode("utf-8").split(" sshd[", 1)
        require(
            data["program"] == "sshd"
            and data["result"] == "Accepted"
            and f"{data['timestamp_text']} {data['hostname']}" == timestamp
            and f"Accepted {data['method']} for {data['user']} from {data['address']} port {data['port']} ssh2"
            in remainder
            and type(data["port"]) is int
            and set(data)
            == {
                "timestamp_text",
                "hostname",
                "program",
                "result",
                "method",
                "user",
                "address",
                "port",
            },
            "OpenSSH draft fields do not match the original line",
        )
    elif source == "ansible-01":
        require(data == json.loads(raw), "Parser changed the original facts object")
        require(
            all(key in data for key in ANSIBLE_KEYS)
            and all(
                isinstance(data["default_ipv4"].get(key), str)
                for key in ("address", "interface", "macaddress")
            )
            and isinstance(data["date_time"]["iso8601"], str)
            and not any(f"ansible_{key}" in data for key in ANSIBLE_KEYS),
            "Expected draft-relevant facts with original, unprefixed field names",
        )


def verify_records(fixtures, database_path: Path) -> dict:
    repository, contexts = ADAPTER_VERIFIER["open_temporary_archive"](database_path)
    ids = ADAPTER_VERIFIER["archive"](repository, fixtures, contexts)
    before = ADAPTER_VERIFIER["read_snapshot"](repository, ids)
    profiles = ProfileRegistry.from_directory(PROFILE_DIR)
    configs = ParserConfigRegistry.from_directory(CONFIG_DIR)
    parser = ParserService(ParserRegistry.defaults(), configs)
    require(not parser.preflight(profiles), "Production parser route preflight failed")
    decoder = PayloadDecoder()
    adapter = SourceAdapterService(profiles)
    stages = defaultdict(Counter)
    errors = defaultdict(Counter)

    for index, (fixture, raw_id, snapshot) in enumerate(
        zip(fixtures, ids, before, strict=True)
    ):
        raw, state, receipts = snapshot
        ADAPTER_VERIFIER["check_record"](
            raw, state, receipts, raw_id, fixture, contexts[fixture.source], index
        )
        counts = stages[fixture.source]
        counts["ARCHIVED"] += 1
        decoded = decoder.decode(raw)
        counts["DECODED"] += decoded.status is DecodeStatus.DECODED
        adapted = adapter.adapt(decoded)
        counts["ADAPTED"] += adapted.status is AdaptStatus.ADAPTED
        outcome = parser.parse(adapted)
        counts[outcome.status.value] += 1
        if outcome.status is not ParseStatus.PARSED:
            error = outcome.error_code
            require(
                outcome.parsed_record is None and error is not None,
                "Parser failure returned a partial record",
            )
            errors[fixture.source][error.value] += 1
            continue

        parsed = outcome.parsed_record
        record = adapted.adapted_record
        profile = profiles.get(record.profile_reference.profile_id)
        loaded = configs.get(profile.profile.parser.parser_config_id)
        require(
            decoded.raw_record is raw
            and parsed.adapted is record
            and parsed.raw_record is raw
            and parsed.raw_record_id == raw_id
            and parsed.raw_record.source is raw.source
            and parsed.provenance.payload_sha256
            == hashlib.sha256(fixture.raw).hexdigest()
            and parsed.provenance.payload_pointer == ""
            and parsed.profile_reference is profile.reference
            and parsed.parser_config_reference is loaded.reference
            and parsed.parser_reference.family == profile.profile.parser.family
            and parsed.producer_candidate == profile.profile.producer_candidate
            and parsed.issues == record.issues
            and parsed.kind is RecordKind.PHYSICAL_RECORD,
            "Parsed provenance or references differ from the archived record",
        )
        check_mapping_shape(fixture.source, parsed, fixture.raw)

    require(
        ADAPTER_VERIFIER["read_snapshot"](repository, ids) == before,
        "Parser path wrote to the archive",
    )
    keys = (
        "ARCHIVED",
        "DECODED",
        "ADAPTED",
        "PARSED",
        "REJECTED",
        "CONFIGURATION_ERROR",
    )
    return {
        "sources": {
            source: {
                **{key: counts[key] for key in keys},
                "errors": dict(errors[source]),
            }
            for source, counts in sorted(stages.items())
        },
        "unchanged_pending": len(ids),
    }


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--sample", type=Path, required=True)
    cli.add_argument("--archive", type=Path, required=True)
    args = cli.parse_args()
    fixtures, digest = ADAPTER_VERIFIER["read_sample"](args.sample)
    with TemporaryDirectory(prefix="soc-parser-int06d-") as work:
        directory = Path(work)
        sample = verify_records(fixtures, directory / "sample.sqlite3")
        if args.archive.is_file():
            snapshots = read_host_snapshots(args.archive)
            host_cases = [
                FixtureRecord(
                    "ansible-01", "application/json", "ansible-facts", item.raw
                )
                for item in snapshots
            ]
            supplemental = verify_records(host_cases, directory / "ansible.sqlite3")
            supplemental["provenance"] = [
                {
                    "member": item.member,
                    "byte_start": item.start,
                    "byte_end": item.end,
                    "sha256": item.sha256,
                    "member_sha256": item.member_sha256,
                }
                for item in snapshots
            ]
        else:
            supplemental = {"status": "BLOCKED", "reason": "ARCHIVE_NOT_FOUND"}
    print(
        json.dumps(
            {"sample_sha256": digest, "sample": sample, "supplemental": supplemental},
            indent=2,
        )
    )
    expected = {"suricata-01": 100, "linux-auth-01": 29, "ansible-01": 0}
    for source, count in expected.items():
        totals = sample["sources"][source]
        require(
            totals["ARCHIVED"] == totals["DECODED"] == totals["ADAPTED"],
            "Unexpected upstream failure",
        )
        require(
            totals["PARSED"] == count and totals["CONFIGURATION_ERROR"] == 0,
            "Unexpected parser outcomes",
        )
        codes = {"INVALID_RECORD_STRUCTURE": 6} if source == "ansible-01" else {}
        require(totals["errors"] == codes, "Unexpected sample error distribution")
    if "sources" in supplemental:
        require(
            supplemental["sources"]["ansible-01"]["PARSED"] == len(SNAPSHOT_MEMBERS),
            "Expected full facts to parse",
        )
    return 0 if "sources" in supplemental else 2


if __name__ == "__main__":
    raise SystemExit(main())
