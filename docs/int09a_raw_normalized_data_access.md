# INT.09A — Raw & Normalized Data Access

## Scope and implementation

A small in-process read-only adapter on the existing SQLite archive. No new database, migration, storage directory, endpoint, LLM, graph operation or change to existing modules. Source recovered from `soc_graphrag(3).rar`, `resources(6).rar`, `scripts(4).rar` and accepted B/C/D/FIX07A packages. All 13 normalized-LF module pins in the final KG.INT.01D compatibility report match the extracted code. The existing normalized repository `_decode_event` is reused without editing it; raw records use `RawReader`; strict JSON and report parsing reuse the CDM Toolkit helpers; pointer syntax uses the existing parser. The private decoder dependency is intentional to keep the single snapshot and avoid changing the writer's policy hash; revisit when repository contract changes.

New files only:
- `backend/src/soc_graphrag/modules/evidence_access/__init__.py`
- `backend/src/soc_graphrag/modules/evidence_access/storage.py`
- `backend/tests/test_int09a_data_access.py`
- `scripts/verify-int09a-data-access.py`
- this document.

## Contract

`EvidenceDataAccess(database, environment_id: UUID, *, source_id: UUID | None = None)` binds a trusted environment and optionally source. UUIDv4 environment/source/raw ID; UUIDv5 normalized event ID. No arbitrary SQL exposed. This filter is not analyst authentication/authorization and not entity identity scope verification. Later API must resolve authorized environment/source from trusted session, never from an unconstrained LLM request.

- `read_raw(raw_record_id, *, expected_sha256=None)` returns `RawEvidence` with exact bytes, content type, digest, size, archived source/binding/client identifiers and timestamps. Returns no credential ID, source config, credential secret or current registry data. Does not decode arbitrary binary as text. Log payload itself is untrusted and may include secrets or prompt injection; do not pass full objects blindly to an LLM.
- `read_normalized(event_id, *, expected_sha256=None)` returns `NormalizedEvidence(event, raw_references)`. Reuses existing `NormalizedEvent`, including the exact normalized JSON, stored Toolkit report bytes, mapping/schema pins, validation status and `graph_eligible`. Verifies hashes, strict JSON, class/time, report status and ordered reference list, each reference kind/ID/environment/source/digest/size and pointer syntax against archived raw bytes. No raw payload bytes embedded in this result. Adaptation pointer retained, not evaluated. Historical non-eligible normalized rows can be read; nothing here claims graph ACK or re-runs Toolkit.
- Both methods return `None` for missing/out-of-scope ID, not for corruption. Bad input raises `ValueError`; corrupt evidence raises `EvidenceIntegrityError`; unavailable/missing SQLite raises `EvidenceStorageUnavailable`; budget exhaustion raises `EvidenceReadLimit` (no truncation). Exceptions do not echo log content. Optional digest pins compare exact stored bytes to caller-supplied trusted digests.
- Read-only existing SQLite connection, `PRAGMA query_only=ON`. Each call verifies in one read snapshot. Cross-call snapshot consistency is not promised; pause writers for multi-call acceptance. The normalized-read budget is 32 references (each reference JSON up to 64 KiB), 8 MiB total normalized JSON and validation report, plus existing per-raw 512 KiB limit. These are per-request defensive defaults, not graph capacity or a new storage constraint. The service does not limit total stored records to 266.
- Hash checks detect mismatches, not authenticity against a coordinated rewrite of all records and digests. Scope proof and ACK/fingerprint across Neo4j and SQLite remain the responsibility of existing RuntimeScopeReader/RuntimeEvidenceReader and future INT.09D. No new identity rules, graph writes or query traversal in A.

Example (trusted internal caller):

```python
from uuid import UUID
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.evidence_access.storage import EvidenceDataAccess

reader = EvidenceDataAccess(SQLiteDatabase(Settings().sqlite_database), UUID(environment_id))
item = reader.read_normalized(UUID(event_id))
if item is not None:
    for ref in item.raw_references:
        raw = reader.read_raw(ref.raw_record_id, expected_sha256=ref.payload_sha256)
        # Use only appropriate evidence fields. Do not log raw bytes/secrets.
```

## Local tests

Python 3.13.5, actual SQLite migrations 0001–0010, existing source provisioning and raw persistence, synthetic normalized records and Toolkit report-shaped fixtures. 22/22 INT.09A tests PASS; combined with R.3: 32 PASS, 1 SKIP (optional real DS.02 case unavailable here). The 266-item verifier was exercised on a disposable archive, including incorrect manifest rejection and exact logical dump unchanged. Negative corruption tests intentionally change disposable fixtures only, including dropping a raw immutability trigger only in the test database. No production trigger removal. No actual D database, live Neo4j, full regression or Ruff run here. Confluent import-only shims used locally because native dependency absent; not included in ZIP. No Kafka transport needed for the data-access path. The actual D baseline final graph report's digest was independently checked against the aggregate report.

## Acceptance on the user's machine

Extract these five files into `D:\soc-graphrag`. Do not replace any accepted source or change migrations. Pause Gateway, normalization/raw consumers, graph writers during acceptance, retain all existing data and Docker volumes. No replay, no new credentials, no new graph job. Run focused tests and Ruff on new files, git diff check. Run full regression and compare exact 122 existing failures/errors against FIX.07A (1591 passed, 61 failed, 61 errors, 13 skipped, 803 subtests passed); expected 1613 passed if all unchanged. Focused previous 344 + 22 new = 366 expected if enabled as before. Do not force outcomes; report actual counts.

PowerShell 5.1 (stop on nonzero exit):

```powershell
cd D:\soc-graphrag
$py = 'backend\.venv\Scripts\python.exe'
& $py -m pytest backend/tests/test_int09a_data_access.py -q
if ($LASTEXITCODE -ne 0) { throw 'INT.09A tests failed' }
& $py scripts/verify-int09a-data-access.py `
  --expect-database data/metadata/soc-graphrag.sqlite3 `
  --environment-id 0e94a8d0-f33d-4732-a903-000000000001 `
  --baseline docs/kg_int01d_final_graph.json `
  --expected-baseline-sha256 735ef1c5bd7f0b8db2cd0fe31b77cac422cae1fc59a3e4f03698737ee2d6748d `
  --provenance D:/SOC-Datasets/russellmitchell_development/provenance.jsonl `
  --expected-provenance-sha256 efb18058f3c999454fe334b40971d675999f8178e5b39dca976305c96da2ff49
if ($LASTEXITCODE -ne 0) { throw 'Archive verification failed' }
```

Verifier requires exact accepted D membership, not arbitrary runtime data. Reads all 266 normalized event IDs from existing report and compares to actual main archive, verifies every raw reference SHA and length against the accepted DS.02 provenance manifest, checks same results with explicit source, unique raw membership and validation counts 256 VALID + 10 VALID_WITH_WARNINGS. This is a DS.02 acceptance-only check; it does not verify the full dataset identity scope plan or Neo4j live fingerprint independently, already done in D. If archive changed since D, do not reset it; stop and report divergence. Keep baseline file unchanged; if location differs, supply actual file path, verify same hash. JSON stdout contains counts and pins only, no raw content. Record result in `docs/int09a_data_access_verification.json` (save stdout after successful exit, no app store mutation). Run existing read-only `scripts/audit-kg-integration.py --database neo4j` before/after and compare inventory, 266 ACK, 333 nodes incl marker, 437 relationships, same database ID and runtime policy. Audit requires existing Neo4j healthy. No new DDL. Verify hashes of all 13 compatibility modules match D after installation. Return `docs/int09a_data_access_report.md` plus JSON with test results, source hashes and live read results; include any failure tracebacks. Do not commit. INT.09B handles graph filters/aggregation, C unified bundle, D graph-to-archive inspector, E final acceptance. No duplicate traversal service in A.
