# KG.INT.01C — Synchronization Integration

## Status and scope

Implementation + focused local verification complete; live runtime projection NOT_RUN. Based on `soc_graphrag(3).rar`, `resources(6).rar`, `scripts(4).rar`, and exact B production files. The user's latest inventory confirms existing main SQLite migrations 0001–0010, integrity OK, zero raw/normalized/sync rows; Neo4j 5.26.34 Community, database `neo4j`, ID `D3476FF96A48F1AA899E368362DEEEBFAB68D9564D41DF714E5EB9924034ADC1`, exact v2.1 catalog, empty graph. No change to Docker Compose, SQLite migrations, Raw/Normalization Pipeline, source registry, or storage directories. No new persistent archive or snapshot journal. Do not deploy KG.RUNTIME.01. No automatic reset, DELETE or DROP.

## Complete files

- `backend/src/soc_graphrag/modules/knowledge_graph/runtime_sync_v21.py`: runtime projection adapter, checked target/ownership, deterministic policy pin, per-record projection and audit. Reuses A/B/C/D graph builders, B's RuntimeScopeReader and the existing INT.08 GraphSyncService and repository.
- `backend/src/soc_graphrag/modules/knowledge_graph/synchronization/service.py`: three calls now use overridable `_compatibility_pin()`; default v1 logic unchanged. Runtime subclass supplies its own pin. Other v1 service/repository/target logic unchanged.
- `backend/src/soc_graphrag/modules/knowledge_graph/retrieval_v21.py`: expose query scope, validation and budget hooks; existing EvidenceReader defaults unchanged. This is an intentional replacement of F's retrieval file, not a silent change to correlation rules.
- `backend/src/soc_graphrag/modules/knowledge_graph/runtime_retrieval_v21.py`: RuntimeEvidenceReader on same graph and SQLite, inherits retrieval methods, checks target ownership, ACK and per-event fingerprint. Source-scoped observed-value searches also support missing scope. No arbitrary Cypher, no LLM.
- `scripts/update-knowledge-graph.py`: active v2.1 CLI, uses existing finite worker `run_graph_sync_worker`. Legacy write/reproject commands are not exposed by this CLI. Existing legacy modules remain for historical tests.
- `scripts/init-graph-schema.py`: CLI defaults to v2.1 after cutover, existing explicit `--schema-version 1.0.0` retains B's catalog guard. DDL byte-for-byte unchanged. The helper `definitions()` retains legacy default for compatibility.
- `scripts/audit-kg-integration.py`: distinguish v1/v2 administrative marker counts, evidence counts vs total nodes. Read-only.
- `backend/tests/test_kg_int01c.py`: 16 synthetic-fixture tests on actual SQLite job/raw/normalized repositories and actual v2.1 mapper/resolver, transactional graph double. Imports fixture helpers from existing R.3 and D test files; do not overwrite those tests.
- `docs/kg_int01c_synchronization_integration.md`: this document.

## Runtime semantics

One finite job captures existing eligible normalized events for an explicit environment (optional source filter). The existing three tables `graph_sync_jobs`, `graph_sync_job_items`, `graph_projection_state` are reused. New eligible events arriving after job creation enter a subsequent incremental job, including UUIDs smaller than prior event IDs. No global 266-event capacity or full graph read for every write. Each Event is processed in its own transaction; one job may contain many Events. This trades write throughput for reuse of the reviewed per-event intent/ACK state machine. No streaming scheduler or automatic background polling in C. The user can run multiple jobs on demand; D will test the whole operational pipeline.

For verified DS.02 scope: use same Event IDs, Entity IDs, relationship IDs, observed-label semantics and fallback decisions. For ordinary unscoped log: preserve Event with mapped observed values and archived lineage, no shared Entity or edge. Malformed, unverified claimed scope, invalid raw evidence or unsupported normalized mapping: fail item; do not downgrade bad scope. No authoritative account/network namespace added. The eight accepted mapping revisions remain the supported input set. EC.03/04/05 remain BLOCKED. Missing scope does not permit cross-source identity merging.

`runtime-projection-2.1.0` is distinct from `replay-projection-2.1.0`; fingerprints and normalized lineage hashes intentionally change, including runtime policy pin. Entity/relationship identity version unchanged. `_read_record` validates the Event, ALL incident edges and endpoint properties; exact fingerprint and snapshot compared before accepting existing record, before transaction commit and after commit. Shared entity is checked against exact expected properties before MERGE. Append only; conflicting graph or same ID differing in content blocks job. No replacement, cleanup of old graph, migration of old projections, or repair of external drift. Explicit `verify-target` scans the graph, compares confirmed/unresolved fingerprints to SQLite and flags invalid shapes/orphans/untracked records; not performed per write. The existing local target-writer lock is reused, not a multi-host lock. Do not use external write clients or other owners.

The existing INT.08 `GraphSyncTarget` control node is retained, with marker_version=2 and policy_sha256. This is **one administrative node, NOT an Event or Entity, no incident edges**. A v1 marker parser rejects it. There is no new evidence node/edge type or new DDL constraint. For DS.02 expect **266 Event + 66 Entity + 1 administrative marker = 333 total nodes**, 437 edges; do not compare total node count including marker to the old isolated replay count of 332. FIX.06D/E/F replay-only writers/readback tools remain isolated test paths, not runtime main graph writers. Do not point them at this graph.

Existing SQLite `policy_sha256`/`policy_as_of` and compatibility fields are used for a deterministic implementation pin, not a claim of authoritative identity approval. `policy_as_of` fixed epoch 1970-01-01 is revision metadata, not log time. The pin includes code, graph mappings, compiled OCSF and optional replay plan. It is bound to the existing Neo4j database ID, target UUIDv4, owner and SQLite path by marker/SQLite binding. Use same plan and dataset on every run/resume/retry/audit for that target; select DS.02 plan at **first initialization** if DS.02 will be used. Supplying a different plan or changing pinned writer code after first initialization requires a separately reviewed upgrade; no silent rebinding. Code hashing normalizes module LF/CRLF. Mapping engine retains exact raw config digests. Finish Ruff/format fixes before creating first job/marker. No new policy artifact folder.

Durable job membership and desired fingerprint committed in existing SQLite before Neo4j transaction. Driver/commit/readback transport exceptions treated conservatively as COMMIT_UNKNOWN, no ACK; resume same intent, exact match returns UNCHANGED without extra MERGE; if absent, reapply same immutable event. Postcommit mismatch blocks. SQLite ACK atomic with projection state. Existing retry backoff/counts/exhaustion remain unchanged; after exhausted unknown intent only readback recovery, no blind write. Crash before SQLite ACK leaves PROJECTING/COMMIT_UNKNOWN; `resume` handles it. First target initialization also has durable intent; if lost reply, resume same job. Do not create another job while unresolved. A failed isolated invalid input can be retried explicitly; a successful retry is not a license to change policy. An empty job is possible, but no live projection is proven until actual data arrives.

## Retrieval API

Construct `RuntimeSyncService` with existing database, driver, mapping engine and same target DB ID/replay options. `RuntimeEvidenceReader(service, target_id, environment_id)` exposes existing five methods: `events`, `entities`, `entity_events`, `event`, `correlate`. Runtime events include MISSING_SCOPE and VERIFIED_REPLAY_SCOPE. Exact observed-value search requires source_id or verified scope; source restriction is textual observation, not identity. Entity query returns reviewed scoped identities. Each returned Event checked against durable SQLite ACK, compatibility and actual local graph fingerprint including incident edges. Reject unresolved sync intent/initialization while reading; uses same local lock and SQLite read snapshot. `verify-target` is needed for complete graph coverage and orphan/foreign checks; ordinary queries are not a whole-graph integrity proof. Offset pagination requires stable graph across calls; page size 1..50; per-call correlation/detail budgets 1000 (fail on overflow, no silent truncation), no total 266-event bound. Correlation rule implementation unchanged; DS.02 observation scope only. Read only, no API endpoint/LLM yet.

## Verification and first live use

Run focused tests in backend venv, Ruff and git diff check; full regression against B (1547 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtests PASS, exact 122 known failures/errors). Expected focused counts: C16 + A–F234 + B16 + R.3 11 with real dataset optional test enabled = 277 PASS. Do not alter baseline tests or hide failures. Local environment: C16 PASS; combined 276 PASS, 1 SKIP (optional R.3 actual dataset case). Test driver models transactions, not real Cypher. Missing Neo4j/Kafka drivers supplied by import-only shims outside package; no real transport. Full regression and Ruff NOT_RUN. Fixture 267 records above prior bound; actual Research scale not verified. Simulated rollback/lost response/ACK failure/process exit/reopened service/retry exhaustion, not actual OS kill or server crash in C.

Check main `scripts/init-graph-schema.py --database neo4j --schema-version 2.1 --check` and `scripts/audit-kg-integration.py --database neo4j` without writes. No need to recreate schema or migrate again. If graph or SQLite unexpectedly changed, audit before proceeding. Do not write a test graph to main using temporary archive: ownership binds to actual SQLite. The main archive is empty at last inventory, so first real runtime projection is part of KG.INT.01D with real ingestion. Do not mark live Cypher, 266 actual graph acceptance, or persistent recovery PASS from fixture tests. C can be accepted as implementation only pending D; no extra Docker container/workspace needed.

After D provisions DS.02 in the existing registry, archives raw logs with checked replay scope and commits normalized events (use the actual DS.02 plan and dataset, no temporary SQLite), these are the CLI commands in PowerShell 5.1. Do not execute first initialization before final code/policy and provisioning are ready. All operations use existing Settings and existing SQLite; omit --sqlite unless intentionally selecting another existing migrated archive. Reuse target UUID rather than generate again after first binding.

```powershell
cd D:\soc-graphrag
$py = 'backend\.venv\Scripts\python.exe'
$dbid = 'D3476FF96A48F1AA899E368362DEEEBFAB68D9564D41DF714E5EB9924034ADC1'
$target = [guid]::NewGuid().ToString() # ONLY before first binding; record value
$scopeArgs = @('--replay-plan','resources/source_registry/development-ds02-scopes.json','--replay-dataset','D:/SOC-Datasets/russellmitchell_development')
& $py scripts/update-knowledge-graph.py create --database neo4j --expected-database-id $dbid --target-id $target --environment-id 0e94a8d0-f33d-4732-a903-000000000001 --initialize-target @scopeArgs
# Save printed job.job_id. Do NOT run if create failed; inspect durable status/initialization intent.
$job = Read-Host 'Job ID from create output'
& $py scripts/update-knowledge-graph.py run --database neo4j --expected-database-id $dbid --job-id $job @scopeArgs
& $py scripts/update-knowledge-graph.py status --job-id $job --items
& $py scripts/update-knowledge-graph.py verify-target --database neo4j --expected-database-id $dbid --target-id $target @scopeArgs
```

Use `resume` instead of `run` for interrupted/unknown commit/initialization; `retry` only for explicit failed-item retry. Respect persisted retry deadlines; inspect status first. Subsequent `create` uses same target, environment and proof, WITHOUT `--initialize-target`. It selects only new eligible events; no replay of ACKed events. For ordinary sources without replay claims, same target policy can still project MISSING_SCOPE events; include proof args if that target was initialized with a plan. No new policy file or runtime folder. Store the target ID/job IDs in the verification report, never credentials.

C report files requested: `docs/kg_int01c_synchronization_integration_report.md`, `docs/kg_int01c_synchronization_integration_verification.json`. Distinguish fixture and live outcomes, existing main state and new code, every code difference and final hash. D will exercise actual existing Docker and SQLite pipeline, check exact 266/66/437 evidence graph plus 1 marker, 266 ACKs, new incremental records, query/CQ coverage and strict blocked rules. No claims of production continuous ingestion or performance from C alone.

## Package SHA-256 (before Codex formatting)

- `backend/src/soc_graphrag/modules/knowledge_graph/runtime_sync_v21.py`: `69d84ddded2e019d857c25db43bd10acbe5401fd29b16d96fd4c725f481bed62`
- `backend/src/soc_graphrag/modules/knowledge_graph/runtime_retrieval_v21.py`: `cad2a7d97e4b8f859a02c3326e66b4b779aac522d05b1387d0b7e84daac9a4d4`
- `backend/src/soc_graphrag/modules/knowledge_graph/synchronization/service.py`: `1eb7d801760aed633b5927b47e16d5551b49d1d208d641fa3ed14e60822d5dab`
- `backend/src/soc_graphrag/modules/knowledge_graph/retrieval_v21.py`: `a70f1ac55b0cab5726170fa90069c590c9b29f5fbbb8f8000b364f170a6a900c`
- `scripts/update-knowledge-graph.py`: `36b58bbb3727d924c29b8db18e5e4fe2468b3c8ac7223be271d6473991562a9e`
- `scripts/init-graph-schema.py`: `838b5662ac78f9ca6e5a59dc7b7e1d3a109fff29613a7c8390dc7e433be7ea44`
- `scripts/audit-kg-integration.py`: `838d9551ad43cc4bde059c3d13daf77c04792b161f6829a893c5fead85ec0ea4`
- `backend/tests/test_kg_int01c.py`: `cdad6df3ad2561d5f23c0969751e2c14ac9adb980d8fa1c0801025c0cfc2c4ad`

A–E, retrieval_rules_v21.py, compiled OCSF, v2.1 DDL and runtime_scope.py remain unchanged. Retrieval_v21.py changes only the overridable hooks, as tested by original F.
