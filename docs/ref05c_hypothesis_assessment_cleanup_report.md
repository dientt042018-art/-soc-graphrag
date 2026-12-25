# REF.05C — Hypothesis & Assessment Cleanup Report

## Verdict

**BLOCKED for full-backend acceptance.** The REF.05C changes pass the complete focused INT.09/10/11G regression, Ruff, the offline INT.10D verifier, fresh-process imports, and `git diff --check`. The mandatory full backend run was attempted twice but the Windows Python process terminated at about 37% with fatal exception `0xc0000008`; pytest did not produce a complete JUnit file. No Gemini Live call or runtime database access was made.

## Baseline and scope

The REF.05B acceptance report records 706 focused tests passing and full backend counts of 2,316 PASS, 62 FAIL, 61 ERROR, 19 SKIP, and 803 passing subtests. Its investigation package count is 9 files / 2,100 physical lines.

At the start of this task, counting the 9 `.py` files in the current working tree with `splitlines()` returned **2,271 lines**, rather than the report's 2,100. The initial value in this report is the measured working-tree value before REF.05C edits; the difference from the prior report is recorded as a baseline discrepancy, not attributed to this cleanup.

## REQUESTED removal and consumer analysis

`HypothesisGenerationService.generate()` had a `explicitly_requested` parameter and accepted a no-evidence `REQUESTED` branch. No production caller supplied that parameter. `hypothesis_prompts.py` serialized it in `objective_context`, exposed `activation_reason` in the provider schema, and the system prompt described the two activation types. These paths were removed in:

- `backend/src/soc_graphrag/modules/investigation/hypothesis_generation.py`
- `backend/src/soc_graphrag/modules/investigation/hypothesis_prompts.py`
- `backend/src/soc_graphrag/modules/investigation/models.py`

Generation still rejects an empty evidence basis with `MISSING_BASIS_EVIDENCE`, rejects aliases absent from the projected evidence allowlist with `UNKNOWN_BASIS`, and resolves accepted aliases to stage-one `StageEvidenceRef` values. Duplicate-key/nonfinite JSON rejection, strict model validation, byte limits, provider error handling, the single provider call, empty hypotheses, and fail-closed results remain in place. The schema marks `basis_evidence` and `facts` as non-empty arrays; empty `hypotheses` remains valid.

Two internal hypothesis fields were removed: `HypothesisDraft.activation_reason` and `Hypothesis.activation_reason`. `Assessment.activation_reason` remains `Literal["OBSERVED"]` with that default because Workspace/Frontend consumers still expect the field. `frontend/src/features/graphrag/types/graphragTypes.ts` and the Workspace/API contract were not changed. The output serializer therefore retains the public Assessment field while no longer accepting or carrying REQUESTED hypotheses.

## Dead code

`requested()` and `observed()` in `investigation/playbooks.py` had no production callers; only their dedicated tests called them. Both helpers and imports used only by those helpers were removed. Playbook `keywords` remain in the catalog and are still consumed by `investigation_seed.py`; a replacement test checks their presence. No playbook catalog resource or seed behavior changed.

## Auth Fact semantic comparison and consolidation

Before the change, `INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW` and `H03_FAILURE_CHAIN` were both returned from the same `failures` value in `evaluator._auth_facts()`. Both referred to USER_AUTH failures and shared the same `_authentication()` grouping, independent raw-reference checks, scope/source/service grouping, policy threshold, time window, coverage, and supporting/refuting/missing evidence. They had no distinct Boolean semantics.

`INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW` is now the sole canonical predicate. H03 keeps that predicate. H04 now uses it plus `LINKED_LATER_SUCCESS`; the latter still uses the existing same-context later-success check and time window. `FACT_TASKS` remains `user_auth` for the failure predicate and `user_auth` plus `ssh_login_accepted` for the linked-success predicate. Thus supplementary retrieval requirements and Planner operations are unchanged. The obsolete duplicate Fact is removed from `FactCode`, `FACT_CATALOG`, `FACT_TASKS`, and Evaluator checks. A regression test directly compares H03 and H04 failure conditions on the same inventory; existing tests continue to cover threshold, duplicate raw events, grouping mismatches, temporal boundaries, coverage and H04 behavior.

`resources/investigation_playbooks/hypotheses.json` stores playbook selection/task policy, not Fact predicate names, so it did not need a version or content change. The provider Fact schema is generated from the canonical `FACT_CATALOG` and now exposes one predicate.

## Hypothesis context and provider schema

The projected request keeps the question, expected output, criteria, subject type, initial projected evidence, coverage, semantic catalog, and applicable Fact catalog. Only `objective_context.explicitly_requested` was removed. No raw log, normalized payload, trusted identity, objective ID, or additional stage data was added.

Provider hypothesis objects now contain `statement`, non-empty `basis_evidence`, and non-empty `facts`; `activation_reason` is absent. An output that still supplies `activation_reason` is rejected by strict model validation. `ReasoningResult` remains the intermediate input to the existing context projection; changing that boundary belongs to REF.06.

Using the same INT.10D hypothesis fixture and limits:

| Measure | Before | After | Change |
| --- | ---: | ---: | ---: |
| Projected context payload | 2,773 bytes | 2,440 bytes | -333 |
| Provider schema JSON | 762 bytes | 674 bytes | -88 |
| Total measured request (`SYSTEM_PROMPT` + payload + schema) | 4,936 bytes | 4,489 bytes | -447 |

These are UTF-8 byte measurements from the local fixture, not Gemini token or latency measurements. No live provider was used.

## Evidence Assessment preservation

The only Evaluator logic change removes the duplicate Fact result and passes the fixed public Assessment activation value through its model default. Inventory validation, event provenance and raw-reference independence, subject and authority checks, time-window validation, EC.01 witnesses, authentication grouping, HTTP/alert policy, coverage, evidence partitions, and TRUE/FALSE/UNKNOWN and status-priority rules were not changed. No verdict or Assessment is delegated to the LLM.

## Runtime call counts

Existing spy/mock assertions ran in the focused suite and passed. Counts match REF.05B:

| Scenario | LLM calls | Planner calls | RetrievalService calls / stages |
| --- | ---: | ---: | ---: |
| Query | 2 | 2 | 1 / 1 |
| Investigation survey | 3 | 6 | 1 / 1 |
| Investigation follow-up | 3 | 8 | 2 / 2 |
| Catalog unavailable fallback | 2 | 3 | 1 / 1 |
| Ambiguous anchor fallback | 2 | 3 | 1 / 1 |

Incremental planning and both retrieval-only fallback paths remain unchanged. Counts were measured by the existing mocked clients/spies, not live services.

## Files changed

Production files:

- `backend/src/soc_graphrag/modules/investigation/models.py`
- `backend/src/soc_graphrag/modules/investigation/hypothesis_generation.py`
- `backend/src/soc_graphrag/modules/investigation/hypothesis_prompts.py`
- `backend/src/soc_graphrag/modules/investigation/playbooks.py`
- `backend/src/soc_graphrag/modules/investigation/evaluator.py`

Tests/verifiers:

- `backend/tests/test_int10d_hypothesis_generation.py`
- `backend/tests/test_int10d_evidence_reasoning.py`
- `backend/tests/test_int10d_evidence_planning.py`
- `backend/tests/test_int10e_response_generation.py`
- `backend/tests/test_int10f_graphrag_integration.py`
- `scripts/verify-int10e-response-generation.py`
- `scripts/verify-int10f-graphrag.py`

No production file, module, dependency, or resource file was added or removed. The package remains 9 files. Its measured LOC changed from 2,271 to 2,170 (-101). The five modified production files account for 1,337 lines before and 1,236 after (-101); the other four package files were unchanged. This is a measured reduction from the working-tree start, not a count of code moved from another module.

Focused test node changes: baseline 706 PASS; current 701 PASS; no shared PASS node regressed. Four `requested()` parameter cases, the `observed()` test, and tests for the unsupported no-evidence REQUESTED branch were removed/replaced. The explicit-request dimension was removed from an initial-failure test (four cases became two). Replacement coverage checks public Assessment serialization, preserved seed keywords, missing basis rejection, empty-list behavior, rejection of the retired provider field, and H03/H04 predicate equivalence. JUnit comparison found 14 old node IDs removed and 9 added, for five fewer collected focused cases; the changed IDs correspond to those contract updates and equivalent replacement cases.

## Verification

- Focused INT.09/10/11G: **701 PASS** (baseline 706 PASS; no regression among common node IDs).
- `scripts/verify-int10d-evidence-reasoning.py`: **74 PASS**, offline; runtime `NOT_RUN`, `live_llm_calls=0`.
- Ruff on Investigation, related tests and touched verifier fixtures: **0 diagnostics**.
- Fresh-process import of `InvestigationOrchestrator`, `HypothesisGenerationService`, and Assessment compatibility: **PASS**.
- `git diff --check`: **PASS** (Git printed existing LF/CRLF normalization warnings only).
- Full backend collection: **2,453 tests collected** versus 2,458 in the REF.05B baseline.
- Full backend execution: attempted twice; both processes ended around 37% with `Windows fatal exception: code 0xc0000008`. The first stack was in `knowledge_graph/synchronization/repository.py` during a test fixture; the second was in pytest/pathlib while reporting a test location. Neither run produced a complete JUnit file. The affected synchronization/pytest code is outside REF.05C. Because execution did not finish, the complete baseline FAIL/ERROR/SKIP node comparison cannot be certified.
- Gemini Live and runtime database: **NOT RUN**.

## Compatibility and deferred work

Workspace v2 keeps `Assessment.activation_reason=OBSERVED`; Frontend types and consumers are unchanged. Internal Hypothesis no longer carries activation reason. The response context projection and `ReasoningResult` boundary remain unchanged and can be revisited in REF.06. There is no resource migration because the playbook JSON does not contain Fact codes. Full backend regression remains the acceptance blocker above.

## Conclusion

The cleanup implementation and focused behavior checks pass, with no focused regressions and unchanged mocked runtime call counts. REF.05C is **BLOCKED**, not fully accepted, because full backend regression could not complete under the current Windows test process failure.
