# REF.05B – Investigation Module & Orchestration Refactoring

## 1. Baseline and scope

REF.05A recorded 10 Python files and 1,982 physical lines in `modules/evidence_reasoning/`. Before implementation, the focused INT.09/10/11G suite was rerun against the existing virtual environment and passed 681 tests. The working tree already contained uncommitted REF.03A–C and REF.04A–B work; those changes were preserved. No commit, push, Gemini call, live verifier, or database operation was performed.

## 2. Module tree and migration

The investigation package now has 9 Python files (2,100 physical lines):

```text
investigation/
├── __init__.py
├── evaluator.py
├── hypothesis_generation.py
├── hypothesis_prompts.py
├── investigation_seed.py
├── models.py
├── objective_builder.py
├── playbooks.py
└── service.py
```

The package was renamed from `evidence_reasoning`; `orchestrator.py` became `service.py`; `selector.py` was removed after its runtime selection logic moved into `playbooks.py`. The package moved from 10 files/1,982 physical lines to 9 files/2,100 physical lines: one fewer file and 118 more physical lines. The additional lines implement catalog-failure handling, explicit ambiguous-anchor handling, and Investigation-owned seed recovery. This is not a reduction in LOC; no validation or investigation behavior was removed to meet a code budget.

Migration matrix:

| Before | After | Action |
| --- | --- | --- |
| `evidence_reasoning/__init__.py` | `investigation/__init__.py` | Moved; exports preserved |
| `evidence_reasoning/orchestrator.py` | `investigation/service.py` | Moved; class name `InvestigationOrchestrator` preserved |
| `evidence_reasoning/selector.py` | `investigation/playbooks.py` | Selection and tested helpers consolidated; old file removed |
| Other seven `evidence_reasoning/*.py` files | Same names under `investigation/` | Moved without changing their domain contracts |
| `graphrag/query_understanding.py` | Same path | Removed Investigation seed recovery responsibility |
| Production callers, tests, scripts/verifiers | Same paths | Imports updated to the new package/service paths |

Repository-wide search found no `modules.evidence_reasoning`, `investigation.orchestrator`, or `investigation.selector` references in `backend/src`, `backend/tests`, or `scripts`. No duplicate production package or compatibility shim remains. `InvestigationOrchestrator` remains exported from `investigation` to preserve Python caller compatibility. GraphRAG/Response models and Workspace serialization were not redesigned.

## 3. Catalog optionality

| Catalog state | Behavior |
| --- | --- |
| Valid, one eligible Playbook anchor | Existing survey → hypothesis generation → optional follow-up → assessment workflow |
| Valid, no eligible anchor | Initial validated objectives are retrieved; no hypothesis or assessment is created; existing `NO_UNAMBIGUOUS_PLAYBOOK_SUBJECT` diagnostic is retained |
| Missing/unreadable resource | Safe initial retrieval may proceed after the existing query and planner checks; `PLAYBOOK_CATALOG_UNAVAILABLE` is returned; result is marked PARTIAL when retrieval itself completes |
| Invalid JSON/UTF-8/schema/policy/document dependency | Safe initial retrieval may proceed after the same checks; `PLAYBOOK_CATALOG_INVALID` is returned; no Playbook task, hypothesis generation, or assessment runs |
| Initial QueryResult invalid or planner rejects it | No retrieval; existing blocked/error result is preserved with catalog diagnostic where applicable |
| Retrieval fails/blocks/returns partial | Upstream retrieval status is preserved; fallback is not presented as a completed investigation |

`load_catalog()` remains strict and validates JSON, schema, document existence, non-empty content, and UTF-8. The service catches only expected resource/configuration exceptions, not arbitrary exceptions. `investigation/playbooks.py:load_catalog`; `investigation/service.py:InvestigationOrchestrator.__init__, run, _retrieval_only`.

## 4. Anchor selection

Previously, candidate ordering could select the first matching Objective. Now `select_playbook()` returns no match for zero candidates, returns the sole unique eligible candidate, and raises `AmbiguousPlaybookAnchor` for multiple candidates. The unique-key check accounts for Playbook, literal subject, Objective ID, and source/scope/time authority. Different Objective IDs remain distinct even when subject and authority are the same; no heuristic based on goal text, keyword, or list order was added. The orchestrator uses retrieval-only fallback with `AMBIGUOUS_PLAYBOOK_ANCHOR` and does not generate hypotheses. Tests verify reversing ambiguous Objective order does not cause an arbitrary anchor selection. `investigation/playbooks.py:select_playbook`; `investigation/service.py:InvestigationOrchestrator.run`.

## 5. Orchestration, seed ownership, and preserved planning

The orchestrator now has a shared `_retrieval_only()` path for no-Playbook, catalog-unavailable, and ambiguous-anchor cases. It retains separate diagnostics and status semantics. The catalog-unavailable branch cannot run survey Playbook tasks, Hypothesis Generation, or Evaluator. A completed retrieval in this branch is PARTIAL because the requested investigation was not performed. No assessment is fabricated.

Investigation seed recovery moved from the Query Understanding runtime path to `InvestigationOrchestrator._recover_seed()`. `investigation_seed()` receives the already loaded catalog snapshot. Recovery remains restricted to INVESTIGATION, the existing clarification reasons, full-match input, validated IP, and selected-scope checks; it does not add time constraints or LLM calls. Query Understanding no longer imports or calls the seed helper. No regex expansion was made.

Incremental `objective_builder.build()` and `plan_supplementary()` behavior was preserved: per-candidate validation/planning, partial candidate acceptance, dependency order, coverage checks, anchor proof, trusted-stage validation, EC.01 binding, remaining budget, and source/scope/time authority remain intact. No batch planning or Planner/Executor changes were made.

## 6. Calls and contracts

No LLM or RetrievalService call was added to successful paths. REF.04B baseline counts remain the applicable measured counts; they were not re-measured in this milestone: Query 1 RetrievalService / 2 Planner / 2 LLM; Investigation survey 1 stage / 6 Planner / 3 LLM; follow-up 2 stages / 8 Planner / 3 LLM. This change makes no claim of reducing Planner calls. Catalog-unavailable and ambiguity fallback use one retrieval stage and do not call Hypothesis Generation or Evaluator.

`ReasoningResult`, Hypothesis, Assessment, RetrievalStage, Objective, public API schema, and Workspace v2 were retained. `InvestigationOrchestrator` class name and `investigation` package export remain stable. No Knowledge Graph, Data Pipeline, frontend, or resource path change was made.

## 7. Verification

| Check | Result |
| --- | --- |
| Focused pre-change baseline | 681 passed |
| Focused INT.09/10/11G after change | **706 passed in 106.03s** after adding two call-count acceptance cases |
| Ruff on affected investigation/integration/test/script paths | **Passed**; 15 import-order diagnostics were fixed |
| Fresh-process imports: investigation, GraphRAG, graph_retrieval, response_generation, API | **Passed** |
| Stale package/module import search in `backend/src`, `backend/tests`, `scripts` | **No matches** |
| `git diff --check` | **Passed** (Git printed line-ending normalization warnings only) |
| Full backend, no exclusions | 2,316 passed, 62 failed, 61 errors, 19 skipped, 803 subtests passed; all tests collected |

The worker collection error came from `worker/__init__.py` containing a byte-for-byte misplaced copy of `modules/source_registry/service.py`, which imported nonexistent `worker.credentials` and related modules. Git HEAD had an empty worker package marker; it was restored to empty without changing Worker runtime modules. This was an accidental working-tree regression during the REF.05B implementation window, not a consequence of the Investigation import migration. Full backend now collects and runs without exclusions: 2,316 passed, 62 failed, 61 errors, 19 skipped, 803 subtests passed. The `backend/.pytest_cache/ref05b-acceptance.xml` JUnit was compared case-by-case with `backend/.pytest_cache/ref04b-final.xml`: every baseline FAIL, ERROR, and SKIP has the same node ID and status; no new failures/errors/skips. All 25 added cases passed. No INT.09/10/11G tests failed.

## 8. Remaining work and verdict

REQUESTED activation and duplicate Auth Fact policy remain for REF.05C. `ReasoningResult` compatibility remains for REF.06. Objective Builder incremental planning and its Planner-call count remain unchanged by design. Full backend acceptance remains blocked by the worker collection issue and the existing broader baseline failures/errors.

**Verdict: PASS.** REF.05B focused regression passes and full-suite FAIL/ERROR/SKIP node IDs and statuses match REF.04B exactly. Changes remain uncommitted.
