"""Measure INT.08C.1 identity evidence on the disposable INT.08B workload."""

import argparse
import json
import runpy
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.resources import TOOLKIT_EXECUTABLE, WORKSPACE_ROOT
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.knowledge_graph.extraction import extract_entities
from soc_graphrag.modules.knowledge_graph.schema import entity_ref_id
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.provisioning import load_config

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def timestamp(milliseconds):
    return (_EPOCH + timedelta(milliseconds=milliseconds)).isoformat()


def summarize(items, raw_reader, require):
    kinds = Counter()
    hints = defaultdict(Counter)
    hint_values = defaultdict(set)
    ips = defaultdict(set)
    network_ip_counts = Counter()
    endpoint_tuples = Counter()
    assignments = Counter()
    scope_fields = Counter()
    snapshots = Counter()
    times = defaultdict(list)
    inventory_addresses = []
    all_ref_ids = set()
    for item in items:
        event = item.event
        payload = json.loads(event.payload_json)
        extraction = extract_entities(item)
        profile = extraction.profile_ref.profile_id
        times[profile].append(event.event_time)
        for link in item.raw_references:
            reference = json.loads(link.reference_json)
            raw = raw_reader.get_raw_record(link.raw_record_id)
            require(
                raw is not None
                and raw.payload_sha256 == reference["sha256"]
                and raw.source.environment_id == event.environment_id
                and raw.source.source_id == event.source_id,
                "Raw reference does not match the archived source context",
            )
            source = raw.source
            snapshots[(source.external_source_id, str(source.binding_id))] += 1
            for key in source.source_config:
                scope_fields[
                    f"raw_source_config:{source.external_source_id}:{key}"
                ] += 1

        assignment = extraction.source_destination_assignment
        if event.class_uid == 4001:
            assignments[str(assignment.known) if assignment else "missing"] += 1
            for field in ("network_observation_point", "observation_point_id"):
                if field in payload:
                    scope_fields[field] += 1
        for candidate in extraction.candidates:
            if candidate.role != "inventory_address":
                all_ref_ids.add(candidate.ref_id)
            kind = candidate.candidate_kind
            kinds[kind] += 1
            values = {hint.kind: hint.value for hint in candidate.identity_hints}
            hints[kind].update(values.keys())
            for hint in candidate.identity_hints:
                hint_values[(kind, hint.kind)].add(hint.value)
            path = candidate.object_path
            if path != "/device/ip":
                obj = payload[path[1:]]
                for field in ("network_scope_id", "network_scope", "zone", "vlan_id"):
                    if field in obj:
                        scope_fields[f"{path}/{field}"] += 1
            if "ip" not in values:
                continue
            ip = ip_address(values["ip"])
            if candidate.role == "inventory_address":
                require(
                    ip.compressed == ip_address(payload["device"]["ip"]).compressed
                    and candidate.ref_id
                    == entity_ref_id(
                        str(event.environment_id), extraction.record_id, "/device/ip", 0
                    ),
                    "Inventory address value or ref ID differs",
                )
                inventory_addresses.append(candidate.ref_id)
                ips["inventory_address"].add(ip)
                continue
            ips[kind].add(ip)
            if kind != "device":
                network_ip_counts[ip.compressed] += 1
            if kind == "endpoint":
                endpoint_tuples[
                    (ip.compressed, values["port"], values["protocol_num"])
                ] += 1

    require(
        len(inventory_addresses) == len(set(inventory_addresses))
        and not all_ref_ids.intersection(inventory_addresses),
        "Inventory addresses collide with existing occurrences",
    )
    by_ip = defaultdict(dict)
    for (ip, port, protocol), count in sorted(endpoint_tuples.items()):
        by_ip[ip][(port, protocol)] = count
    multiple_tuples = {
        ip: [
            {"port": port, "protocol": protocol, "occurrences": count}
            for (port, protocol), count in tuples.items()
        ]
        for ip, tuples in by_ip.items()
        if len(tuples) > 1
    }
    network_ips = ips["endpoint"] | ips["ip_address"]
    all_ips = network_ips | ips["device"]
    return {
        "candidate_kinds": kinds,
        "hint_occurrences": hints,
        "unique_hint_counts": {
            f"{kind}:{hint}": len(values)
            for (kind, hint), values in sorted(hint_values.items())
        },
        "inventory_hint_values": {
            hint: sorted(values)
            for (kind, hint), values in sorted(hint_values.items())
            if kind == "device"
        },
        "unique_ips_by_family": {
            group: {
                family: sum(ip.version == family for ip in values) for family in (4, 6)
            }
            for group, values in {**ips, "network": network_ips, "all": all_ips}.items()
        },
        "special_ips": {
            field: sorted(ip.compressed for ip in all_ips if getattr(ip, field, None))
            for field in (
                "is_loopback",
                "is_link_local",
                "is_multicast",
                "is_unspecified",
                "ipv4_mapped",
            )
        },
        "network_ip_occurrences": network_ip_counts,
        "unique_endpoint_tuples": len(endpoint_tuples),
        "endpoint_tuple_frequency": Counter(endpoint_tuples.values()),
        "reused_ip_across_tuples": multiple_tuples,
        "network_inventory_ip_overlap": sorted(
            ip.compressed for ip in network_ips & ips["device"]
        ),
        "assignment": assignments,
        "scope_fields": scope_fields,
        "snapshot_bindings": {
            f"{source}:{binding}": count
            for (source, binding), count in snapshots.items()
        },
        "event_time_ranges_utc": {
            profile: [timestamp(min(values)), timestamp(max(values))]
            for profile, values in times.items()
        },
        "inventory_address_refs": sorted(inventory_addresses),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--allow-draft", action="store_true", required=True)
    args = parser.parse_args()
    if not all(
        path.is_file() for path in (args.sample, args.archive, TOOLKIT_EXECUTABLE)
    ):
        parser.exit(
            2, "BLOCKED: sample, archive and pinned Toolkit executable are required.\n"
        )

    extraction = runpy.run_path(
        str(Path(__file__).with_name("verify-entity-extraction.py"))
    )
    worker = runpy.run_path(
        str(Path(__file__).with_name("verify-normalization-worker.py"))
    )
    environment = load_config(
        WORKSPACE_ROOT / "resources/source_registry/development.json"
    ).environment.environment_id
    with TemporaryDirectory(prefix="soc-int08c1-") as folder:
        database_path = Path(folder) / "identity-audit.sqlite3"
        worker["verify"](
            args.sample,
            args.archive,
            database_path,
            attribution=False,
            runtime_approval=True,
        )
        database = SQLiteDatabase(database_path)
        baseline, _ = extraction["verify"](database, environment)
        items = tuple(extraction["read_handoff"](database, environment))
        with RawRepository(database).read() as reader:
            coverage = summarize(items, reader, extraction["require"])

    print(json.dumps({"baseline": baseline, "coverage": coverage}, indent=2))


if __name__ == "__main__":
    main()
