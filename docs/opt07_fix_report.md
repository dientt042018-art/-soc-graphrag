# FIX OPT.07 — Contract simplification report

## Changes

- Removed `ObjectiveDraft`, `ObjectiveReferenceDraft`, and `ConstraintsDraft`. Gemini, the offline corpus, and Backend now use `Interpretation` and `Objective` directly.
- Removed `goal` from the contract and workspace API serialization. `ObjectiveSubject` now contains only the referenced objective ID. Dependency and reference type are read from the referenced Objective. Objective itself has no `depends_on` field or compatibility property, and Gemini is not asked to produce one.
- Removed `_provider_objectives()` and `validate_internal()`. `validate()` now accepts provider interpretations and backend Objective tuples and sends both through the same checks. Removed duplicate checks for multiple references and repeated literal types that the Planner already rejects. Kept reference existence/type, cycle, time, scope, source, literal, and domain checks.
- Updated Planner, investigation construction, response context, diagnostics, API/TypeScript contract, tests, verification scripts, and the approved evaluation corpus. Refreshed the review ledger's corpus digest; individual review-result digests were left intact.
- `depends_on` remains in the compiled RetrievalStep contract and is populated from Objective references. `result_type` remains in execution bindings and safe response context, derived from the referenced Objective. Neither field is part of Gemini's Objective schema or the Objective/ObjectiveSubject contract.

## Production LOC

Counts use PowerShell `Get-Content | Measure-Object -Line` on the same 11 production files. The “before” values are the counts captured before edits; the context builder baseline is 833 lines, derived from its net two-line reduction (the reference-type expression grew by two lines while redundant dependency assembly lost four). A previous scratch total was arithmetically inconsistent; the table below is the recomputed total for these files only.

| File | Before | After | Delta |
| --- | ---: | ---: | ---: |
| `graphrag/query_models.py` | 251 | 167 | -84 |
| `graphrag/validator.py` | 475 | 370 | -105 |
| `graphrag/query_understanding.py` | 139 | 124 | -15 |
| `graphrag/business_evaluation.py` | 566 | 461 | -105 |
| `graphrag/output_diagnostics.py` | 396 | 366 | -30 |
| `investigation/objective_builder.py` | 464 | 436 | -28 |
| `investigation/investigation_seed.py` | 86 | 77 | -9 |
| `graph_retrieval/planner.py` | 389 | 356 | -33 |
| `response_generation/context_builder.py` | 833 | 831 | -2 |
| `api/graphrag.py` | 379 | 352 | -27 |
| `frontend/.../graphragTypes.ts` | 59 | 57 | -2 |
| **Total** | **4,037** | **3,597** | **-440** |

## Verification

- INT.10A–10F and INT.11G regression: **605 passed**.
- INT.09 regression: **111 passed**.
- Ruff on changed Python implementation, tests, and verification scripts: **passed**.
- `git diff --check`: **passed**. Git printed existing LF-to-CRLF advisory warnings.
- Frontend typecheck: **blocked by existing errors outside the touched TypeScript contract**, including `HypothesisAssessment.tsx` missing `NOT_OBSERVED` and multiple strict-index errors in `ResponsePanel.tsx`. No error points to the updated GraphRAG objective type.

## Verdict

The requested duplicate Objective models and conversion paths are removed, `goal` is absent from the Objective/API payload, and measured production LOC for the affected set decreased by 440 lines. Backend regression and Ruff passed. Frontend typecheck remains blocked by unrelated existing diagnostics, so the whole workspace is not fully clean.
