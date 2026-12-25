# OPT.07 — Query Understanding & Objective Optimization

## Verdict

**Implementation: PARTIAL; optimization acceptance: BLOCKED.** The provider contract is smaller and all scoped INT.09–10–11G tests pass. However, the Validator grew in complexity instead of becoming simpler, exact pre/post LOC was not captured, 28 manual reviews are stale, and full backend pytest is not green. This is not a successful overall complexity-reduction result.

## Contract changes

| Area | Before | After |
|---|---|---|
| Internal Objective | `objective_id`, `goal`, `subjects`, `constraints`, `depends_on`, `expected_output` | `objective_id`, `subjects`, `constraints`, `depends_on`, `expected_output` |
| Provider Objective | Included `goal`, explicit dependency and reference result type | `objective_id`, `subjects`, optional constraints, `expected_output` |
| Objective reference | LLM supplied `objective_id` and `result_type` | LLM supplies only `objective_id`; backend derives `result_type` from referenced output |
| Dependency | LLM supplied `depends_on` | Backend derives dependency from `ObjectiveSubject`; missing, self, unknown and cyclic references remain rejected |
| Provider repair | Optional additional LLM call for repairable output | One Query Understanding call; repair parameter and CLI switch removed |

The public workspace response retains its `goal` key as `null` only at its existing compatibility boundary. The backend does not invent replacement descriptions. Internal downstream dependency remains available for planning/execution.

The Validator shares the same validation path for provider and backend-created objectives. It retains context authority, source/scope/time grounding, typed references and dependency checks. Tool-specific correlation seed selection is left to the existing Planner, while invalid output/reference combinations remain rejected.

The system prompt now gives the provider only the application mode, selection-presence flags, capabilities and semantic catalog alongside the question. Backend selected filters and permissions remain authoritative. The catalog has explicit limits for alert severity/family, HTTP response code and SSH authentication method so those unsupported filters are not silently dropped.

## Code size and complexity accounting

The current `backend/src/soc_graphrag/modules/graphrag/validator.py` is **475 lines**. I did not record a line-count snapshot immediately before OPT.07 edits, so I cannot give a valid exact before/after delta for this file. The 380-line version at Git `HEAD` is from before the uncommitted REF module migration and is not a comparable baseline. The previous report should not have implied that the Validator was simplified.

The reason for the increase is concrete:

1. I added a provider-to-internal conversion path (`_provider_objectives`) because the LLM DTO no longer contains `goal`, `depends_on` or reference `result_type`, while the internal Planner still needs derived dependency data.
2. I added a second public validation entry point (`validate_internal`) for backend-created Investigation objectives, then routed both entry points through `_validate_objectives`. This reuses the core checks, but still adds entry-point and normalization code.
3. I added `ObjectiveDraft`/`ObjectiveReferenceDraft` and `ConstraintsDraft` while retaining internal `Objective`/`ObjectiveSubject`/`Constraints`. `ConstraintsDraft` repeats the same constraint field declarations as `Constraints`; it narrows the provider-facing schema but increases model and maintenance surface.
4. I retained domain guards for entity discovery, source/scope/time grounding, relationship roles, output/reference compatibility, and dependency checks. Those guards preserve behavior and safety, but they were not simplified or removed as part of this optimization.

Thus, the reduction happened at the **LLM contract and payload**, not in Validator source complexity. The provider objective fixture serialized size fell by 36.25%, but that is not evidence that total code or Validator complexity fell. The report's earlier wording overstated the optimization outcome. A trustworthy exact LOC delta requires a pre-edit snapshot, which is unavailable now; no estimate is substituted for it.

| OPT.07 change | What changed | Complexity effect |
|---|---|---|
| Objective schema | Removed provider/internal `goal` and provider dependency/result-type fields | Less generated provider data; API workspace retains `goal: null` for compatibility |
| Dependency handling | Derived dependency and reference type from objective references; kept internal DAG checks | Less LLM responsibility, more backend normalization |
| Query validation | Reused common validation path for provider and internal objectives | Shared core rules, but additional wrappers/conversion code |
| Repair behavior | Removed Query Understanding repair parameter, retry branch, diagnostic repair flag and CLI option | Reduced runtime path and possible extra LLM call |
| Prompt/context | Replaced larger prompt, removed trusted bound values duplicated from Backend, passed the catalog once | Measured current payload; pre-edit byte baseline unavailable |
| Catalog | Added explicit constraints for fields not directly supported by retrieval | Prevents silent condition loss; adds configuration content |
| Evaluation | Preserved old approved oracle shape separately and projected it to the provider DTO | Protects corpus compatibility; adds evaluation conversion code |
| Workspace presentation | Kept existing workspace key but serializes removed goal as null; UI shows output type | Preserves public contract without fabricating text |
| Tests/verifiers | Updated fixtures and scripts for the new DTO, no-repair flow, and stale review digest handling | More contract coverage; test code changed |

The lower-complexity design target was not fully met. In particular, duplicated constraint declarations and dual validation entry points remain explicit complexity costs, not hidden benefits.

## Measured payload sizes

Measured offline with the pinned project Python on the 50 approved corpus cases:

- System prompt: **2,913 UTF-8 bytes**.
- Semantic catalog file: **6,600 bytes**.
- Provider schema JSON serialization: **3,302 bytes**.
- Input context JSON: **5,680 bytes average**, **5,807 max**.
- Current composed input + schema: **11,895 bytes average**, **12,022 max**. This is byte size, not a token estimate.
- Same-fixture serialized objective output: old approved fixture representation **21,536 bytes total**; projected provider representation **13,729 bytes total** across 50 cases (**36.25% fewer bytes**). This measures serialized objective payload only, not provider tokens.

A byte-for-byte pre-OPT prompt/schema/context baseline was not captured before edits, so no before/after reduction is claimed for those three provider components. No Gemini Live request was made; token use and live latency are **NOT_RUN**.

## Compatibility and call counts

All seven existing retrieval operations remain in the existing Planner/Executor: `FindEvents`, `FindEntities`, `GetEvent`, `ExpandEntity`, `CorrelateEvent`, `AggregateEvents`, and `InspectEvidence`. No graph retrieval algorithm or Knowledge Graph schema was changed.

Mock-backed integration tests verify the existing successful flow counts: Query **2 LLM calls** (interpretation + response); Investigation survey **3** (interpretation + hypothesis generation + response); Investigation follow-up **3** with two retrieval stages; catalog-unavailable and ambiguous-anchor retrieval-only fallback **2**. The removed repair path cannot add another Query Understanding call. Existing Planner calls and incremental stage behavior remain unchanged.

## Verification

- All test modules matching INT.09, INT.10 and INT.11G: **717 passed**.
- Focused OPT.07 Query Understanding/Planner/Investigation/Response suites: **493 passed** before the final removal of an unused repairability flag; the final broader suite above includes those tests.
- Offline business corpus: **50/50 REPRESENTABLE**. Mock provider evaluation: **50 attempted/completed, 0 FAIL, 22 PASS, 28 PENDING_REVIEW**. C01 and C02: 50 PASS each; C04–C07: 42 PASS and 8 NOT_APPLICABLE each; C08: 22 PASS, 28 pending.
- Existing review ledger: same 28 cases report `STALE_RESULT_DIGEST` because removing provider/internal fields changes the reviewed result hash. The ledger was not edited and stale entries do not pass.
- Full backend pytest: **2,327 passed, 19 skipped, 62 failed, 61 errors, 803 subtests passed**. Errors include fixtures in normalized storage, graph synchronization and worker setup expecting migration range `0001–0008`; failures are concentrated in CDM core, mapping, parser, source attribution and storage areas outside OPT.07. The current repository does not have a fresh pre-OPT full-suite baseline, so these are reported as unrelated by failing area, not asserted to be pre-existing.
- Ruff check on affected Python modules/tests/scripts: **PASS**. Ruff format check on OPT-edited Python files: **PASS**. `git diff --check`: **PASS** (Git emitted only its existing LF-to-CRLF working-copy notices).
- Gemini Live, live provider tokens/latency and database/runtime verification: **NOT_RUN** by scope.

## Files changed for OPT.07

- `backend/src/soc_graphrag/modules/graphrag/query_models.py` — added the compact provider DTOs; removed `goal` from internal Objective.
- `backend/src/soc_graphrag/modules/graphrag/validator.py` — derived references/dependencies, unified provider/internal checks, retained authority/domain/time/DAG checks, and delegated correlation seed/tool selection back to Planner. This is the file whose complexity increased to 475 lines.
- `backend/src/soc_graphrag/modules/graphrag/query_understanding.py` — removed repair/retry and validates backend-produced objectives through the shared validator path.
- `backend/src/soc_graphrag/modules/graphrag/prompts.py` — shortened the system instructions, removed duplicated trusted bounds and repair feedback, and retained the semantic catalog in request input.
- `backend/src/soc_graphrag/modules/graphrag/business_evaluation.py` — separated approved oracle fixture models from provider models, projected fixtures into the provider DTO, and reported stale review digests as pending.
- `backend/src/soc_graphrag/modules/graphrag/output_diagnostics.py` — adapted diagnostics to references without provider result type or goal.
- `backend/src/soc_graphrag/modules/graphrag/service.py` — constructed Query Understanding without the removed repair option.
- `backend/src/soc_graphrag/modules/investigation/objective_builder.py`, `investigation_seed.py`, `investigation/service.py` — kept Investigation's internal objectives compatible after removing goal and changed seed handoff to internal Objective tuples.
- `backend/src/soc_graphrag/modules/graph_retrieval/planner.py` — revalidated internal objectives with the shared production validation path.
- `backend/src/soc_graphrag/api/graphrag.py` — serialized `goal: null` at the existing workspace boundary for contract compatibility.
- `frontend/src/features/graphrag/components/ExecutionDetails.tsx` and `frontend/src/features/graphrag/types/graphragTypes.ts` — represented the removed goal as nullable and displayed objective output without invented prose.
- `resources/query_understanding/kg_semantic_catalog.json` — documented conditions the current retrieval capabilities cannot represent so they are not silently broadened.
- `scripts/verify-int10a-query-understanding.py` — removed the repair CLI switch and used one-pass service construction.
- `scripts/verify-int10a-soc-business.py`, `verify-int10b-retrieval-planning.py`, `verify-int10c-retrieval-execution.py`, `verify-int10d-evidence-reasoning.py`, `verify-int10e-response-generation.py`, `verify-int10f-graphrag.py` — updated verifier fixtures/consumers for projected provider objectives.
- Tests changed: `test_int10a_query_understanding.py`, `test_int10a_business_evaluation.py`, `test_int10a_fix02.py`, `test_int10a_fix03.py`, `test_int10a_fix04.py`, `test_int10a_fix05.py`, `test_int10a_investigation_clarification.py`, `test_int10b_retrieval_planning.py`, `test_int10d_evidence_planning.py`, `test_int10d_evidence_reasoning.py`, `test_int10d_hypothesis_generation.py`, `test_int10e_response_generation.py`, `test_int10f_fix01.py`, `test_int10f_fix02.py`, `test_int10f_graphrag_integration.py` — updated provider drafts, no-repair assertions, semantics and call-count expectations. Shared test helper changes keep downstream Retrieval tests emitting only provider-supported reference fields.

No database, Knowledge Graph, Docker, dependency or approved business question/oracle content was changed. No Git commit or push was made.

## Remaining blockers

1. Re-review the 28 stale manual-review cases against their existing rubrics and new result digest, then update the ledger only with actual review evidence.
2. Resolve or establish a separate baseline for the full backend failures outside OPT.07 before claiming full backend acceptance.
3. Run Gemini Live only when separately authorized/configured; this implementation did not use Gemini.
4. If OPT.07 is continued, first capture a clean per-file LOC and complexity baseline, then review whether `ConstraintsDraft` and the two validation entry points can be reduced without restoring fields to the provider schema or weakening any access, time, dependency, or tool-compatibility guard. This report records the issue; it does not make that further code change.
