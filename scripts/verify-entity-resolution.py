"""Check INT.08C.2 against the real READY handoff with no identity approvals."""

import argparse
import json
import runpy
from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.resources import TOOLKIT_EXECUTABLE, WORKSPACE_ROOT
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.knowledge_graph.extraction import extract_entities
from soc_graphrag.modules.knowledge_graph.resolution import (
    load_policy_snapshot,
    prepare_policy_context,
    resolve_entities,
)
from soc_graphrag.modules.knowledge_graph.schema import ResolutionStatus
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.provisioning import load_config


def fixture_snapshot():
    # The evaluation pins an empty snapshot. It asserts no scope or issuer.
    manifest = b'{"schema_version":1,"as_of":"2026-12-13T00:00:00Z","policies":[],"registry_sha256":[],"artifacts":[]}'
    return load_policy_snapshot(
        manifest,
        approved_sha256=sha256(manifest).hexdigest(),
        policy_documents={},
        registry_documents={},
        evidence_artifacts={},
    )


def verify(database, environment, extraction):
    require = extraction["require"]
    extraction_summary, _ = extraction["verify"](database, environment)
    snapshot = fixture_snapshot()
    with database.read_only() as connection:
        before = tuple(connection.iterdump())

    def collect():
        result = {}
        with RawRepository(database).read() as reader:
            for item in extraction["read_handoff"](database, environment):
                upstream = extract_entities(item)
                context = prepare_policy_context(item, snapshot, reader.get_raw_record)
                resolved = resolve_entities(item, upstream, context)
                require(
                    resolved.raw_references
                    == tuple(raw.pin for raw in context.raw_evidence),
                    "Raw lineage changed",
                )
                require(
                    all(
                        (decision.ref_id, decision.role, decision.object_path)
                        == (occurrence.ref_id, occurrence.role, occurrence.object_path)
                        for decision, occurrence in zip(
                            resolved.decisions, upstream.candidates, strict=True
                        )
                    ),
                    "Resolution changed occurrence identity, role or path",
                )
                result[resolved.record_id] = resolved
        return result

    first = collect()
    require(first == collect(), "Resolution differed across the same pinned handoff")
    with database.read_only() as connection:
        require(before == tuple(connection.iterdump()), "Resolution changed SQLite")

    by_kind = Counter()
    reasons = Counter()
    legacy = set()
    inventory = set()
    authentication = set()
    for record in first.values():
        is_authentication = any(
            item.role == "authenticated_user" for item in record.decisions
        )
        for decision in record.decisions:
            expected = sha256(
                json.dumps(
                    [
                        1,
                        "EntityRef",
                        str(record.environment_id),
                        record.record_id,
                        decision.object_path,
                        0,
                    ],
                    separators=(",", ":"),
                    ensure_ascii=True,
                    allow_nan=False,
                ).encode()
            ).hexdigest()
            require(expected == decision.ref_id, "Stable occurrence identity changed")
            if decision.role == "inventory_address":
                inventory.add(decision.ref_id)
            elif is_authentication:
                authentication.add(decision.ref_id)
            else:
                legacy.add(decision.ref_id)
            by_kind[(decision.candidate_kind, decision.status)] += 1
            require(
                decision.status is ResolutionStatus.UNRESOLVED
                and decision.canonical_identity is None
                and not decision.evidence,
                "A candidate used a producer approval or repeated hint as identity evidence",
            )
            accepted_reasons = {
                "endpoint": {"SCOPE_EVIDENCE_MISSING"},
                "ip_address": {
                    "SCOPE_EVIDENCE_MISSING",
                    "SPECIAL_ADDRESS",
                },
                "device": {"DEVICE_UID_MISSING"},
                "account": {"ISSUER_UNVERIFIED"},
            }
            require(
                len(decision.diagnostics) == 1
                and decision.diagnostics[0]
                in accepted_reasons[decision.candidate_kind],
                "Wrong unresolved diagnostic",
            )
            reasons.update(decision.diagnostics)
    require(
        len(first) == 131
        and len(legacy) == 202
        and len(authentication) == 58
        and len(inventory) == 2
        and not legacy & inventory,
        "Wrong real handoff cardinality",
    )
    require(
        by_kind
        == {
            ("endpoint", "UNRESOLVED"): 192,
            ("ip_address", "UNRESOLVED"): 39,
            ("account", "UNRESOLVED"): 29,
            ("device", "UNRESOLVED"): 2,
        },
        "Resolution oracle differed",
    )
    return {
        "extraction": extraction_summary,
        "policy_snapshot_sha256": snapshot.reference.sha256,
        "resolution_by_kind": {
            f"{kind}:{status}": count
            for (kind, status), count in sorted(by_kind.items())
        },
        "unresolved_reasons": reasons,
        "legacy_occurrences_with_stable_ids": len(legacy),
        "inventory_address_occurrences": len(inventory),
        "authentication_occurrences": len(authentication),
        "canonical_targets": 0,
        "verified_cross_source_links": 0,
        "sqlite_unchanged": True,
        "deterministic": True,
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
    here = Path(__file__)
    extraction = runpy.run_path(str(here.with_name("verify-entity-extraction.py")))
    worker = runpy.run_path(str(here.with_name("verify-normalization-worker.py")))
    environment = load_config(
        WORKSPACE_ROOT / "resources/source_registry/development.json"
    ).environment.environment_id
    with TemporaryDirectory(prefix="soc-int08c2-") as folder:
        database_path = Path(folder) / "resolution.sqlite3"
        worker["verify"](
            args.sample,
            args.archive,
            database_path,
            attribution=False,
        )
        summary = verify(SQLiteDatabase(database_path), environment, extraction)
    print(json.dumps({"status": "PASS", **summary}, indent=2), flush=True)


if __name__ == "__main__":
    main()
