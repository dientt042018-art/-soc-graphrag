# REF.06B – Response Generation Refactoring Report

## Verdict

**PASS for the REF.06B implementation scope, with acceptance limits recorded below.** The response boundary now supports direct existing Query and retrieval models, the production GraphRAG caller uses that boundary, objective rows carry safe request-local references, and the shared evidence projection has an explicit purpose. No validator, provider schema, public response model, Workspace v2 contract, retrieval algorithm, or investigation assessment semantics were changed.

Full backend acceptance remains **BLOCKED** by the earlier REF.05C Windows fatal-process result. Gemini semantic quality is **NOT_RUN**; this change was verified with offline fixtures and mocks only.

## Baseline and source review

- SOC repository at start: `D:\soc-graphrag`, HEAD `690dc8f25cecd6ffc61e537e4a2a58046dae7501`.
- The working tree already contained uncommitted REF.03A–05C changes. They were preserved; no checkout, reset, or revert was performed.
- REF.06A recorded a pre-change Response Generation inventory of 8 Python files / 1,550 physical lines.
- Focused baseline before this change: **165 passed** across hypothesis generation, Response Generation, INT.10F and Workspace tests.
- REF.05C acceptance status from the existing report: **BLOCKED**. It records 701 focused tests and 74 offline verifier checks passing, while two full-suite attempts ended in Windows fatal exception `0xc0000008` without a complete JUnit result. This task did not rerun the full backend suite.

### E²GraphRAG implementation checked

Directly inspected the repository’s `master` versions of `query.py`, `prompt_dict.py` and `main.py`:

- `Retriever.format_res()` joins contiguous retrieved chunks into a text evidence block.
- `QA_prompt_options` / `QA_prompt_answer` place the question and formatted evidence into one grounded-answer prompt.
- `main.py` retrieves evidence, builds that prompt and performs one answer-generation call.

The source pages inspected were [query.py](https://github.com/YiboZhao624/E-2GraphRAG/blob/master/query.py), [prompt_dict.py](https://github.com/YiboZhao624/E-2GraphRAG/blob/master/prompt_dict.py) and [main.py](https://github.com/YiboZhao624/E-2GraphRAG/blob/master/main.py). GitHub’s served pages did not expose a latest commit hash, and the repository history endpoint could not be read in this environment. Therefore the source branch is recorded as `master`; an immutable upstream commit is **NOT_VERIFIED**.

| E²GraphRAG function | SOC function | Shared responsibility | Necessary SOC difference | Redundant complexity found |
| --- | --- | --- | --- | --- |
| `Retriever.format_res()` | `context_builder.build_context()` plus `result_formatter.format_results()` | Turn verified retrieval output into model-ready evidence | SOC retains objective coverage, exact counts, stage-aware evidence references, provenance aliases, approved field filtering and local HTTP detail | No duplicate retrieval or evidence summarizer was found |
| `QA_prompt_options` / `QA_prompt_answer` | `prompts.system_prompt()` / `build_prompt()` | Bind original question and retrieved evidence to a grounded answer | Per-mode structured output and citations are required to validate and return SOC evidence | None removed; existing prompt/schema split remains useful |
| `main.py` retrieval→generation flow | `ResponseService.generate()` | One response-generation call after retrieval | SOC must gate unusable upstream results, retain local structured results and validate citations | No second LLM call or response-side retrieval found |

The shared principle was retained. SOC’s privacy projection, objective binding, strict JSON/citation validation and backend-owned assessments remain necessary controls; E²GraphRAG does not supply those SOC contracts.

## Changes

| File | Change |
| --- | --- |
| `backend/src/soc_graphrag/modules/response_generation/service.py` | Added direct `(QueryResult, stages, retrieval_status, hypotheses, assessments)` input. Kept a temporary `ReasoningResult` compatibility path for existing internal callers. Added retrieval status and complete-stage consistency gates; preserved upstream status/fallback handling and one provider call. |
| `backend/src/soc_graphrag/modules/response_generation/context_builder.py` | Made projection purpose explicit (`response` or `hypothesis`) instead of inferring it from `measure_request`. Accepts the direct models and temporarily supports the old wrapper call. Added opaque per-objective `ref` only to response projection; kept hypothesis projection’s numbered anchor format and safe evidence logic. |
| `backend/src/soc_graphrag/modules/response_generation/result_formatter.py` | Takes stages and hypotheses directly; continues validating hypothesis evidence references and formats each objective locally. |
| `backend/src/soc_graphrag/modules/response_generation/http_activity.py` | Takes retrieval stages directly; the local HTTP activity filtering and output contract are unchanged. |
| `backend/src/soc_graphrag/modules/response_generation/prompts.py` | Added instruction to keep results/citations bound to their opaque objective row and not disclose internal IDs. Provider schema is unchanged. |
| `backend/src/soc_graphrag/modules/graphrag/service.py` | Calls Response Generation with direct fields. `ReasoningResult` remains in `GraphRAGResult` and Query orchestration for existing Workspace v2/metrics compatibility. |
| `backend/src/soc_graphrag/modules/investigation/hypothesis_prompts.py` | Passes direct fields to the shared projection and explicitly selects `purpose="hypothesis"`; the existing anchor-filtered `initial` result remains the only input. |
| `backend/tests/test_int10e_response_generation.py` | Added direct Query contract, invalid-status, stage/status mismatch, same-output objective binding, explicit projection-purpose and saved benchmark parity tests. |
| `backend/tests/test_int10f_graphrag_integration.py` | Updated the response spy to accept the explicit input contract. |
| `scripts/verify-int10e-response-generation.py` | Uses the direct contract in its opt-in live path. The verifier was run offline only. |
| `backend/tests/fixtures/ref06b_response_context_benchmark.json` | Saved five synthetic A/B/C context comparison cases for later quality evaluation. B is a stored E²-style text formatting only, not a production generation engine. |

No new business module or dependency was added. `models.py`, `validator.py`, `ResponseResult`, public API and Workspace v2 JSON are unchanged.

## Input contract and call flow

Before, Response Generation required `generate(ReasoningResult)`, including Query’s investigation-shaped wrapper. It consumed only the query, retrieval stages/status, hypotheses and assessments.

The production contract is now:

```python
generate(
    query: QueryResult,
    stages: tuple[RetrievalStage, ...],
    retrieval_status: str,
    *,
    hypotheses=(),
    assessments=(),
) -> ResponseResult
```

Query passes no hypothesis or assessment objects. Investigation passes its actual objects. The old wrapper is accepted temporarily by `ResponseService` and `build_context` so existing internal/test callers continue to work; it is not used by the production GraphRAG→Response call or the verifier’s live path. Removing the wrapper from `GraphRAGResult` itself is deferred because that would need a separate Workspace v2 compatibility migration in REF.06C.

Call flow remains:

```text
Query / Investigation result
  → one shared safe evidence projection (explicit purpose)
  → local backend result formatting + citation map
  → one Gemini response call when eligible
  → existing strict response validation
  → ResponseResult / unchanged Workspace v2 serialization
```

The context builder still checks mode, environment/target, stage uniqueness and evidence-reference resolution. It still rejects failed executions, filters provider-visible fields, applies the same byte budget, and maps aliases back to backend-held references. No defense-in-depth check was removed.

## Objective binding and context comparison

Response context now assigns `O01`, `O02`, etc. in stable coverage order. Each row retains its own evidence aliases, safe output/status/count/existence criteria and available approved constraint fields. Raw objective IDs, raw goal text and literal subjects are not sent to Gemini. Backend `ResponseContext.coverage`, objective presentations and citations retain the original objective IDs and evidence references.

Representative synthetic count row:

```json
// Before: objective row had no binding token
{"retrieved_evidence":{"aggregations":1},"cloud_evidence":{"aggregations":1},"citations":["E1"],"output":"COUNT","complete":true,"exact_count":7}
// After
{"ref":"O01","retrieved_evidence":{"aggregations":1},"cloud_evidence":{"aggregations":1},"citations":["E1"],"output":"COUNT","complete":true,"exact_count":7}
```

The saved fixture is `backend/tests/fixtures/ref06b_response_context_benchmark.json`. A is the pre-REF.06B response projection reconstructed from the exact pre-change behavior: same response payload with the new `ref` omitted and the previous prompt text. B stores the question plus E²-style formatted objective/evidence text over the same safe projection. C stores the new JSON response projection. No model was called to create this fixture.

| Synthetic fixture | A→C context payload bytes | A→C total provider-request estimate bytes | B formatted bytes |
| --- | ---: | ---: | ---: |
| `count` | 488 → 500 (+12) | 2,106 → 2,361 (+255) | 316 |
| `entities` | 472 → 484 (+12) | 2,090 → 2,345 (+255) | 300 |
| `correlation` | 706 → 718 (+12) | 2,324 → 2,579 (+255) | 532 |
| `UC.01` | 1,049 → 1,061 (+12) | 3,345 → 3,600 (+255) | 527 |
| `UC.02` | 508 → 520 (+12) | 2,787 → 3,042 (+255) | 312 |

Each fixture has one objective, so the context alias adds 12 UTF-8 bytes. The request estimate adds another 243 bytes from the new system-prompt instruction. Provider request estimates include the existing system prompt and schema. They are bytes, not token measurements. The saved parity test removes `ref` from C and confirms exact equality with A; event attributes, relationship/correlation rows and basis, aggregates, coverage, citations, limitations and privacy projection therefore remain present. The multi-objective regression separately checks two `EVENTS` objectives with distinct status criteria, `O01`/`O02`, and disjoint evidence aliases.

`measure_request` now controls measurement only. The explicit purpose controls envelope shape. Tests confirm the Response envelope has no hypothesis-only retrieval-status field, while the hypothesis envelope keeps stage references and the existing anchor projection. Existing R4 anchor-isolation tests pass.

## Prompt and schema

- Query response schema is unchanged: required `answer` only.
- Investigation response schema is unchanged: required `answer` and `findings`, with the same hypothesis/citation bounds.
- The prompt gained one objective-binding instruction; no question/oracle examples or new semantic answers were added.
- System prompt UTF-8 bytes: Query 1,499 → 1,742 (+243); Investigation 1,838 → 2,081 (+243).
- Response Generation still calls the provider once per eligible response. Backend continues to own exact count, existence, correlation, provenance, coverage and assessment decisions.

## LOC

Physical line counts (`Get-Content .Count`) for the Response Generation module use the REF.06A baseline report and current working tree:

| File | Before | After | Delta |
| --- | ---: | ---: | ---: |
| `response_generation/__init__.py` | 10 | 10 | 0 |
| `context_builder.py` | 679 | 701 | +22 |
| `http_activity.py` | 90 | 87 | -3 |
| `models.py` | 115 | 115 | 0 |
| `prompts.py` | 108 | 111 | +3 |
| `result_formatter.py` | 82 | 82 | 0 |
| `service.py` | 295 | 341 | +46 |
| `validator.py` | 171 | 171 | 0 |
| **Response Generation total** | **1,550** | **1,618** | **+68** |

The two production call-site files were 215 → 220 (`graphrag/service.py`, +5) and 219 → 225 (`investigation/hypothesis_prompts.py`, +6). The opt-in verifier changed 272 → 279 lines (+7) to use the direct input contract. Combined affected production total: **1,984 → 2,063 (+79)**. This is not a LOC-reduction milestone; the increase is from an explicit contract, status consistency checks and objective-binding guidance. Test/fixture sizes after this work are `test_int10e_response_generation.py` 1,648 lines, `test_int10f_graphrag_integration.py` 658 lines and benchmark JSON 556 lines. Test-file pre-change counts were not captured independently, so no test LOC delta is claimed.

## Verification

| Check | Result |
| --- | --- |
| Focused regression: hypothesis generation, INT.10E, INT.10F.01/.02, GraphRAG integration and INT.11G Workspace | **172 passed** |
| `scripts/verify-int10e-response-generation.py` offline | **PASS, 73 checks** |
| Same verifier live path | **NOT_RUN, 0 Gemini calls** |
| Ruff check on changed Python files | **PASS** |
| Ruff format check on changed Python files | **PASS** |
| `git diff --check` | **PASS** (Git printed CRLF normalization warnings for existing working-tree files; no whitespace error) |
| Full backend regression | **NOT_RUN**; prior REF.05C full acceptance remains BLOCKED as described above |
| Gemini semantic quality / token count | **NOT_RUN** |

Call-flow coverage in the focused mock integration suite remains:

| Flow | Total LLM calls | Retrieval stages | Response calls |
| --- | ---: | ---: | ---: |
| Query success | 2 | 1 | 1 |
| Investigation, no follow-up | 3 | 1 | 1 |
| Investigation with follow-up | 3 | 2 | 1 |
| Catalog-unavailable / ambiguous-anchor fallback | 2 | 1 | 1 |

The integration tests also spy on Planner and RetrievalService calls; those counts and incremental planning assertions passed unchanged. No new planner or retrieval call was added by Response Generation.

Privacy/citation/compatibility checks passed within the focused suite: secret and graph-ID filtering, withheld question handling, strict citation validation, cross-stage references, backend-only local HTTP paths, fallback result preservation, and Workspace v2 serialization. The benchmark and mock tests are not evidence of Gemini answer quality.

## Outstanding items and REF.06C

1. Remove the temporary `ReasoningResult` compatibility input after all internal callers and test helpers use the direct contract; decide separately whether Query’s `GraphRAGResult.reasoning` wrapper can change without modifying Workspace v2.
2. Run the full backend acceptance only when the known Windows fatal test-process issue is resolved; compare results against the documented REF.05C baseline.
3. Run the approved live quality benchmark in REF.06C with the same synthetic or approved data, LLM settings and privacy policy. The current A/B/C fixture stores input projections only; semantic output scoring remains not run.
4. Pin an immutable E²GraphRAG source commit if the repository history endpoint becomes accessible.

No changes were made to Knowledge Graph, Graph Retrieval algorithms, Data Pipeline, Hypothesis Generation rules, Evidence Assessment semantics, public API, Workspace v2, database or provider configuration. No Gemini Live call, commit or push was performed.
