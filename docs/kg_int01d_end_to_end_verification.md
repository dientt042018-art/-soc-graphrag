# KG.INT.01D — End-to-End Verification

**Status:** verifier and replay harness prepared; actual main-stack run NOT_RUN. No production module changed. Use only the existing `soc-graphrag-dev` Docker project, SQLite `data/metadata/soc-graphrag.sqlite3`, and Neo4j `neo4j` (v2.1). Never run `down -v`, delete nodes, reset offsets, create a parallel archive, or replay the fixture-based FIX.05E harness into main. Stop on discrepancies; retain data and receipts for diagnosis.

## 1. Acceptance scope

The latest C report confirms migrations 0001–0010, an empty raw/normalized archive and sync state, Neo4j 5.26.34 Community database ID `D3476FF96A48F1AA899E368362DEEEBFAB68D9564D41DF714E5EB9924034ADC1`, exact v2.1 catalog and no marker/data. C's runtime logic was tested with a graph driver double. D runs actual HTTP gateway, Kafka, raw consumer, normalization worker with actual OCSF Toolkit, finite graph jobs and RuntimeEvidenceReader. No new schema, storage, or worker. The initial 265 records and one held-out Flow together are exactly DS.02 Development (266). Send one of the initial messages again with the same stable message ID to test raw deduplication and an empty incremental graph job. The deliberate split tests a real new eligible Event, rather than trying to insert fabricated log data. All data is retained in existing project stores at the end.

The helper `scripts/verify-kg-runtime.py` is a narrow HTTP replay/verification client for DS.02; it does not replace the separate Log Replay Simulator application. Latest simulator source was not provided. This client builds ExternalMessage using actual reviewed server contract, 17 source bindings, raw bytes from provenance offsets, and the original Simulator SSH time pack. It uses the same HTTP boundary, not direct Kafka insertion. Therefore a PASS demonstrates the real backend HTTP-to-graph path; it does not claim to test the Simulator UI. Its only intentional write modes are `send` (short-lived client credential via existing registry service, HTTP, new receipt ledger) and explicitly opted-in `fault-before-ack` (runs one ordinary graph job with a controlled process exit). `archive`/`verify`/`broker`/`plan` do not write application stores. Logs/ledger contain no credentials. Credential is revoked in `finally` on normal/handled termination; expiry limits exposure after an abnormal exit. Do not start unrelated senders or writers during acceptance. `send` does NOT automatically retry unknown HTTP outcomes: reconcile broker and receipts before any retry, no reset or silent count correction.

**Identity distinction:** FIX.06 harness assigned processing_run_id/processing_unit_id from fixture values and dataset record path. Normalization worker actually uses raw UUID and persisted processing identity (UUIDv4 run, raw UUID unit). Thus live Event UUIDv5 and relationship IDs need not equal F's UUIDv5/relationship IDs. Verify exact raw lineage, compare every live graph row to the live handoff projection; compare Entity IDs to F exactly; reconstruct F relationship IDs using live edge role, field path, Entity ID and F's Event ID for that original dataset record. Compare match sets by dataset record IDs. Do not force fixture identities into the worker. Runtime policy/fingerprint differs from F by design. Require all 265 existing live Event IDs, edges and fingerprints unchanged after the new Event and duplicate/restart.

## 2. Preflight (PowerShell, project root)

Run the commands one block at a time; on nonzero exit STOP. In PowerShell 5.1 external nonzero exit is not necessarily a terminating error, so check `$LASTEXITCODE` after each external command. Finish lint/formatting before any target initialization (runtime policy pins code). Do not run v1 worker. Use actual `resources/source_registry/development-ds02*.json` and original `D:/soc-log-replay-simulator/resources/datasets/russellmitchell-sample/records.jsonl` (digest-bound time context). If paths differ, use actual path, do not invent calendar metadata. Exact accepted F audit (`fix06f_kg_query_audit.json`) SHA256 `dc614d2dc90a3a52d26f847cb4d54e4fee5bec002e0f08b38674aed74999c6f2` is required. If not in `docs`, restore the previously accepted file or give its real path; do not regenerate the baseline.

```powershell
cd D:\soc-graphrag
$py = 'backend\.venv\Scripts\python.exe'
$dataset = 'D:/SOC-Datasets/russellmitchell_development'
$pack = 'D:/soc-log-replay-simulator/resources/datasets/russellmitchell-sample/records.jsonl'
$common = @('--dataset',$dataset,'--ssh-pack',$pack)
$plan = 'resources/source_registry/development-ds02-scopes.json'
$scope = @('--replay-plan',$plan,'--replay-dataset',$dataset)
$db = 'data/metadata/soc-graphrag.sqlite3'
$dbid = 'D3476FF96A48F1AA899E368362DEEEBFAB68D9564D41DF714E5EB9924034ADC1'
$graph = @('--database','neo4j','--expected-database-id',$dbid)
$envId = '0e94a8d0-f33d-4732-a903-000000000001'
$baseline = 'docs/fix06f_kg_query_audit.json'
$env:SOC_TEST_DS02_DEVELOPMENT = $dataset
& $py -m pytest backend/tests/test_kg_int01d.py -q
& $py scripts/verify-kg-runtime.py plan @common
& $py scripts/init-graph-schema.py --database neo4j --schema-version 2.1 --check
& $py scripts/audit-kg-integration.py --database neo4j
```

Ruff on new Python files, git diff check, 285 focused tests (C/B/A–F/R3 and D8), full regression compare exact prior 122 failures/errors. No rewrite of pinned runtime modules to force results. Existing C report full 1563 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtests. Confirm empty graph/archive before first D run; if not empty, stop and inventory, do not reset. Start existing compose if needed. Verify topic (existing script requires PowerShell 7):

```powershell
docker compose up -d
docker compose ps
pwsh -NoProfile -File scripts/init-kafka-topics.ps1
& $py scripts/verify-kg-runtime.py broker
```

Before first send require `low=high=0` for every partition and committed `null` or 0. If topic has previous records or stale offsets, do not set bootstrap blindly and do not delete topic/group; report actual state for separate reconciliation. Topic identity is read from broker; use verified cluster ID and topic incarnation, not guessed values. Confirm configured API port (default 8000) and only existing intended `.env`/settings. Never print `.env` or API keys.

## 3. Register DS.02 in existing SQLite

Keep original 3 sources/bindings. DS.02 adds 17 sources and 17 bindings, reuses environment/client; expected 34 additions, 2 unchanged, then 17 scope updates. Dry-run before apply, separate verified backups using existing scripts.

```powershell
& $py scripts/provision-sources.py --config resources/source_registry/development-ds02.json --expect-database $db --dry-run
& $py scripts/provision-sources.py --config resources/source_registry/development-ds02.json --expect-database $db --backup "data/metadata/before-ds02-sources-$(Get-Date -Format yyyyMMdd-HHmmss).sqlite3"
& $py scripts/provision-source-scopes.py --dataset $dataset --plan $plan --expect-database $db
& $py scripts/provision-source-scopes.py --dataset $dataset --plan $plan --expect-database $db --apply --backup "data/metadata/before-ds02-scopes-$(Get-Date -Format yyyyMMdd-HHmmss).sqlite3"
```

## 4. Start existing components

Separate terminals at `D:\soc-graphrag`. In terminal 1, actual FastAPI gateway:

```powershell
backend\.venv\Scripts\python.exe -m uvicorn soc_graphrag.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Terminal 2, raw worker. Fill environment values from the `broker` JSON **only after** confirming the empty topic/group and empty raw archive above. The script will not derive settings by guessing.

```powershell
$env:SOC_RAW_WORKER_CLUSTER_ID = Read-Host 'Verified cluster_id'
$env:SOC_RAW_WORKER_TOPIC_ID = Read-Host 'Verified topic_incarnation'
$env:SOC_RAW_WORKER_ALLOW_BOOTSTRAP = 'true'
backend\.venv\Scripts\python.exe -m soc_graphrag.worker
```

Bootstrap is a deliberate first-start opt-in for empty partitions with no receipt history; worker verifies broker identity/offset anchors and fails closed. On subsequent runs use the same identity and committed offsets, with bootstrap disabled after all partitions have durable history. Do not create a new consumer group or bypass worker recovery. Terminal 3:

```powershell
backend\.venv\Scripts\python.exe -m soc_graphrag.worker.normalization_worker --allow-draft
```

Explicit `--allow-draft` required for current reviewed mappings. Observe startup/readiness and normalization results; no test bypass or raw insertion. If Toolkit, parser, mapping, state or authorization fails, collect diagnostics and stop instead of marking stage PASS. Worker is finite per record and polls available queue; it may take time to drain.

## 5. Initial 265 records and real graph job

In control terminal (variables from section 2):

```powershell
& $py scripts/verify-kg-runtime.py send @common --phase initial --output docs/kg_int01d_initial_http.jsonl
& $py scripts/verify-kg-runtime.py archive @common --count 265 --ledger docs/kg_int01d_initial_http.jsonl --output docs/kg_int01d_initial_archive.json
```

Archive verifier expects all 265 HTTP 202 receipt coordinates have durable ARCHIVED receipts, exact raw bytes, Kafka committed=end, normalized READY and verified archived scope. If worker hasn't drained yet, output is not created; inspect and repeat **archive** check after drain, not `send`. Do not send again just because archive check failed. Stop normalization/raw workers gracefully once drained if necessary to ensure stable verification; restart same workers for next phase. No other writes during graph audit.

```powershell
$target = [guid]::NewGuid().ToString() # Generate exactly once before first target binding; record it.
& $py scripts/update-knowledge-graph.py create @graph @scope --target-id $target --environment-id $envId --initialize-target
$job = Read-Host 'Initial job.job_id from successful create output'
& $py scripts/update-knowledge-graph.py run @graph @scope --job-id $job
& $py scripts/update-knowledge-graph.py status --job-id $job --items
& $py scripts/verify-kg-runtime.py verify @common --count 265 --ledger docs/kg_int01d_initial_http.jsonl --target-id $target --expected-database-id $dbid --baseline $baseline --output docs/kg_int01d_initial_graph.json
```

Expected 265 confirmed, no pending, exact projection and readback; record all counts, IDs, fingerprints. If target init interrupted, resume same job per C. Do not generate a new target ID on retry or change pinned code/plan. Retain original job ID, target ID, stdout and report. The initial graph may have fewer entities/edges and different correlation matches than full F; do not demand the full counts until the held-out record arrives.

## 6. Real incremental Event and optional controlled process interruption

With the same API, raw and normalization worker configuration, send only the held-out Flow:

```powershell
& $py scripts/verify-kg-runtime.py send @common --phase incremental --output docs/kg_int01d_incremental_http.jsonl
$ledgers = @('--ledger','docs/kg_int01d_initial_http.jsonl','--ledger','docs/kg_int01d_incremental_http.jsonl')
& $py scripts/verify-kg-runtime.py archive @common @ledgers --output docs/kg_int01d_full_archive.json
& $py scripts/update-knowledge-graph.py create @graph @scope --target-id $target --environment-id $envId
$job2 = Read-Host 'New single-item job.job_id from successful create output'
```

Expected exactly one PENDING item; same target and policy. Use normal `run` OR controlled recovery test (not both before resume). Controlled test is intentionally opt-in, only in project development database after 265 verified ACKs and one new ready Event. The helper refuses other job membership/state. It wraps the one process's `state.acknowledge` **in memory**; actual graph writer performs real Neo4j transaction and postcommit readback. Immediately before SQLite ACK, validates persisted `PROJECTING` and desired fingerprint, prints sentinel and calls `os._exit(86)`. No production file edited. This is a controlled process exit, not a real power loss/network failure. Do not use this test on another job or target. If guard fails or exit differs, stop and inspect durable status. Do not repeatedly inject fault.

```powershell
& $py scripts/verify-kg-runtime.py fault-before-ack @common @ledgers --target-id $target --expected-database-id $dbid --baseline $baseline --job-id $job2 --previous docs/kg_int01d_initial_graph.json --allow-process-exit
# EXPECT EXIT 86 and sentinel neo4j_commit_readback=PASS, sqlite_ack=NOT_WRITTEN.
& $py scripts/update-knowledge-graph.py status --job-id $job2 --items
& $py scripts/update-knowledge-graph.py verify-target @graph @scope --target-id $target
# Before resume: pending=1 (nonzero exit expected), confirmed=265, present=266; no unexpected findings.
& $py scripts/update-knowledge-graph.py resume @graph @scope --job-id $job2
& $py scripts/update-knowledge-graph.py status --job-id $job2 --items
```

Normal alternative: `& $py scripts/update-knowledge-graph.py run @graph @scope --job-id $job2`. In either case verify 266 ACKs; if recovery option used, require one item PROJECTED/UNCHANGED with same desired fingerprint (or explicitly record actual recovery outcome and why), no extra graph data. No claim recovery live PASS if ordinary run only. C fixture tests already cover modeled failure cases; D tests actual commit/ACK gap.

```powershell
& $py scripts/verify-kg-runtime.py verify @common @ledgers --target-id $target --expected-database-id $dbid --baseline $baseline --previous docs/kg_int01d_initial_graph.json --output docs/kg_int01d_incremental_graph.json
```

Expected 266 raw, 266 normalized, 266 Event, 66 Entity, 1 administrative GraphSyncTarget, 437 relationships, 266 ACK, 0 pending; 256 VALID + 10 VALID_WITH_WARNINGS. Check 24 fallback and 9 isolated Event. Entity IDs equal F; semantic relationship keys rekeyed into F IDs equal F; runtime Event IDs and fingerprints remain distinct from F. 60 seeds, 31 identifier matches (EC.01=9, EC.02=22) + six observation candidates EC.03-O; strict EC.03/04/05 BLOCKED. No assertion of attack detection accuracy.

## 7. Duplicate, zero-member job and restart

Send one identical message with same stable logical ID (credential may differ, raw identity and immutable fields unchanged). Expect 267 HTTP acceptances overall, 266 archived + 1 DUPLICATE receipt, 266 normalized records, no quarantine, no extra Event. Recheck ledger/offsets. Then create a further incremental job using same target and plan; expect zero selected items. Run only if queued, then status. Verify graph unchanged and ACK count 266. Stop API and workers gracefully after archive drains. Stop and start existing Neo4j container (not `down -v`) and rerun verifier in fresh Python process with same target and same database ID. Keep data/volume for GraphRAG. Do not change Neo4j version or code pin between calls.

```powershell
& $py scripts/verify-kg-runtime.py send @common --phase duplicate --output docs/kg_int01d_duplicate_http.jsonl
$allLedgers = $ledgers + @('--ledger','docs/kg_int01d_duplicate_http.jsonl')
& $py scripts/verify-kg-runtime.py archive @common @allLedgers --output docs/kg_int01d_duplicate_archive.json
& $py scripts/update-knowledge-graph.py create @graph @scope --target-id $target --environment-id $envId
$job3 = Read-Host 'Empty job.job_id from successful create output'
& $py scripts/update-knowledge-graph.py status --job-id $job3 --items
# If QUEUED, execute and confirm 0 projected items; otherwise inspect status.
& $py scripts/update-knowledge-graph.py run @graph @scope --job-id $job3
& $py scripts/verify-kg-runtime.py verify @common @allLedgers --target-id $target --expected-database-id $dbid --baseline $baseline --previous docs/kg_int01d_incremental_graph.json --output docs/kg_int01d_final_graph.json
```

After graceful stop of all Python components:

```powershell
docker compose stop neo4j
docker compose up -d neo4j
docker compose ps
# Wait until Neo4j reports healthy, then fresh Python process:
& $py scripts/verify-kg-runtime.py verify @common @allLedgers --target-id $target --expected-database-id $dbid --baseline $baseline --previous docs/kg_int01d_final_graph.json --output docs/kg_int01d_restart_graph.json
& $py scripts/audit-kg-integration.py --database neo4j
```

## 8. Deliver actual acceptance evidence

Return `docs/kg_int01d_end_to_end_verification_report.md`, `docs/kg_int01d_end_to_end_verification.json` (aggregate phase status, source/policy pins, broker identity, offsets, target UUID and job IDs, recovery sentinel/actual before/after ACK state, focused/full regression, every error and code change) and the generated HTTP ledgers and archive/graph reports. Record actual outcomes; do not hardcode expected values as results. Confirm exact graph and archive survive restart, with original registry entries preserved (20 sources, 20 bindings if provisioning baseline matched). No main cleanup. GraphRAG uses RuntimeEvidenceReader with same RuntimeSyncService, existing SQLite, same target UUID, env and plan; graph sync remains finite/on-demand. No claim Research scale, continuous scheduler, authoritative network/account identity, arbitrary new mapping support, actual simulator UI, or general production readiness. Keep 122 baseline failures separately tracked.

## 9. Local package checks

New verifier and eight tests only, no existing production file replaced. Tested actual DS.02 archive bytes and provenance, synthetic digest-bound SSH context fixture (not genuine Simulator metadata), request validation, split membership, pagination, rekeying, 265 archived/normalized fixture joins in real temporary SQLite, and negative mismatched receipt. 8/8 new tests; 285/285 combined A–F/B/C/R.3/D focused tests with actual DS.02 optional R.3 case. The older archived test tree plus accepted production sources and C package were used. Import-only Neo4j/Kafka shims used locally; no transport, Toolkit, actual Cypher, fault injection or Docker restart run here. Ruff and full regression not run locally. Original Simulator time pack and exact Windows running environment not available here. The local fixture is not copied into operational data or bundled. The live package must pass before accepting D.
