"""Check the current extraction profiles on Toolkit-validated disposable SQLite."""

import argparse
import json
import runpy
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.resources import TOOLKIT_EXECUTABLE, WORKSPACE_ROOT
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.knowledge_graph.extraction import (
    ExtractionStatus,
    extract_entities,
)
from soc_graphrag.modules.knowledge_graph.schema import entity_ref_id, observation_id
from soc_graphrag.modules.normalized_storage import (
    NormalizedEventRepository,
    NormalizedStorageService,
)
from soc_graphrag.modules.source_registry.provisioning import load_config

_VERIFIER = Path(__file__).with_name("verify-normalization-worker.py")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def read_handoff(database, environment_id):
    store = NormalizedStorageService(NormalizedEventRepository(database))
    cursor = None
    while True:
        page = store.read_graph_events(environment_id, limit=17, after_event_id=cursor)
        yield from page.items
        cursor = page.next_after_event_id
        if cursor is None:
            return


def check_occurrence(item, candidate, path, role, kind, expected):
    event = item.event
    require(
        (
            candidate.object_path,
            candidate.role,
            candidate.candidate_kind,
            candidate.occurrence_index,
        )
        == (path, role, kind, 0),
        "Candidate occurrence differs from normalized object semantics",
    )
    require(
        candidate.ref_id
        == entity_ref_id(str(event.environment_id), str(event.event_id), path, 0),
        "Unstable EntityRef identity",
    )
    actual = {
        hint.kind: (hint.value, hint.path, hint.endpoint_tuple_component)
        for hint in candidate.identity_hints
    }
    require(
        len(actual) == len(candidate.identity_hints) and actual == expected,
        "Hint values, locators or tuple evidence differ",
    )
    require(
        all(hint.origin_kind == "normalized" for hint in candidate.identity_hints),
        "Unexpected hint origin",
    )


def check_network(item, payload, result, protocol_kinds):
    require(
        (result.profile_ref.profile_id, result.profile_ref.version)
        == ("ocsf.network_activity.traffic", "1.1.0"),
        "Unexpected flow profile",
    )
    require(
        len(result.candidates) == 2 and result.observation is None,
        "Unexpected flow cardinality",
    )
    protocol = payload["connection_info"]["protocol_num"]
    for candidate, (field, role) in zip(
        result.candidates,
        (("src_endpoint", "source_endpoint"), ("dst_endpoint", "destination_endpoint")),
        strict=True,
    ):
        path = f"/{field}"
        endpoint = payload[field]
        port = endpoint.get("port")
        has_tuple = (
            type(port) is int and 0 <= port <= 65535 and protocol in (6, 17, 132)
        )
        kind = "endpoint" if has_tuple else "ip_address"
        expected = {
            "ip": (ip_address(endpoint["ip"]).compressed, path + "/ip", has_tuple),
            "protocol_num": (protocol, "/connection_info/protocol_num", has_tuple),
        }
        if port is not None:
            expected["port"] = (port, path + "/port", has_tuple)
        for name in (
            "uid",
            "hostname",
            "mac",
            "domain",
            "interface_uid",
        ):
            if name in endpoint:
                expected[name] = (endpoint[name], f"{path}/{name}", False)
        for name in ("network_scope_id", "network_scope"):
            if name in endpoint:
                expected[f"ocsf_{name}"] = (endpoint[name], f"{path}/{name}", False)
        check_occurrence(item, candidate, path, role, kind, expected)
        protocol_kinds[protocol][kind] += 1
    assignment = result.source_destination_assignment
    if "is_src_dst_assignment_known" in payload:
        require(
            assignment is not None
            and assignment.known is payload["is_src_dst_assignment_known"]
            and assignment.path == "/is_src_dst_assignment_known",
            "Role-assignment certainty was not retained",
        )
    else:
        require(assignment is None, "Missing role-assignment certainty was fabricated")


def check_inventory(item, payload, result):
    require(
        (result.profile_ref.profile_id, result.profile_ref.version)
        == ("ocsf.device_inventory.collect", "1.1.0"),
        "Unexpected inventory profile",
    )
    require(
        len(result.candidates) == 2 and result.observation is not None,
        "Unexpected inventory cardinality",
    )
    candidate, address = result.candidates
    device = payload["device"]
    expected = {
        name: (
            ip_address(device[name]).compressed if name == "ip" else device[name],
            f"/device/{name}",
            False,
        )
        for name in ("uid", "hostname", "ip", "mac", "domain", "interface_uid")
        if name in device
    }
    check_occurrence(
        item, candidate, "/device", "inventory_subject", "device", expected
    )
    check_occurrence(
        item,
        address,
        "/device/ip",
        "inventory_address",
        "ip_address",
        {"ip": expected["ip"]},
    )
    observation = result.observation
    event = item.event
    require(
        (
            observation.subject_ref_id,
            observation.object_path,
            observation.occurrence_index,
        )
        == (candidate.ref_id, "/device", 0)
        and observation.observation_id
        == observation_id(
            str(event.environment_id),
            str(event.event_id),
            "device_inventory",
            "/device",
            0,
        )
        and observation.observed_at == _EPOCH + timedelta(milliseconds=payload["time"])
        and observation.time_path == "/time"
        and observation.origin_kind == "source_reported",
        "Inventory observation identity, time or provenance differs",
    )
    os = device.get("os", {})
    require(
        (
            observation.observed_hostname,
            observation.observed_ip,
            observation.observed_mac,
            observation.os_name,
            observation.os_version,
            observation.os_type_id,
        )
        == (
            device.get("hostname"),
            expected.get("ip", (None,))[0],
            device.get("mac"),
            os.get("name"),
            os.get("version"),
            os.get("type_id"),
        ),
        "Inventory observation attributes differ",
    )
    locators = {
        f"/device/{name}" for name in ("hostname", "ip", "mac") if name in device
    }
    locators.update(
        f"/device/os/{name}" for name in ("name", "version", "type_id") if name in os
    )
    require(
        set(observation.attribute_locators) == locators,
        "Inventory observation locators differ",
    )


def verify(database, environment_id):
    with database.read_only() as connection:
        before = tuple(connection.iterdump())
        rows = connection.execute(
            "SELECT status, quality_decision, normalized_event_id FROM raw_processing_state"
        ).fetchall()
    ready_ids = {event_id for _, decision, event_id in rows if decision == "READY"}
    require(
        all(event_id is None for _, decision, event_id in rows if decision != "READY"),
        "HOLD or FAILED produced an event",
    )
    decisions = Counter((state, decision) for state, decision, _ in rows)
    require(
        decisions
        == {
            ("COMPLETED", "READY"): 131,
            ("FAILED", "NOT_EVALUATED"): 6,
        },
        "Unexpected normalization workload",
    )

    results = {}
    examples = {}
    profiles = Counter()
    statuses = Counter()
    diagnostics = Counter()
    kinds = Counter()
    roles = Counter()
    profile_roles = defaultdict(Counter)
    profile_kinds = defaultdict(Counter)
    protocol_kinds = defaultdict(Counter)
    occurrence_ids = set()
    observation_count = 0
    for item in read_handoff(database, environment_id):
        event = item.event
        payload = json.loads(event.payload_json)
        result = extract_entities(item)
        require(
            result.status is ExtractionStatus.EXTRACTED
            and not result.diagnostics
            and result.payload_sha256 == event.payload_sha256
            and (
                result.record_id,
                result.environment_id,
                result.source_id,
                result.mapping_ref,
            )
            == (
                str(event.event_id),
                event.environment_id,
                event.source_id,
                event.mapping_ref,
            )
            and (
                result.schema_ref.version,
                result.schema_ref.compile_version,
                result.schema_ref.sha256,
            )
            == (
                event.schema_version,
                event.schema_compile_version,
                event.schema_sha256,
            ),
            "Extraction result differs from the eligible handoff",
        )
        require(result.record_id not in results, "Repeated record in paged handoff")
        results[result.record_id] = result
        if event.class_uid == 4001:
            check_network(item, payload, result, protocol_kinds)
        elif event.class_uid == 3002:
            require(
                type(event.event_time) is int
                and payload["time"] == event.event_time
                and result.observation is None
                and len(result.candidates) == 2
                and result.profile_ref.profile_id == "ocsf.authentication.logon",
                "Invalid OpenSSH occurrence or time",
            )
            candidates = {candidate.role: candidate for candidate in result.candidates}
            check_occurrence(
                item,
                candidates["authenticated_user"],
                "/user",
                "authenticated_user",
                "account",
                {"username": (payload["user"]["name"], "/user/name", False)},
            )
            check_occurrence(
                item,
                candidates["source_endpoint"],
                "/src_endpoint",
                "source_endpoint",
                "ip_address",
                {"ip": (payload["src_endpoint"]["ip"], "/src_endpoint/ip", False)},
            )
        else:
            require(
                event.class_uid == 5001,
                "Unsupported class appeared in evaluated dataset",
            )
            check_inventory(item, payload, result)
            observation_count += 1
        selection = (event.event_time, event.payload_sha256)
        if event.class_uid not in examples or selection < examples[event.class_uid][0]:
            examples[event.class_uid] = (selection, result)
        profile = result.profile_ref.profile_id
        profiles[profile] += 1
        statuses[result.status] += 1
        diagnostics.update(diagnostic.code for diagnostic in result.diagnostics)
        for candidate in result.candidates:
            require(
                candidate.ref_id not in occurrence_ids,
                "Participant occurrence was merged or repeated",
            )
            occurrence_ids.add(candidate.ref_id)
            kinds[candidate.candidate_kind] += 1
            roles[candidate.role] += 1
            profile_roles[profile][candidate.role] += 1
            profile_kinds[profile][candidate.candidate_kind] += 1

    require(
        results.keys() == ready_ids,
        "READY state and extracted record identities differ",
    )
    require(
        roles
        == {
            "source_endpoint": 129,
            "destination_endpoint": 100,
            "authenticated_user": 29,
            "inventory_subject": 2,
            "inventory_address": 2,
        }
        and len(occurrence_ids) == 262
        and observation_count == 2,
        "Baseline occurrence or observation count differs",
    )
    repeated_results = (
        extract_entities(item) for item in read_handoff(database, environment_id)
    )
    repeated = {result.record_id: result for result in repeated_results}
    with database.read_only() as connection:
        after = tuple(connection.iterdump())
    require(
        repeated == results and before == after,
        "Repeated extraction or SQLite snapshot changed",
    )
    return {
        "records": len(results),
        "statuses": statuses,
        "diagnostics": diagnostics,
        "profiles": profiles,
        "candidate_kinds": kinds,
        "candidate_roles": roles,
        "profile_roles": profile_roles,
        "profile_kinds": profile_kinds,
        "protocol_kinds": protocol_kinds,
        "observations": observation_count,
        "legacy_occurrences_with_stable_ids": 202,
        "canonical_entities_created": 0,
        "graph_writes": 0,
        "deterministic": True,
    }, {class_uid: result for class_uid, (_, result) in examples.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--allow-draft", required=True, action="store_true")
    args = parser.parse_args()
    if not all(
        path.is_file() for path in (args.sample, args.archive, TOOLKIT_EXECUTABLE)
    ):
        parser.exit(
            2, "BLOCKED: sample, archive and pinned Toolkit executable are required.\n"
        )
    worker = runpy.run_path(str(_VERIFIER))["verify"]
    environment = load_config(
        WORKSPACE_ROOT / "resources/source_registry/development.json"
    ).environment.environment_id
    with TemporaryDirectory(prefix="soc-int08b-") as folder:
        database_path = Path(folder) / "extraction.sqlite3"
        normalization = worker(
            args.sample,
            args.archive,
            database_path,
            attribution=False,
        )
        extraction, examples = verify(SQLiteDatabase(database_path), environment)
    sample_results = {}
    for class_uid, sample in examples.items():
        result = asdict(sample)
        result["mapping_ref"] = sample.mapping_ref.model_dump()
        sample_results[class_uid] = result
    print(
        json.dumps(
            {
                "status": "PASS",
                "normalization": normalization,
                "extraction": extraction,
                "examples": sample_results,
            },
            default=str,
            indent=2,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
