# INT.09B — Graph Query Service

## Purpose and status

Add the two missing graph retrieval operations to the accepted RuntimeEvidenceReader. Use the existing graph, SQLite, driver, target UUID, environment and replay plan. No LLM, planner, vector index, public API, new database, migration, or writer. INT.09A was delivered but its live acceptance report has not been supplied. B is independent of A's storage API; it does not declare A accepted. No production file from KG.INT.01D is replaced.

Accepted D: 266 Event, 66 Entity, 437 relationships, one administrative marker; target `60a50675-09bb-453e-9d62-1025f7c16aff`, environment `0e94a8d0-f33d-4732-a903-000000000001`, Neo4j ID `D3476FF96A48F1AA899E368362DEEEBFAB68D9564D41DF714E5EB9924034ADC1`, policy `e44339243b16d178f3dea9f6ebf74d3183cb6e1d99000870599e263a19f528c4`. D report digest `735ef1c5bd7f0b8db2cd0fe31b77cac422cae1fc59a3e4f03698737ee2d6748d` verified against uploaded original and D aggregate report. All 13 writer module hashes (LF-normalized) locally match D compatibility. Read paths must retain accepted target policy. No new scope or identity semantics.

## Production code

Only one new business file: `backend/src/soc_graphrag/modules/evidence_access/graph.py`.

`GraphQueryService` extends `RuntimeEvidenceReader`, using the same constructor `(service: RuntimeSyncService, target_id, environment_id)`. It inherits `events`, `entities`, `event`, `entity_events`, and `correlate` unchanged. The new subclass uses the existing `_read`, `_event`, `_entity`, `_rows`, page validation and target ownership checks. `_read` acquires the existing local writer lock, checks SQLite binding, unresolved intents and marker/policy, then performs a Neo4j managed read with a SQLite read snapshot. Each returned Event is validated against its durable ACK and recomputed graph fingerprint, including incident edges. No direct unchecked reader for LLM.

### New operations

```python
from soc_graphrag.modules.evidence_access.graph import EventFilter, GraphQueryService

q = GraphQueryService(service, target_id, environment_id)
# Existing methods unchanged:
page = q.events(class_uid=3002, limit=20)
detail = q.event(page['items'][0]['props']['record_id'])
# Example: follow an Entity from detail (if any)
if detail['relationships']:
    eid = detail['relationships'][0]['entity_props']['entity_id']
    expansion = q.expand_entity(eid, role='HAS_ACCOUNT',
                                filters=EventFilter(class_uid=3002), limit=20)
    count = q.aggregate_events(entity_id=eid, role='HAS_ACCOUNT', group_by='source_event_type')
summary = q.aggregate_events(group_by='class_uid')
```

The example role only returns matches if the chosen Entity has that role. To traverse from an Event to its outgoing occurrences, use the existing `event` method; the return contains the actual edge properties and IDs. No new traversal engine, and no recursion in B. INT.10 will choose next steps.

`EventFilter` has exactly the same nine filter semantics as existing `events`: class_uid, source_event_type, source_id, scope, start_ms, end_ms, status_id, observed_ip, observed_account. Time bounds inclusive. If time is missing, a bounded-time query does not match it. Observed-value filters require explicit source or verified scope and are text observations, not identity equality. Values bound as Cypher parameters; all query fragments static. Role and grouping use allowlists. Filtered selection is applied in Neo4j before DISTINCT/pagination. Exact Entity ID, not its display name. `expand_entity` returns `items`, `truncated`, `next_offset`, `order_requires_stable_target`, plus `seed` (entity properties or None). Empty seed and empty page of known seed are distinct; no result outside the bound environment. Deduplication is per Event, not per occurrence. Ordering follows existing reader (record time, then record_id). Page size 1..50; lookahead checks one additional Event. For a role-specific expansion the actual relationship occurrences can be read using `event`. Correlation rules remain unchanged (EC.01, EC.02, EC.03-O forward only; strict EC.03/04/05 blocked).

### Aggregation

`aggregate_events(filters=None, group_by=None, entity_id=None, role=None, max_events=1000)` selects matching projected Events and verifies them inside one managed read, then counts them in Python. Optional Entity and role narrow the set; DISTINCT avoids duplicate Event counts due to multiple relationship occurrences. Group fields: class_uid, source_event_type, source_id, status_id, scope_status. Null stays null, not zero or unknown label; order deterministic. Result fields: count, group_by, groups (value/count), seed, complete, coverage=`MATCHING_PROJECTED_EVENTS`. Group counts sum to count if grouping supplied. `seed=None` with an explicit entity_id means no visible seed, not evidence that it does not exist elsewhere. With no group_by, groups is empty. This is an exact count of matched visible projected Events, not total raw logs, distinct humans, or attacks. It does not establish source coverage or full database integrity. `verify-target` remains the separate full audit.

Intentional cap of **1,000 matched Events per aggregate request**, with caller able to request a smaller positive max_events. If the extra row exists, raise `GraphQueryLimit('AGGREGATE_EVENT_BUDGET_EXCEEDED')`; no partial count or extrapolation. This is a per-request budget, not an ingestion/graph capacity limit. Exact verification reads each selected Event's fingerprint, so this trades throughput for integrity on the current small dataset. Research-scale aggregates and high-degree hubs may require a later indexed/ACK-certified aggregate strategy and performance tests. No change to existing page/detail/correlation budgets. No session-wide snapshot across calls: use stable graph during multi-page/acceptance; existing lock is local and only spans each read, not the entire investigation. No external writes. Trusted in-process use only; no new Analyst authorization or public service. INT.09C will standardize evidence bundle/status, including missing seed, partial pages, budget and blocked/error states.

## Files

- Add `backend/src/soc_graphrag/modules/evidence_access/graph.py`.
- Add `backend/tests/test_int09b_graph_query.py`.
- Add `scripts/verify-int09b-graph-query.py`.
- Add this document.

Do not replace the existing `storage.py`, `runtime_retrieval_v21.py`, `retrieval_v21.py` or any pinned code. Existing INT.09A package should remain installed; B does not depend on A's read methods.

## Local verification and limits

22 new tests pass using real migrated SQLite, actual runtime projection/service and graph driver double, synthetic normalized fixture data. Includes filters, inclusive time bounds, missing seed, role, scope, pagination, count of 55 beyond first 50, exact grouping, input rejection, budget, bad ACK, changed graph, unresolved initialization, no writes, acceptance verifier itself on three fixture Events. The double models Cypher selection; actual new Cypher has not run on Neo4j here. Missing neo4j and confluent_kafka native dependencies were supplied by import-only shims outside the package. Not a real broker, Toolkit, or Neo4j transport test. No Research-scale benchmark. Ruff/full repo regression not run locally. See delivered summary for focused regression results.

## Live verification (read only)

Use actual project `D:\soc-graphrag`, existing environment and database. Stop gateway/worker writes for stable baseline comparison, keep Neo4j running. Do not recreate, migrate, delete, replay or initialize a graph job. If D baseline has changed due to further ingestion, do not reset data; report differences and verify against an approved new baseline separately. Run prior INT.09A verification if not already accepted.

```powershell
cd D:\soc-graphrag
$py = 'backend\.venv\Scripts\python.exe'
$env:SOC_TEST_DS02_DEVELOPMENT = 'D:/SOC-Datasets/russellmitchell_development'
& $py -m pytest backend/tests/test_int09b_graph_query.py -q
& $py scripts/verify-int09b-graph-query.py --expect-database data/metadata/soc-graphrag.sqlite3 --baseline docs/kg_int01d_final_graph.json --replay-plan resources/source_registry/development-ds02-scopes.json --replay-dataset D:/SOC-Datasets/russellmitchell_development
```

Check `$LASTEXITCODE` after each command. Use original D graph JSON exact bytes, not a regenerated file. Script prints JSON result; save stdout to a new report file (UTF-8). Verifier compares actual 266 Event membership/fingerprints with D, aggregates total/class/source/type against SQLite independent counts, verifies 66 Entity expansions and one combined role/class/source/time filter per entity, exact 437 relationship IDs from readback, high-degree entity count/grouping, budget rejection, and identical durable archive/sync table digests and whole-target audit before/after. The script's 266 requirement is only the accepted D test dataset, not production query capacity. Expected group by class_uid: 2004=9, 3002=87, 4001=52, 4002=96, 4003=22. Expected group by source_event_type: alert=9, ssh_login_accepted=29, user_auth=7, user_acct=28, user_start=23, flow=52, dns=22, http_request=96. No expectation of exact runtime latency.

Run Ruff for three Python files and git diff checks, 22 new tests, 22 A tests, 344 previously accepted focused cases with actual DS.02. Expected combined 388 if all previous tests still enabled. Full baseline FIX.07A 1591 PASS / 61 FAIL / 61 ERROR / 13 SKIP / 803 subtests, expected 1635 PASS if A/B both added with no other changes. This expectation is not an observed result. Verify exact 122 baseline node IDs and statuses, do not hide failures. Distinguish prior A acceptance from B. Compare all 13 D compatibility module pins and actual runtime policy hash, plus existing reader hashes and graph DDL. Report `docs/int09b_graph_query_report.md`, `docs/int09b_graph_query_verification.json`, and live verifier JSON. No commit, no writes. If a failure occurs report actual traceback, do not loosen scope/ACK checking. Only after successful verification consider INT.09C.
