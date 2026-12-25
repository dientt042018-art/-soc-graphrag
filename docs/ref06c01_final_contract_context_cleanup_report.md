# REF.06C.01 — Final Contract & Context Cleanup

## Verdict

**Implementation: PASS. Full backend acceptance: BLOCKED by the existing REF.05C full-suite blocker.** The focused response/investigation/workspace regression, offline verifier, Ruff and whitespace checks passed. Gemini Live quality was not evaluated. No API, Workspace v2, Knowledge Graph, provider configuration, retrieval algorithm or data was changed.

## Baseline and evidence labels

- REF.06B baseline report: 172 focused tests PASS; its offline verifier recorded 73 checks PASS; Response Generation measured 1,618 physical lines.
- Current REF.05C report records full backend acceptance as BLOCKED: two attempts ended in Windows fatal process exception `0xc0000008`, before complete test results. This task did not retry the full backend suite.
- Labels below use **VERIFIED** for inspected code or executed checks, **INFERRED** for scope conclusions from those checks, **NOT_RUN** for checks not executed, and **BLOCKED** for known acceptance blockers.
- The REF.06B benchmark fixture `backend/tests/fixtures/ref06b_response_context_benchmark.json` was left unchanged. Its stored A contexts remain intact.

## C01.01 — Caller inventory

| Caller / file | Before this change | After / disposition |
| --- | --- | --- |
| `response_generation/service.py::ResponseService.generate` | Production used the direct contract, but the method still accepted and unpacked `ReasoningResult`. | **VERIFIED:** only the direct `(QueryResult, stages, retrieval_status, hypotheses, assessments)` signature remains. |
| `response_generation/context_builder.py::build_context` | Accepted direct fields and also unpacked `ReasoningResult`. | **VERIFIED:** direct contract only. `purpose="response"` and `purpose="hypothesis"` remain explicit; the hypothesis projection keeps its existing stage/anchor behavior. |
| `graphrag/service.py::GraphRAGService.run` | Already decomposed the orchestration result before calling Response Generation. | Still calls the direct contract. Query’s internal `ReasoningResult` wrapper remains only at the orchestration result boundary. |
| `investigation/hypothesis_prompts.py::build_request` | Already supplied `query`, `stages`, retrieval status, and actual hypothesis/assessment fields to the shared builder. | Remains direct and explicitly selects hypothesis projection. |
| `response_generation/result_formatter.py::format_results` | Already received stages, hypotheses, coverage and citation callback. | Unchanged; no `ReasoningResult` dependency. |
| `response_generation/http_activity.py::http_activity` | Already received retrieval stages and objective presentations. | Unchanged; no `ReasoningResult` dependency. |
| `scripts/verify-int10e-response-generation.py` | Synthetic fixture factory returns `ReasoningResult`; live path explicitly passes its fields. | Factory remains a test fixture shape. The verifier invokes the direct service contract and was not changed. |
| `test_int10e_response_generation.py`, `test_int10f_fix01.py`, `test_int10f_fix02.py` | Tests called the old one-argument service/context form. | Test calls now unpack their fixture into the direct contract. Test-only helpers are fixture conveniences, not production compatibility paths. A regression test verifies the old call shape raises `TypeError`. |
| `api/graphrag.py::workspace_result`, `GraphRAGResult`, `scripts/verify-int10f-graphrag.py`, Workspace tests and GraphRAG metrics | Read `GraphRAGResult.reasoning` for stages, query attempts, hypothesis attempt/additional calls, status/diagnostics, or Workspace evidence serialization. | Kept at the GraphRAG orchestration boundary; Response Generation no longer depends on it. |

### Query wrapper decision

**VERIFIED:** `GraphRAGResult.reasoning` is still consumed by Workspace v2 serialization, the INT.10F verifier and integration/workspace assertions; `GraphRAGService` also reads its query, stages, status, attempts and hypothesis/assessment metrics. Removing the field now would require migrating those consumers and reshaping the orchestration result (and possibly Workspace assembly). That is wider than the Response Generation contract cleanup and risks the unchanged Workspace v2 contract. The wrapper is therefore retained at this boundary; it is not passed to `ResponseService` or `build_context`.

## C01.02 — Final Response contract

The single supported method contract is:

```python
generate(
    query: QueryResult,
    stages: tuple[RetrievalStage, ...],
    retrieval_status: str,
    *,
    hypotheses: tuple[Hypothesis, ...] = (),
    assessments: tuple[Assessment, ...] = (),
) -> ResponseResult
```

`build_context` takes the same inputs plus its explicit projection options. Existing checks for valid retrieval status, complete-stage consistency, mode/context match, environment/graph-target match, duplicate objectives and resolvable evidence remain. `ResponseResult` and provider output schema did not change. No response-side adapter, new model, validator or public contract was introduced.

## C01.04 — Objective semantic audit

The provider did not receive raw objective IDs or raw goal text. It already received each objective’s output type, backend completion/count/existence/group results, evidence-kind counts and citation aliases. REF.06B added opaque objective refs and approved criteria. This change fills concrete context gaps using fields already present in `Objective`/`Constraints`:

- Safe event type and class UID, entity type, status ID, relationship role, group-by field and explicit start/end bounds.
- `status_meaning` only for the recognized authentication event types and only for catalogued values `1 = Success`, `2 = Failure`. It is not inferred for HTTP status, DNS response code, arbitrary events or `user_start`.
- Authorized source and scope constraints are represented with request-local `SOURCE_nn` and `SCOPE_nn` aliases. Raw source IDs/scope literals are not sent.
- Literal subjects retain a safe type and request-local reference. Where a matching, already-projected entity is present in that objective’s evidence, the subject ref reuses that evidence alias. Exact subject literals in the question are replaced with the safe alias using token boundaries; raw evidence and physical graph IDs remain excluded.
- `depends_on` and `ObjectiveSubject` links resolve to opaque objective refs. Citations remain per-objective and preserve their evidence references.

| Case | Verified context distinction |
| --- | --- |
| OBJ.01 — same COUNT, failed vs successful authentication | Separate O01/O02, event type/class, status ID and catalog-backed status meaning; distinct counts and E1/E2 bindings. |
| OBJ.02 — same EVENTS, different accounts | Separate objective rows, subject types and safe account/entity refs; question literals are redacted to aliases; each row retains its evidence alias. |
| OBJ.03 — same COUNT, separate periods | Each row carries its own start/end bounds and distinct aggregation/citation; no window is copied between objectives. |
| OBJ.04 — same EVENTS, authentication vs network | Separate source event type/class constraints and evidence references. |
| OBJ.05 — dependent event search | The second row carries `depends_on: [O01]` and `objective_ref: O01`, while the two evidence bindings remain separate. |

These are deterministic synthetic fixture checks, not Gemini answer-quality evidence. Criteria are not converted into natural-language descriptions. When a subject has no matching projected entity, the context can only provide its safe generic subject alias; it cannot claim entity identity. **Privacy limitation:** hidden source/scope values are distinguishable only through opaque aliases; the provider cannot name them. The existing top-level context still reports authorized/selected scope state, not private identifiers.

## C01.05 — Context and prompt

Illustrative provider payload row before the objective binding/criteria cleanup:

```json
{"output":"COUNT","complete":true,"exact_count":7,"citations":["E1"]}
```

After, for a verified failed-authentication count:

```json
{"ref":"O01","output":"COUNT","complete":true,"exact_count":7,"criteria":{"event_type":"user_auth","class_uid":3002,"status_id":2,"status_meaning":"Failure"},"citations":["E1"]}
```

The actual context also retains safe evidence-kind counts, coverage, limitations, scope summary, citation alias mapping and verified evidence projection. No raw log, physical graph identifier or raw objective goal is included. Existing byte-budget enforcement, citation/provenance mapping and evidence validation remain.

Prompt: existing instruction already bound result/citations to opaque objective refs. It now explicitly says criteria, safe subject refs, time bounds and dependency refs define that row’s result. UTF-8 system prompt size changed from the REF.06B report’s Query 1,742 / Investigation 2,081 bytes to Query **1,866** / Investigation **2,205** bytes (+124 each). Provider schema is unchanged: Query still requires `answer`; Investigation still requires `answer` and bounded `findings`.

The response builder keeps its filtered evidence projection and explicit purpose. No JSON-to-text evidence format switch was made; that experiment belongs to REF.06C.02.

## C01.06 — Benchmark

Added `backend/tests/fixtures/ref06c01_objective_context_benchmark.json` (14 synthetic cases). It groups Single Objective (event/entity/count/exists), Multi Objective (OBJ.01–OBJ.05), Correlation, Investigation, Partial, Insufficient and Privacy. Entries store expected facts/objective-result mapping, valid citation refs, claims to avoid, A/B/C contexts, current prompt/schema and UTF-8 context/request-estimate byte sizes. B is a non-production E²-style textual rendering of the same safe fixture facts; no new generation implementation was added.

The pre-REF.06B A context is reconstructed by removing opaque objective refs from the corresponding projection. A historical provider request/prompt snapshot was not present; each entry marks this explicitly and stores the current mode prompt/schema for comparison consistency. Expected facts come from the fixed synthetic backend fixture values, not an LLM. Provider is `NOT_RUN`. The prior fixture’s A snapshots were not edited.

## Files changed for REF.06C.01

- `backend/src/soc_graphrag/modules/response_generation/service.py` — removed the `ReasoningResult` input branch and unpacking.
- `backend/src/soc_graphrag/modules/response_generation/context_builder.py` — removed wrapper input branch; included safe objective constraints, subject/dependency binding and bounded literal redaction.
- `backend/src/soc_graphrag/modules/response_generation/prompts.py` — clarified objective row binding; no provider schema change.
- `backend/tests/test_int10e_response_generation.py` — migrated calls, added direct-contract rejection and OBJ.01–05/privacy/fixture coverage.
- `backend/tests/test_int10f_fix01.py`, `backend/tests/test_int10f_fix02.py` — migrated test calls to explicit fields.
- `backend/tests/fixtures/ref06c01_objective_context_benchmark.json` — added successor benchmark; original REF.06B fixture is unchanged.
- `docs/ref06c01_final_contract_context_cleanup_report.md` — this report.

`format_results`, `http_activity`, verifier, API and Workspace files required no edits. No source file was added outside the existing test fixture and report.

### LOC

Physical lines, using the REF.06B report as the production baseline:

| Production file | REF.06B | Current | Delta |
| --- | ---: | ---: | ---: |
| `context_builder.py` | 701 | 863 | +162 |
| `service.py` | 341 | 329 | -12 |
| `prompts.py` | 111 | 113 | +2 |
| **Response Generation total** | **1,618** | **1,770** | **+152** |

The context increase implements direct subject/evidence matching, safe per-objective references and constraint projection; it is not a LOC reduction task. Test-file current line counts are 2,102 (`test_int10e_response_generation.py`), 170 (`test_int10f_fix01.py`) and 153 (`test_int10f_fix02.py`). A trustworthy pre-C01 test-file snapshot was not recorded, so no test LOC delta is claimed.

## C01.07 — Verification

| Check | Result |
| --- | --- |
| Focused response / INT.10D / INT.10F / INT.11G suite | **180 passed** in 65.13s; this includes the REF.06B focused baseline of 172 plus 8 added tests. |
| Offline `scripts/verify-int10e-response-generation.py` | **PASS, 81 checks**. The verifier runs the response test module. |
| Gemini Live | **NOT_RUN**, zero calls; semantic answer quality is not claimed. |
| Ruff check on touched Python files | **PASS**, zero diagnostics. |
| Ruff format check | **PASS**, all six changed Python files formatted; the unchanged verifier also passed format check. |
| `git diff --check` | **PASS**; Git emitted line-ending normalization warnings only. |
| Workspace v2 / direct orchestration call-flow | **VERIFIED** by focused INT.11G and INT.10F integration tests. No Workspace serialization keys/status behavior changed. |
| Runtime calls | **VERIFIED unchanged by existing spy/mock tests:** Query 2 LLM, 1 retrieval stage; Investigation survey 3 LLM, 1 stage; follow-up 3 LLM, 2 stages; catalog-unavailable and ambiguous-anchor fallback 2 LLM, 1 stage. C01 added no LLM, Planner or retrieval calls. |
| Full backend suite | **NOT_RUN / BLOCKED for acceptance** by the previously recorded REF.05C fatal Windows pytest process (`0xc0000008`). No full-system PASS is claimed. |

An initial focused run exposed a new projection regression: hypothesis-purpose contexts attempted response-only literal subject binding and raised `KeyError`. The binding was restricted to the response projection and the full focused suite then passed. A punctuation-boundary regression was also covered and corrected so a username alias does not consume sentence punctuation, while IP/host/domain tokens cannot be partially matched.

## Outstanding items

1. Query’s `GraphRAGResult.reasoning` remains an orchestration/Workspace compatibility field for the listed consumers; removing it requires a separate contract migration.
2. Full backend acceptance remains blocked/not rerun, as documented by REF.05C.
3. Gemini Live and comparative A/B/C answer scoring are not run. This benchmark prepares inputs only.
4. For source/scope-constrained objectives the provider sees opaque distinctions, not literal values; this is intentional under the current privacy policy.

**Stop point:** REF.06C.01 only. No REF.06C.02 benchmark or live model call was started. No commit or push was performed.
