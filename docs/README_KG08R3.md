# KG.08R.3 — Metadata Handoff

## Implementation

Requires KG.08R.2 (including `scope.py` and `development-ds02-scopes.json`).
This package adds two files; it does not replace any existing production file.

- `backend/src/soc_graphrag/modules/normalized_storage/scope_handoff.py`
- `backend/tests/test_kg08r3_scope_handoff.py`

Graph Handoff already carries raw references; archived RawRecord contains SourceSnapshot, including `source_config`. The accessor `ReplayScopeReader` verifies the operator-selected DS.02 plan and dataset once, indexes raw SHA-256 by partition, then uses the existing integrity-checked paginated Graph Handoff and reads the referenced archived RawRecord(s). It verifies the environment, source, client, binding, external source ID, producer, exact scope metadata, reference and raw digest, and membership in the declared dataset partition. Scope is returned alongside the original Handoff item; neither payload nor existing contract changes. No SQL migration, extra graph nodes, new registry, or current-source-config lookup is needed.

Use an explicitly trusted operator plan; the checks verify consistency with that plan, not the real-world truth of an account or sensor identity. The snapshot digest in evidence is a canonical JSON fingerprint calculated during handoff, not a digital signature or a pre-existing archive attestation. `dataset_record_ids` are candidates with matching raw SHA-256 in the declared partition; identical raw bytes alone cannot distinguish occurrences. A digest shared across different partitions is rejected. The accessor requires trusted SQLite/raw storage. It is not designed to defend against an attacker who controls the entire database and the trusted plan.

Statuses:
- `VERIFIED_REPLAY_SCOPE`: matches archived snapshot, plan and dataset partition; only fields applicable to that producer are returned.
- `MISSING_SCOPE`: no archived assertion or outside the selected plan; no derived scope returned.
- `REJECTED_SCOPE`: inconsistent reference, archived metadata, binding or partition; no derived scope returned.
- Existing repository/raw integrity and storage exceptions remain errors, not successful scope results.

If multiple raw references exist, all must be consistent with the same assignment; a missing or conflicting reference cannot yield a partial verified scope. The normal handoff and the scope raw lookup use separate read-only transactions, relying on immutable archived raw rows (existing SQLite triggers). Scope is resolved from stored snapshots, never backfilled from the current registry. `resolve(item)` and `resolve_page(page)` require items/pages produced by the existing checked Handoff APIs; `read_graph_events(...)` obtains these through the repository. No automatic change to existing Graph Extraction or Projection consumers is made in this step.

## Usage

From the repository root, with a trusted Development dataset and a DB containing archived normalized records from the corresponding DS.02 sources:

```python
from pathlib import Path
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.source_registry.scope import load_scope_plan
from soc_graphrag.modules.normalized_storage.scope_handoff import ReplayScopeReader

plan = load_scope_plan(Path('resources/source_registry/development-ds02-scopes.json'))
reader = ReplayScopeReader(
    SQLiteDatabase(Path('path/to/temporary.sqlite3')),
    plan,
    Path('D:/SOC-Datasets/russellmitchell_development'),
)
page = reader.read_graph_events(plan.environment_id, limit=50)
for item in page.items:
    print(item.handoff.event.event_id, item.scope.status,
          item.scope.sensor_scope, item.scope.host_scope,
          item.scope.account_observation_scope)
# Continue with after_event_id=page.next_after_event_id until None.
```

## Verification

```powershell
cd D:\soc-graphrag
$env:SOC_TEST_DS02_DEVELOPMENT = 'D:\SOC-Datasets\russellmitchell_development'
backend\.venv\Scripts\python.exe -m pytest backend/tests/test_kg08r3_scope_handoff.py backend/tests/test_kg08r2_source_scopes.py -q
```

In the extracted source snapshot, using actual migration 0010 from FIX05D, Python 3.13 and temporary SQLite: 11 new tests and 8 KG.08R.2 tests passed (19 total). The optional dataset case used all 266 original raw slices and real authorization, envelope, RawRepository persistence and NormalizedEventRepository storage/handoff. It inserted synthetic normalized-event fixtures conforming to the 0010 technical persistence contract: it did **not** normalize those 266 records with the real Parser/Mapping/Toolkit. It observed 266 verified replay scopes, 83 sensor scopes, 183 host scopes, 87 account observation scopes. Integrity/FK checks passed. The native confluent_kafka dependency was unavailable; the local test runner substituted import-only symbols that raise if native client instantiated. No Kafka or Neo4j service was invoked. The import shim is not shipped; run the tests with the actual backend dependencies on Windows. Full regression and Ruff were not executed here.

## Codex integration acceptance

1. Confirm KG.08R.2 actually installed and validated. Use a temporary SQLite with all migrations. Provision 17 actual DS.02 source/binding IDs from `development-ds02.json`; verify_dataset and apply_scopes before new authorization/envelopes. Do not reuse the old FIX.05E random fixture source IDs with this plan or substitute a provenance host directly for a scope. Use trusted OpenSSH Time Context by raw digest as in FIX.05E.
2. Adapt the verification harness (not production pipeline) to use those real DS.02 source bindings, archive actual 266 records, run real normalization and Toolkit, store via normal service, read actual committed Graph Handoff then resolve scope. Check 266 READY/STORED/HANDOFF and replay, 83 sensor, 183 host, 87 account observation, zero invented authoritative namespace/network scope, 0 new warnings. Confirm no raw/event/payload/provenance changes by the reader. Validate negatives, including wrong source/binding, old snapshot, wrong partition/digest, cross-partition duplicate and missing scope. Do not insert synthetic normalized events as the acceptance proof for the real pipeline.
3. Run targeted tests, full regression vs exact 122 baseline IDs/statuses, and Ruff. Report added failures separately. No commit or main DB mutation. Do not implement EC rules or Graph v2. Produce `docs/kg08r3_metadata_handoff_report.md` and `docs/kg08r3_metadata_handoff_verification.json`.

EC.01/02 still require Flow ID/tuple/time checks. EC.03 requiring an authoritative account namespace remains BLOCKED: account_observation_scope only supports comparing observed account labels in a replay host partition. KG.08R.4 must distinguish these semantics and must not force 37/37 if the rules/evidence do not justify it.
