# KG.INT.01B — Schema & Scope Integration

Status: implementation and local checks complete; live cutover NOT_RUN. No live inventory was supplied after KG.INT.01A. Do not run a destructive migration or activate graph v2.1 in the main worker from this package alone.

## Scope of changes

- Replace `scripts/init-graph-schema.py` from the latest `scripts(4).rar` with a version-aware CLI. Existing v1 default (`1.0.0`) stays for compatibility until INT.01C cutover. Explicit `--schema-version 2.1` selects the accepted `resources/graph_schema/v2.1.cypher`, checked against its accepted SHA-256. No DDL changes. v2.1 preflight checks exact names and definitions, owned indexes and foreign catalog, waits for ONLINE. `--check` performs no writes. `--apply` requires an explicit expected database ID and, if DDL is missing, an empty graph with only compatible existing catalog entries. A complete catalog is a no-op. Foreign or legacy catalog is rejected, even if there are zero nodes. The v1 CLI refuses v2.1 catalog objects. No DROP, DELETE, marker deletion, volume deletion or SQLite reset. DDL statements may individually commit; an interrupted compatible partial v2.1 catalog can be resumed on an empty target. Stop graph writers before applying DDL; the CLI does not lock external clients or guarantee concurrent DDL safety. This is not a conversion of graph content. A fully populated graph cannot be accepted on the basis of catalog alone.
- Add `backend/src/soc_graphrag/modules/normalized_storage/runtime_scope.py`. `RuntimeScopeReader` uses the existing `NormalizedEventRepository` and `RawRepository` with the existing SQLite path. It adds no database, migration, source config or storage service. The repository verifies the committed normalized event, ordered raw references, digest and environment. The reader checks raw bytes, length, metadata and archived source snapshot, then uses the existing `ReplayScopeReader` only if a trusted replay plan and dataset were explicitly supplied. It never reads current mutable registry configuration to change historical scope. Per-event or paged access; no total-event bound in the reader (page limits remain 1..100 from the existing repository). A rejected item raises `RuntimeScopeError`; a rejected item in a page stops the page, so C must use per-event job membership for isolated failures. Raw/storage exceptions remain errors. No silent downgrade of malformed claims to MISSING_SCOPE.
- Add `backend/tests/test_kg_int01b.py`. Uses real SQLite/raw repository and synthetic normalized-event fixtures from `test_kg08r3_scope_handoff.py`; script catalog checks use a scripted Session. The mapped new-log fixture uses the actual pinned mapping engine, not Toolkit or live normalization.

## Scope semantics

| Archived state | Result | Consequence |
|---|---|---|
| No `soc_identity_scope` on all refs | MISSING_SCOPE / ARCHIVED_SCOPE_ABSENT | Retain Event, raw evidence, observed values. Existing mapper/resolver produce FALLBACK_ONLY, no shared Entity or edge. |
| Claim on every ref and replay proof verifies | VERIFIED_REPLAY_SCOPE, original R.3 proof unchanged | Use exact existing DS.02 identity semantics. |
| Claim without plan/dataset | RuntimeScopeError: REPLAY_SCOPE_PROOF_REQUIRED | No projection until proof supplied. |
| Claim on only some refs | RuntimeScopeError: MIXED_ARCHIVED_SCOPE_CLAIMS | No partial verified identity. |
| Invalid claim, wrong partition/binding/digest, corrupted raw/ref | Error | No projection. |

`RawScopeEvidence` for MISSING_SCOPE has empty dataset_record_ids, actual raw digest, archived source snapshot digest, client and binding; this is lineage, not an identity assertion. `RuntimeScopeReader` does not introduce source-local or authoritative identity keys. If ordinary new logs need shared entities, operator-verified namespace/sensor/host semantics must be specified before widening the identity contract; do not synthesize DS.02 tokens from source ID, host text or current registry. Only the five classes/eight source mapping revisions already supported by FIX.06B remain supported. No new authoritative account or network scope; EC.03/04/05 remain blocked.

```python
from soc_graphrag.modules.normalized_storage.runtime_scope import RuntimeScopeReader
from soc_graphrag.modules.knowledge_graph.resolution_v21 import ScopedIdentityResolver, ObservationPolicy

reader = RuntimeScopeReader(database, replay_plan=plan, replay_dataset=dataset)
# Or RuntimeScopeReader(database) for sources with no archived replay claim.
item = reader.read_graph_event(event_id, environment_id)
if item is not None:
    preview = ScopedIdentityResolver(engine, policy=ObservationPolicy.DS02_OBSERVED_LABEL).resolve(item)
```

`database`, `plan`, `dataset`, `event_id`, `environment_id`, `engine` are actual instances from existing configuration/repositories. Preview is not writable. FIX.06D/E/F still reject or filter non-replay events and retain their original bounded contract. Do not simply connect `RuntimeScopeReader` to the isolated snapshot writer or remove its safety checks. INT.01C must build a per-event projection contract that admits valid MISSING_SCOPE Event/fallback, rejects failed scope, and uses durable jobs in existing SQLite; update retrieval filtering/budgets before claiming new events queryable. No worker integration yet.

## Verification on Windows

Use existing compose and root `.env`, existing data folder. Do not deploy KG.RUNTIME.01. No new Docker volume or outside workspace.

1. Run `backend\.venv\Scripts\python.exe -m pytest backend/tests/test_kg_int01b.py backend/tests/test_kg08r3_scope_handoff.py -q`; then A–F focused and Ruff on changed Python files. Compare full regression with F (1531 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtests PASS; 122 known failures/errors). Do not alter old fixtures merely to force pass. Test file depends on existing R.3 synthetic fixture helpers `_archive`, `_store`, `case`; if missing or changed, report and adapt tests to the same contract, do not alter runtime logic to fit fixtures.
2. Confirm v1 worker/writer is stopped for inventory. Run previous A audit `backend\.venv\Scripts\python.exe scripts/audit-kg-integration.py --database neo4j`; save output with actual SQLite/Neo4j state. Do not include credentials. Run the new script in read-only mode:

```powershell
backend\.venv\Scripts\python.exe scripts/init-graph-schema.py --database neo4j --schema-version 2.1 --check
```

If v1 catalog, foreign objects, missing schema or a mismatched definition is reported, retain output. Do not drop anything or reset SQLite. If existing graph/catalog is empty and no legacy pending state needs handling, an approved apply can use `--schema-version 2.1 --apply --expected-database-id <actual-id>` on that same database, followed by `--check` (substitute real ID; do not literally pass angle-bracket placeholder). However, wait for C integration/cutover plan before switching the main graph catalog while the active worker still uses v1. If v1 catalog or data exists, prepare backup/rebuild/reconcile plan from inventory and obtain approval; no automatic migration here. Real DDL behavior was already established in FIX.06A; new CLI preflight not yet exercised against live Neo4j.
3. In the existing FIX.05E verification harness, optionally run RuntimeScopeReader on the same DS.02 checked archive and compare every resulting scope with ReplayScopeReader, all 266. Keep raw/normalized rows unchanged. Verify separate ordinary unscoped input retains Event and observed fields at preview; no Neo4j write. A new log carrying an old DS.02 claim must be rejected unless its dataset proof matches. Record outcome, exact reasons, and catalog check. Do not modify accepted A–F modules or DDL. Do not run the v1 writer against v2.1 or call the v2.1 replay writer a general runtime worker.

## Local results

Python 3.13.5, latest three uploaded archives from A audit, pinned compiled OCSF and accepted A–F implementation. 16 new tests PASS; 234 A–F tests PASS; 10 R.3 tests PASS, 1 optional real DS.02 test SKIP (dataset not supplied to this local run). Total 260 PASS, 1 SKIP. Actual SQLite fixtures for scope, scripted Neo4j catalog; temporary import-only shims for missing Neo4j and confluent_kafka (not bundled). No Kafka or Neo4j transport ran. The older test tree is the available archived copy, not the latest Windows test tree. Full regression, Ruff and live inventory/cutover NOT_RUN. Existing 122 baseline issues are not fixed. Production graph and SQLite were not touched. This package changes only the init CLI and adds reader/tests/docs. No compose/.env changes, no new persistent directory. B can be locally tested now; schema cutover remains blocked until actual inventory and approval where necessary. C is the next implementation stage; do not claim production readiness or that B has created a live graph.
