"""Preflight SOC mappings and optionally verify source coverage using local fixtures."""

import argparse
import json
import re
import runpy
from collections import Counter
from datetime import datetime
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.contracts import (
    MappingInput,
    PreparedMapping,
    ReferenceStatus,
    SourceReference,
)
from soc_graphrag.cdm_core.resources import WORKSPACE_ROOT
from soc_graphrag.modules.normalization.mapping import MappingRegistry

EXPECTED = {
    "suricata.flow": ("0.2.0", 4001, 6),
    "linux_auth.ssh_login_accepted": ("0.1.2", 3002, 1),
    "ansible.host_facts": ("0.1.1", 5001, 2),
}
TRANSPORTS_WITH_PORTS = frozenset({"tcp", "udp", "sctp"})
MAC_ADDRESS = re.compile(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}")


def mapping_sources(mapping: PreparedMapping) -> tuple[SourceReference, ...]:
    """Collect source references in the three flat P0 mapping configurations."""
    config = mapping.config
    paths = {condition.ref for condition in config.match.when}
    for rule in config.field_rules:
        paths.update(rule.inputs)
        paths.update(condition.ref for condition in rule.when)
    paths.update(rule.from_ref for rule in config.unmapped_policy.allow)
    return tuple(SourceReference.parse(path) for path in sorted(paths))


def check_resource_set(snapshot: MappingRegistry) -> None:
    identities = {
        ref.mapping_id: (ref.mapping_version, ref.class_uid, ref.activity_id)
        for ref in snapshot.references
    }
    assert identities == EXPECTED, "SOC mapping identities or OCSF targets differ"
    for mapping in snapshot.mappings:
        assert mapping.state == "draft", "Expected the reviewed draft revisions"
        assert snapshot.get_prepared(mapping.reference) is mapping
        assert not mapping.warnings, "Unexpected CDM5 preflight warning"
        if mapping.producer_type == "suricata":
            lookup = next(
                rule for rule in mapping.config.field_rules if rule.id == "S8"
            )
            params = lookup.transforms[0].params
            assert params["case"] == "ascii_insensitive"
            assert params["table"]["icmpv6"] == params["table"]["ipv6-icmp"] == 58


def check_sourced_values(envelope: MappingInput) -> None:
    kind = envelope.source_context.source_type
    data = envelope.parsed_record.data
    if kind == "eve_json":
        flow = data["flow"]
        assert all(
            datetime.fromisoformat(value).utcoffset() is not None
            for value in (data["timestamp"], flow["start"], flow["end"])
        )
        for key in ("src_ip", "dest_ip"):
            ip_address(data[key])
        for key in (
            "bytes_toserver",
            "bytes_toclient",
            "pkts_toserver",
            "pkts_toclient",
        ):
            assert type(flow[key]) is int and flow[key] >= 0
        if data["proto"].lower() in TRANSPORTS_WITH_PORTS:
            for key in ("src_port", "dest_port"):
                assert type(data[key]) is int and 0 <= data[key] <= 65535
    elif kind == "syslog_text":
        assert (
            envelope.source_context.trusted_time_context.year
            and envelope.source_context.trusted_time_context.utc_offset
        )
        assert all(data[key] for key in ("method", "user", "timestamp_text"))
        ip_address(data["address"])
        assert type(data["port"]) is int and 1 <= data["port"] <= 65535
    elif kind == "gathered_facts_json":
        assert data["hostname"]
        assert data["system"] == "Linux"
        assert data["distribution"] and data["distribution_version"]
        address = data["default_ipv4"]
        ip_address(address["address"])
        assert address["interface"] and MAC_ADDRESS.fullmatch(address["macaddress"])
        assert (
            datetime.fromisoformat(data["date_time"]["iso8601"]).utcoffset() is not None
        )


def verify_source_inputs(
    snapshot: MappingRegistry, sample: Path, archive: Path
) -> dict:
    previous = runpy.run_path(str(WORKSPACE_ROOT / "scripts/verify-mapping-input.py"))
    parser = previous["PARSER_VERIFIER"]
    adapter = previous["ARCHIVE_VERIFIER"]
    fixtures, sample_digest = adapter["read_sample"](sample)
    snapshots = parser["read_host_snapshots"](archive)
    supplemental = [
        adapter["FixtureRecord"](
            "ansible-01", "application/json", "ansible-facts", item.raw
        )
        for item in snapshots
    ]
    refs = {
        mapping.original_event_type: mapping_sources(mapping)
        for mapping in snapshot.mappings
    }
    coverage = {event: Counter() for event in refs}
    protocols = Counter()

    def check_input(envelope: MappingInput) -> None:
        event = envelope.source_context.original_event_type
        data = envelope.parsed_record.data
        context = envelope.source_context.model_dump(exclude_unset=True)
        # FIX02 deliberately allows the six partial inventory objects.
        # They do not exercise the full host snapshot mapping coverage.
        if event == "host_facts_snapshot" and "hostname" not in data:
            return
        allowed_missing = {
            "host_facts_snapshot": {
                "context#/trusted_time_context/snapshot_time_iso8601"
            },
        }.get(event, set())
        if event == "flow" and data["proto"].lower() not in TRANSPORTS_WITH_PORTS:
            allowed_missing = {"record#/src_port", "record#/dest_port"}
        for ref in refs[event]:
            status = ref.resolve(data, context).status
            assert status is ReferenceStatus.FOUND or (
                status is ReferenceStatus.MISSING and ref.text in allowed_missing
            ), ref.text
            coverage[event][(ref.text, status.value)] += 1
        check_sourced_values(envelope)
        if event == "flow":
            protocols[data["proto"]] += 1

    engine = snapshot.classifier()
    with TemporaryDirectory(prefix="soc-mapping-configs-") as directory:
        temp = Path(directory)
        work = previous["verify_records"]
        pack = work(
            fixtures,
            temp / "sample.sqlite3",
            "int07-pack",
            engine=engine,
            check_input=check_input,
        )
        facts = work(
            supplemental,
            temp / "facts.sqlite3",
            "int07-facts",
            engine=engine,
            check_input=check_input,
        )
    assert pack["unchanged_pending"] == 135 and facts["unchanged_pending"] == 2
    real = {
        "suricata": pack["sources"]["suricata-01"],
        "openssh": pack["sources"]["linux-auth-01"],
        "ansible": facts["sources"]["ansible-01"],
    }
    for name, count in (("suricata", 100), ("openssh", 29), ("ansible", 2)):
        assert real[name]["BUILT"] == count
        assert real[name]["classification"] == {"CLASSIFIED": count}
    fragments = pack["sources"]["ansible-01"]
    assert fragments["BUILT"] == 6
    assert fragments["classification"] == {"CLASSIFIED": 6}
    assert not fragments["errors"]
    return {
        "sample_sha256": sample_digest,
        "source_results": {**real, "ansible_fragments": fragments},
        "suricata_protocols": dict(protocols),
        "reference_coverage": {
            event: {
                f"{ref} {status}": count
                for (ref, status), count in sorted(totals.items())
            }
            for event, totals in coverage.items()
        },
    }


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--allow-draft", action="store_true", help="Enable draft verification"
    )
    cli.add_argument("--resources-only", action="store_true")
    cli.add_argument("--sample", type=Path)
    cli.add_argument("--archive", type=Path)
    args = cli.parse_args()
    if not args.resources_only and (args.sample is None or args.archive is None):
        cli.error(
            "--sample and --archive are required unless --resources-only is given"
        )
    snapshot = MappingRegistry.from_directory(allow_draft=args.allow_draft)
    check_resource_set(snapshot)
    output = {
        "schema": {
            "version": snapshot.schema.version,
            "compile_version": snapshot.schema.compile_version,
            "sha256": snapshot.schema.sha256,
        },
        "mappings": [mapping.reference.model_dump() for mapping in snapshot.mappings],
    }
    if not args.resources_only:
        output["source_verification"] = verify_source_inputs(
            snapshot, args.sample, args.archive
        )
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
