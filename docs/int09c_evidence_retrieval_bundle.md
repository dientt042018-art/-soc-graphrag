# INT.09C — Evidence Retrieval & Evidence Bundle

## Scope and status

Implement a thin in-process adapter over INT.09A `EvidenceDataAccess` and INT.09B `GraphQueryService`. Neither A nor B is changed. No new database, migration, graph schema, Cypher, planner, LLM, hypothesis engine, investigation persistence or arbitrary tool execution. Prior A/B live acceptance reports have not been supplied at this step: code is based on their delivered ZIP files (source bytes verified). Accept A/B first or together before C. The 13 KG.INT.01D compatibility-module pins match the local working source with the runtime's LF normalization. Existing target and policy are not reinitialized. The actual SQLite and Neo4j on Windows are not accessible from the authoring environment.

## Application contract

`EvidenceRetrievalService(graph: GraphQueryService)` derives the SQLite path, environment, target and policy from the same existing reader. It does not accept a database path or environment override in individual requests. This is not a public API or authorization boundary. Trusted application code must choose an authorized target/environment; source filters narrow results, not establish authorization. Logs and all textual evidence are untrusted data, not instructions for an LLM. No LLM calls in C.

```python
from soc_graphrag.modules.evidence_access.graph import EventFilter
from soc_graphrag.modules.evidence_access.retrieval import (
    EvidenceRetrievalService, FindEvents, FindEntities, GetEvent,
    ExpandEntity, CorrelateEvent, AggregateEvents, InspectEvidence,
)

# graph is GraphQueryService constructed with existing RuntimeSyncService,
# target UUID and environment, exactly as in INT.09B.
retrieval = EvidenceRetrievalService(graph)
bundle = retrieval.retrieve(FindEvents(EventFilter(class_uid=3002), limit=20))
if bundle.data['events']:
    rid = bundle.data['events'][0]['props']['record_id']
    detail = retrieval.retrieve(GetEvent(rid))
    inspection = retrieval.retrieve(InspectEvidence(rid))
    raw = retrieval.retrieve(InspectEvidence(rid, raw_ordinal=0))
```

Typed request classes only; no arbitrary dictionaries, Cypher or dynamic dispatch from LLM text. The future INT.10 tool binding must validate arguments before creating typed requests. Malformed typed requests may be rejected by underlying validation or raise a programming/type error; do not treat such errors as empty evidence. Seven operation classes are not seven modules. Filters keep B semantics. Requests do not implement global search across environments. `FindEntities` accepts exact entity type/value and optional verified scope. `ExpandEntity` keeps the checked seed and returned Event summaries; actual relationship occurrences/observations must be fetched with `GetEvent`, not invented from a result list. `CorrelateEvent` keeps the existing forward-only rules and distinguishes computed matches from physical edges. `AggregateEvents` returns exact bounded counts/groups of visible verified projected events; not a list of individual citations. `InspectEvidence` starts with a verified graph Event then checks normalized payload digest, mapping/schema/time/class, eligibility, and ordered raw reference pins against A. It returns exact normalized JSON text, validation status and report checksum, plus references (including adaptation pointers). Raw bytes are included only when one ordinal is explicitly requested, Base64 (lossless, including binary); no arbitrary raw ID lookup in this operation. C does not return the full validation report or assert a complete independent recomputation of graph lineage from archive. D will address traceability and inspector presentation requirements. No credentials/source_config metadata is exported; actual log payloads can contain sensitive text and require future access policy.

## Bundle v1

`EvidenceBundle.to_json()` emits JSON. Datetimes are ISO 8601, IDs remain original strings, not fabricated citation numbers. Top-level fields: `version`, `status`, `operation`, `request`, `context`, `data`, `provenance`, `metadata`. Data has `events`, `entities`, `relationships`, `observations`, `correlations`, `aggregate`, `normalized`, `raw`. Summary events keep mapped properties except `observations_json` and `raw_reference_pins`: detail explicitly supplies observations and provenance decodes pins. Relationships include endpoints, actual rel_id, role and properties. Correlations include seed/match record IDs, rule, version, outcome, reason, `physical_edge=false`; no graph writes. Provenance keyed by record_id contains environment/source, mapping pins, normalized digest, projection fingerprint, normalized lineage hash, scope status and ordered raw ID/digest pairs. Metadata preserves original rule status, candidate counts, rule scope, limits and pagination. `causal_proof=false` and `session_snapshot=false` explicitly. Entity-only and aggregate bundles have no per-event citation list; fetch specific events separately. Bundle is detached JSON-native data; callers treat nested dictionaries as read-only.

- FOUND: matching data; complete applies to the requested operation, not entire environment history or all possible evidence. Later pages cannot certify whole result completeness independently.
- EMPTY: no result in requested page/selected projected candidates, not proof of no attack. Empty offset page has `complete=false`. Known seed with no matches differs from missing seed.
- PARTIAL: page has continuation, or correlation has insufficient candidate data. For incomplete correlation there may be no page continuation; no invented cursor. Preserve matches if present and mark `complete=false`.
- UNAVAILABLE: seed/Event absent in visible target, blocked/insufficient scope, unresolved sync/target guard, raw ordinal unavailable or budget exhausted. A missing raw ordinal can retain verified graph/normalized data but is incomplete. No partial counts on budget overflow.
- ERROR: graph contract/integrity, archive integrity, storage/driver or sync failure. Known exception messages are sanitized; no raw payload or untrusted driver error details in bundle. Unexpected programming errors propagate; caller must fail closed. Preserve correlation reason only from reviewed reader contract.

`next_offset` only for paginated searches. The inherited stable-graph requirement applies across reads and pages; each read uses existing lock and ACK checks, but the sequence is NOT one cross-database/session snapshot. Keep managed graph stable and no external writers during an investigation requiring consistent evidence. No full-target scan per request. Budgets: inherited page size 1..50 and exact aggregate/correlation/detail limits; 8 MiB serialized UTF-8 bundle, 1 MiB raw payload per optional inspector request, inherited 32 references. On overflow return UNAVAILABLE without incomplete numeric or graph results. These are per-request limits chosen for the development version, not LLM token budgets or dataset capacities; INT.10 needs its own smaller evidence/context and session budgets. No Research-scale evaluation.

## Files and verification

Add `backend/src/soc_graphrag/modules/evidence_access/retrieval.py`, `backend/tests/test_int09c_evidence_retrieval.py`, `scripts/verify-int09c-evidence-retrieval.py`, this document. Keep A/B files and every previous module unchanged. Local tests use actual migrated SQLite and accepted runtime graph double; placeholder C fixture validation report replaced with valid A-style report before projection in test only. Status adapter tests stub correlation responses (not new rule correctness tests). Local environment Python 3.13, native drivers absent, import-only shims outside ZIP. 18 new tests PASS, available local test tree 361 PASS / 6 SKIP (DS.02 unavailable); not full Windows repo regression. No live verifier executed, no Ruff locally. No changes to user databases. 

### Live acceptance

Finish A and B acceptance if not already done. Stop writers; keep existing Neo4j running. Do not reset/replay, create job, change policy or regenerate the D baseline if data differs. Run on project root using PowerShell:

```powershell
cd D:\soc-graphrag
$py = 'backend\.venv\Scripts\python.exe'
$env:SOC_TEST_DS02_DEVELOPMENT = 'D:/SOC-Datasets/russellmitchell_development'
& $py -m pytest backend/tests/test_int09c_evidence_retrieval.py -q
& $py scripts/verify-int09c-evidence-retrieval.py --expect-database data/metadata/soc-graphrag.sqlite3 --baseline docs/kg_int01d_final_graph.json --replay-plan resources/source_registry/development-ds02-scopes.json --replay-dataset D:/SOC-Datasets/russellmitchell_development
```

Check exit codes after each command; save verifier stdout JSON. Uses accepted D exact SHA-256 and runtime policy; checks all 266 Event IDs/fingerprints, 266 raw/normalized inspections and hashes, 66 Entity and 437 Relationship IDs, all 66 expansions, class counts, 60 correlation seeds and exact 37 pairs, strict blocked rules, budgets and durable table/graph audit before/after. No raw payload is emitted in verification output. This is a DS.02 acceptance script, not a production full scan. Run Ruff on new Python files, git diff check and focused 344+22+22+18 = 406 tests with DS.02 enabled; full regression expected 1653 PASS if A/B/C added without other changes, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtests, exact known 122 baseline failures/errors. Expected counts are not observed results. Report exact pins for A/B, all 13 runtime module compatibility pins and D policy SHA, all new file hashes and any adjustments. Return `docs/int09c_evidence_retrieval_report.md`, `docs/int09c_evidence_retrieval_verification.json` and live verifier JSON. If failure, retain actual traceback/status and stop. No commit. D and E remain separate acceptance work.
