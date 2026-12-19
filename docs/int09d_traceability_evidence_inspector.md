# INT.09D — Traceability & Evidence Inspector

## 1. Objective and scope

An SOC Analyst must be able to select an Event and verify the stored evidence
chain back to the normalized record and original bytes. INT.09C checks graph
ACKs, archived bytes, mapping/schema metadata and ordered raw ID/digest pins,
but does not recompute the complete runtime projection/lineage. This milestone
adds that independent readback/recomputation using the same existing algorithm.

No new Neo4j instance, Docker service, SQLite database, migration, graph schema,
writer, data directory, LLM, hypothesis generation, UI, REST endpoint or new
identity policy. Existing D:\soc-graphrag stays the project root; all data stays
in the same SQLite archive and existing Docker-managed Neo4j. Do not execute
the old isolated KG_RUNTIME01 provisioning process. INT.09A–C are prerequisites;
their live acceptance reports have not yet been supplied, so finish their
verification before closing INT.09D. The accepted KG.INT.01D baseline remains
unchanged. Nothing is automatically installed in the user's Windows repo.

## 2. Why D is needed

Example: a well-formed stored validation report (VALID) is modified and its
stored SHA-256 updated. C can verify that the new report matches its own digest,
but the graph's previously committed normalized_lineage_sha256 still refers to
the old report. D reconstructs that lineage from the archive and rejects the
inconsistency. The same applies to an altered raw adaptation pointer or archived
source snapshot. Even a graph and ACK fingerprint that have been altered together
may differ from independently re-preparing the graph from the archive.

## 3. Design

One new production file:

    backend/src/soc_graphrag/modules/evidence_access/inspector.py

EvidenceInspector is a C-compatible subclass of EvidenceRetrievalService.
It enhances InspectEvidence only. FindEvents, GetEvent, ExpandEntity,
CorrelateEvent and other C operations keep their original behavior. A/B/C and
all 13 runtime-policy-pinned modules are unmodified.

Read path:

1. Resolve the authorized target/environment via the existing GraphQueryService.
   RuntimeEvidenceReader verifies database ID/catalog, marker/policy, target
   binding, unresolved sync intents and ACK. It recalculates the current Event
   fingerprint from Neo4j plus incident edges and endpoints.
2. C uses EvidenceDataAccess to check the normalized payload/report hashes,
   eligibility, mapping, class, schema, time and every raw reference.
   Raw payload bytes are not included unless one ordinal is explicitly requested.
3. D uses the existing RuntimeScopeReader to obtain a checked GraphHandoffItem
   and archived scope evidence. It verifies the just-read C record/report and
   ordered references agree with this handoff, not another event.
4. Use RuntimeProjection.prepare_item (pure computation; not apply/verify_applied,
   no synchronization job or ACK writes). Recompute normalized lineage and the
   expected graph fingerprint from the checked handoff, same approved
   GraphMappingEngine, ScopedIdentityResolver and runtime policy.
5. Compare the recomputed fingerprint and lineage with the live Event. Compare
   canonical Event properties/labels, all Entity properties/labels, relationship
   endpoint IDs/types/properties and observations with the actual read result.
   Entity label ordering is non-semantic. No generated or inferred edges.
6. Attach trace proof, including the archived scope and raw evidence metadata.
   If mismatch occurs return ERROR without presenting the checked chain as
   VERIFIED. Never repair it automatically.

No arbitrary Cypher, raw ID lookup or caller-provided projection. Each request
is a single Event inspection. C bounds remain in force (32 raw reference
maximum, 8 MiB normalized/report and serialized bundle limits, graph occurrence
budget and optional raw response budget). D uses A/C budget checks first,
then builds only the requested Event, not the entire graph. Accepted replay
manifest is read/verified when the runtime scope reader is constructed.

### Contract and use

    from soc_graphrag.modules.evidence_access.inspector import EvidenceInspector
    # graph = existing GraphQueryService(runtime, target_id, environment_id)
    inspector = EvidenceInspector(graph)
    result = inspector.inspect(record_id)
    raw = inspector.inspect(record_id, raw_ordinal=0)

Alternatively call inspector.retrieve(InspectEvidence(record_id)). Existing
callers of EvidenceRetrievalService keep the original C functionality; switch
to EvidenceInspector for lineage-verified inspections. INT.10 should only
label a chain VERIFIED after using this D inspector, not mere C GetEvent.

Result: C EvidenceBundle v1 with additional data.traceability on an inspected
chain only:

- version: evidence-trace-1.0.0;
- status: VERIFIED (observed chain consistency, not an attack finding);
- record_id: actual stable UUID, not a synthetic citation number;
- seven true checks: graph ACK/fingerprint, normalized/report hashes, all raw
  hashes, archived scope, recomputed lineage, recomputed projection, matched
  graph content;
- recomputed normalized_lineage_sha256 and projection_fingerprint;
- validation: recorded status, report SHA-256, sanitized findings/issues from
  the existing Toolkit report parser (no original free-form report messages);
- scope: VERIFIED_REPLAY_SCOPE or MISSING_SCOPE, reason, proof digest, scope
  tokens. MISSING_SCOPE may have a verified chain but does not assert shared
  identity and must have no entity edges;
- each reference: ordered raw ID/digest, adaptation pointer, archived source
  snapshot digest, dataset record IDs (empty if unscoped), binding/client IDs;
- explicit limits on guarantees (normalization/toolkit not reexecuted,
  raw-field lineage/authenticity/causal proof not established).

Data still includes C's actual Event, Entities, relationships, observations,
exact normalized JSON and optional one original raw Base64 payload. The stored
raw adaptation pointer identifies the adaptation unit; graph observation/edge
field_path identifies normalized JSON occurrence. D does not claim field-level
raw-to-normalized mapping provenance. The full source snapshot and credential
IDs are not exported. Findings use the sanitized parser contract, not the
original report message text. Log/normalized content can contain secrets or
prompt injection; do not pass all data blindly to LLM or publish the output.

Status: FOUND with trace VERIFIED = requested chain checked. Missing Event
within visible environment, unresolved target, limits = UNAVAILABLE. When an
explicit raw ordinal is missing, UNAVAILABLE/complete=false even if graph to
archive chain itself is VERIFIED. Integrity mismatch = ERROR with no partial
evidence/trace. C and D retain the respective existing sanitized error reasons;
D adds TRACEABILITY_MISMATCH and ARCHIVED_LINEAGE_INVALID. Unexpected
non-handled programming errors propagate instead of becoming EMPTY.

The scope/recomputation uses the approved algorithm, not a new independent
normalization algorithm. The lineage digest binds the accepted fields defined
by RuntimePolicy and projection_v21._lineage, not every archival metadata
column. This verifies consistency, not signatures, source authenticity,
a coordinated rewrite of all stores/pins, precise raw-field provenance,
or causation. Replay scope remains observation-only. D uses separate read
snapshots, not an atomic Neo4j + SQLite transaction; managed target/archive
must remain stable across calls. Pause writers during acceptance. Existing
local writer lock is acquired by the graph read, not held for the entire
multi-read inspector; no claim of snapshot isolation across the chain.

## 4. Delivered files (add only)

- backend/src/soc_graphrag/modules/evidence_access/inspector.py
- backend/tests/test_int09d_evidence_inspector.py
- scripts/verify-int09d-evidence-inspector.py
- docs/int09d_traceability_evidence_inspector.md
- docs/int09d_local_verification.json

## 5. Local verification

18 new D cases and 18 C regression cases passed via direct invocation of
test functions and their actual fixture functions (36 total). Used real
temporary SQLite with existing migrations, actual runtime policy, projection,
scope reader, source provisioning and graph readback/ACK checks against existing
in-memory graph driver double. Includes D verifier on a one-event disposable
target, two-raw-reference case, scope-less chain, invalid/corrupted archive,
coherently altered report and adaptation pointer, source snapshot changed,
graph+ACK changed together, missing/pending ACK, warning sanitization,
cross-environment visibility, no writes and response budget. Corruption tests
touch disposable fixture archives only. No production triggers edited.

Python 3.12.16, SQLite 3.55.0. pytest, Neo4j and Kafka native libraries and
regex were absent here; package installation was unavailable. A local direct
fixture runner supplied decoration/exception support and import-only driver/
regex placeholders; this is **not a pytest run**. No actual driver calls
were made. Neither the runner nor placeholders are included in the ZIP.
Actual Windows live verification, pytest, Ruff and full repo regression
remain pending. 13 LF-normalized implementation pins and recomputed runtime
policy SHA matched the accepted KG.INT.01D report. A/B/C files were loaded from
their original ZIPs; no existing source was changed. See local verification JSON.

## 6. Live acceptance — existing Windows project only

Extract this ZIP directly into D:\soc-graphrag after A/B/C packages are present.
Leave existing Docker volumes, database, scope plan and archived data intact.
Pause application writers; Neo4j remains running in the existing compose stack.
No new graph target, initialization, ingestion/replay, migration, or deletion.
If accepted data differs, stop/report, do not reset data to force 266.

PowerShell 5.1:

```powershell
cd D:\soc-graphrag
$py = 'backend\.venv\Scripts\python.exe'
$env:PYTHONUTF8 = '1'
$env:SOC_TEST_DS02_DEVELOPMENT = 'D:/SOC-Datasets/russellmitchell_development'

& $py -m pytest backend/tests/test_int09d_evidence_inspector.py -q
if ($LASTEXITCODE -ne 0) { throw 'INT.09D tests failed' }

$common = @(
  '--expect-database', 'data/metadata/soc-graphrag.sqlite3',
  '--baseline', 'docs/kg_int01d_final_graph.json',
  '--replay-plan', 'resources/source_registry/development-ds02-scopes.json',
  '--replay-dataset', 'D:/SOC-Datasets/russellmitchell_development'
)
$verification = & $py scripts/verify-int09d-evidence-inspector.py @common
if ($LASTEXITCODE -ne 0) { throw 'INT.09D live traceability failed' }
$verification
$verification | Set-Content -Encoding UTF8 docs/int09d_live_verification.json
```

Verifier enforces exact accepted report SHA-256
735ef1c5bd7f0b8db2cd0fe31b77cac422cae1fc59a3e4f03698737ee2d6748d and policy
e44339243b16d178f3dea9f6ebf74d3183cb6e1d99000870599e263a19f528c4. Expected
live result: 266 Events, 266 raw records, 266 recomputed lineage hashes,
66 Entities, 437 relationships, 256 VALID plus 10 VALID_WITH_WARNINGS,
all 266 VERIFIED_REPLAY_SCOPE, full target audit unchanged (266 ACK/present,
0 pending, no findings), entire logical SQLite archive unchanged. These
are expected counts, not an observed D live result. No individual raw/normalized
payload or credentials in full acceptance stdout. Script also checks
default raw omission and missing ordinal handling. This fixed baseline
check is only for DS.02 development, not a limit on the production database.

### View one real Event (no full scan/acceptance in this mode)

Still in the same PowerShell, use the existing accepted report to obtain a
real record_id (or enter a known Event UUID from Neo4j).

```powershell
$baseline = Get-Content -Raw docs/kg_int01d_final_graph.json | ConvertFrom-Json
$eventId = ($baseline.record_ids.PSObject.Properties | Select-Object -First 1).Value
$single = & $py scripts/verify-int09d-evidence-inspector.py @common --record-id $eventId --raw-ordinal 0
if ($LASTEXITCODE -ne 0) { $single; throw 'Inspection not complete' }
$bundle = $single | ConvertFrom-Json
$bundle.data.traceability | ConvertTo-Json -Depth 20
$bundle.data.events | ConvertTo-Json -Depth 20
$bundle.data.relationships | ConvertTo-Json -Depth 20
$bundle.data.normalized.payload_json
# For known UTF-8 text logs only; Base64 remains the canonical original bytes.
[System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($bundle.data.raw.payload))
```

Raw output is explicit; omit --raw-ordinal to avoid including raw payload.
Single-record CLI reuses the accepted D report only to identify the trusted
target/policy; it does not require the entire database to remain at 266
or certify full baseline acceptance. Application inspector itself is not
hardcoded to the dataset. Do not send raw output to external services.

### Completion gate

Run A/B/C/D focused tests together after prior live acceptance; 424 focused
tests expected (344 prior + 22 A + 22 B + 18 C + 18 D, if prior tests enabled).
Full regression expected 1671 passed if unchanged from FIX.07A baseline
1591 + 80, with 61 failed, 61 errors, 13 skipped and 803 subtests passed;
compare exact preexisting 122 failure/error node IDs; expected counts do
not constitute observed results. Run Ruff on the three new Python files
and git diff --check, preserve existing policies and schema. Return
docs/int09d_live_verification.json, pytest output and a report including
any actual failure. Never force pass or alter graph data to fit expected
counts. No commit until acceptance.

Next milestone: INT.09E — Graph Explorer & INT.09 Acceptance. INT.10
will use verified evidence and correlation results for question planning,
hypothesis reasoning and supported explanations; D is not an LLM or new
GraphRAG research algorithm.
