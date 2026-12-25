# REF.06A – Response Generation Logic & Contract Audit

## Kết luận và phạm vi

Đây là audit trên working tree hiện tại, không phải xác nhận các thay đổi REF trước đó bằng một lượt regression mới. Không sửa production code, API, frontend, dữ liệu hay cấu hình. Không gọi Gemini, Neo4j hoặc dịch vụ runtime. Thay đổi của REF.06A chỉ là báo cáo này.

**Verdict cho REF.06A: PASS cho audit; chưa phải nghiệm thu runtime.** Mã nguồn cho thấy Response Generation đã dùng chung hai mode và bảo toàn kết quả Backend, nhưng boundary đầu vào vẫn buộc Query biểu diễn kết quả như `investigation.models.ReasoningResult`. Có một hạn chế nghiệp vụ cụ thể: context gửi LLM không có ID hoặc goal của từng Objective, nên câu trả lời tự nhiên cho nhiều Objective có thể làm mờ quan hệ giữa kết quả và mục tiêu. Đây là điểm cần chốt trước REF.06B.

REF.05C không có báo cáo acceptance mới hơn báo cáo cleanup đã đọc. Báo cáo đó ghi 701 focused tests và 74 offline verifier checks PASS; hai lượt full backend dừng với Windows fatal exception `0xc0000008`, không có JUnit hoàn chỉnh. Do đó full backend acceptance của REF.05C vẫn **BLOCKED**. Không suy ra full suite PASS từ các lượt focused.

## 1. Baseline và nguồn kiểm tra

Đã đọc `docs/ref04b_direct_query_orchestration_report.md`, `docs/ref05b_acceptance_verification_report.md`, `docs/ref05c_hypothesis_assessment_cleanup_report.md`; không tìm thấy báo cáo REF.05C acceptance riêng. Các kết quả trước đó trong báo cáo tương ứng là baseline lịch sử, không được chạy lại ở công đoạn audit này.

Đã đọc toàn bộ `backend/src/soc_graphrag/modules/response_generation/`, các model/service liên quan trong GraphRAG và Investigation, hypothesis request builder, các consumers API/Workspace/Frontend, test và verifier liên quan. Repository đang có nhiều thay đổi chưa commit thuộc REF.03A–05C; được giữ nguyên. Không stage hoặc sửa các thay đổi đó.

## 2. Response Generation file inventory

LOC là số dòng vật lý, đếm bằng `Get-Content ... .Count` trên working tree hiện tại.

| File | LOC | Trách nhiệm thực tế và chính | Production caller / đầu vào → đầu ra | Dependency đáng chú ý | Đánh giá |
| --- | ---: | --- | --- | --- | --- |
| `response_generation/__init__.py` | 10 | Public exports `Citation`, `GeneratedResponse`, `ResponseContext`, `ResponseResult`, `ResponseService` | `GraphRAGService` import service; verifier import package | Re-export model/service nội bộ | KEEP; không có logic trùng |
| `context_builder.py` | 679 | `coverage_of`, `_safe_row`, `build_context`; xác minh target/mode/evidence refs, chiếu dữ liệu cho cloud, gán citation aliases, lọc trường, đo ngân sách và truncate | `ResponseService.generate`; được truyền làm `project` cho `HypothesisGenerationService`; nhận `ReasoningResult` → `ResponseContext` | Query, Graph Retrieval, Investigation, schema v2.1 và `prompts.request_bytes` | KEEP; là nơi có giá trị bảo mật/citation lớn nhất, nhưng input boundary đang gắn Investigation |
| `http_activity.py` | 90 | Lọc và hiển thị HTTP activity cục bộ; giới hạn 20 rows, lọc method/status/time/path | `result_formatter.http_activity`; reasoning → `HTTPActivityList` | Query `Output`, Investigation stage/reference, response models | KEEP; riêng trách nhiệm local view, không gửi path lên Gemini |
| `models.py` | 115 | Context, citation, coverage, finding, output, diagnostic, generation metadata và public `ResponseResult` | Tạo/validate trong module; `ResponseResult` đi qua API/Workspace | Graph Retrieval status, Query mode/output và Investigation Hypothesis/Assessment/reference | KEEP; public contract có consumers thực |
| `prompts.py` | 108 | Provider JSON Schema, mode-specific system prompt, JSON encoding và request-byte estimate | `context_builder.request_bytes`; `ResponseService.build_prompt` | Query `Mode`, response models | KEEP; schema/prompt có trách nhiệm khác service |
| `result_formatter.py` | 82 | Tạo kết quả có cấu trúc theo Objective, citation cục bộ, xác minh basis refs, gọi HTTP formatter | `ResponseService.generate`; reasoning + coverage + cite callback → objective presentations và HTTP list | Investigation, Query output, ContextError, HTTP formatter | KEEP; không thay thế được câu trả lời LLM |
| `service.py` | 295 | Điều phối upstream gate, context, formatting, fallback, một provider call, validation, metadata và ResponseResult | `GraphRAGService.run`; `generate(ReasoningResult)` → `ResponseResult` | LLM client, Query, Graph Retrieval, Investigation và toàn bộ components response | KEEP; cần sửa boundary ở REF.06B/06C nếu được duyệt |
| `validator.py` | 171 | Strict JSON, Pydantic/schema limits, citation/hypothesis refs, prose security checks | `ResponseService.generate` | Import helper private từ Query Understanding và regex private từ context builder | KEEP; chỉnh dependency direction, không bỏ các guard |
| **Tổng** | **1.550** | **8 file Python** |  |  | Không có file production nào được chứng minh là không còn caller |

### Test, script và verifier callers

- `backend/tests/test_int10e_response_generation.py`: mock provider và fixture tổng hợp; kiểm tra mode/schema/citation, allowlist/private filtering, size budget, empty/partial/failure, multi-stage references và fallback.
- `backend/tests/test_int10f_fix01.py`, `test_int10f_fix02.py`: regression cho giới hạn context, output diagnostics và fallback/security behavior.
- `backend/tests/test_int10f_graphrag_integration.py`: mock pipeline, call counts và integration Query/Investigation.
- `backend/tests/test_int11g_graphrag_workspace.py`: Workspace serialization, citation/evidence consistency và hide-evidence guard.
- `backend/tests/test_int10d_hypothesis_generation.py`: dùng `build_context` làm projector cho request sinh hypothesis, đồng thời kiểm tra private-value filtering.
- `scripts/verify-int10e-response-generation.py`: chạy test offline; `--live` gọi Gemini với năm synthetic fixtures, không phải Development data. Không chạy `--live` trong REF.06A.
- `scripts/verify-int10f-graphrag.py`: verifier tích hợp fixture; các field response/citation/coverage được dùng trong audit. Không gọi verifier ở công đoạn này.

`ResponseService.from_settings()` hiện được dùng bởi verifier INT.10E live path; production `GraphRAGService` khởi tạo service bằng client đã inject. Không thấy logic response production nào chỉ có test caller hoặc không có caller.

## 3. Actual Query workflow

1. `GraphRAGService.run()` trong `modules/graphrag/service.py` resolve `TrustedContext`, kiểm tra Cloud Approval, secret/graph-ID guard và graph target trước Query Understanding.
2. Query tạo `QueryRequest`; `_run_query()` gọi `QueryUnderstandingService.understand()`.
3. Nếu request/context không khớp, Query không READY, hoặc Planner chặn, `_run_query()` trả `ReasoningResult` BLOCKED. Nếu READY, `RetrievalService.execute()` lập plan và thực thi một retrieval stage; stage giữ plan, execution, evidence, diagnostics, provenance và budget.
4. `_run_query()` tạo `ReasoningResult` với `catalog_version=""`, playbook/subject rỗng, hypotheses/assessments rỗng; mục đích gốc của wrapper là dùng response path chung và điền `GraphRAGResult.reasoning`.
5. `ResponseService.generate()` xử lý clarification/blocked trước khi xây context. Với usable retrieval, gọi `build_context()`, dựng local citations/objective results/HTTP list và fallback nếu không có match, context không vừa, câu hỏi bị giữ lại hoặc provider/validation lỗi. Trường hợp bình thường gọi LLM một lần, validate rồi trả `ResponseResult`.
6. `GraphRAGService.run()` xác minh lại mỗi returned citation trỏ vào đúng stage/evidence store. Sau đó tổng hợp trạng thái, diagnostics, token/latency/call counts. API `workspace_result()` chuyển thành Workspace v2; Frontend render answer, citations, coverage, assessment và HTTP rows.

Kết quả lịch sử REF.04B/05B ghi Query thường là 2 LLM calls tổng cộng (Query Understanding và Response), 1 RetrievalService, 2 Planner calls và 1 stage. Đây là counts đã được mock/spies kiểm tra trong các milestone trước, không đo lại ở audit này.

## 4. Actual Investigation workflow

1. `GraphRAGService.run()` resolve cùng trusted context, sau đó `InvestigationOrchestrator.run()` gọi Query Understanding. Recovery seed chỉ diễn ra trên Investigation.
2. Orchestrator kiểm tra plan ban đầu, chọn playbook/anchor và build objective survey. `_retrieve(1, ...)` gọi `RetrievalService` cho stage 1.
3. `HypothesisGenerationService.generate()` nhận stage-1 `ReasoningResult`, anchor Objective và subject. `hypothesis_prompts.build_request()` tạo `investigation_view(anchor)`, dùng `model_copy` cho projection ban đầu, rồi dùng chung `response_generation.context_builder.build_context()` làm projection/byte-budget callback. Provider hypotheses được kiểm tra và basis aliases resolve về StageEvidenceRef.
4. Nếu có hypotheses đủ điều kiện, `plan_supplementary()` và một retrieval stage thứ hai được tạo theo nhu cầu; follow-up incremental planning vẫn là logic Investigation/Graph Retrieval.
5. Evaluator tạo `Assessment` từ evidence và Fact catalog. `ReasoningResult` cuối có stage(s), hypotheses/assessments, diagnostics, call/attempt metrics và status.
6. `ResponseService.generate()` chiếu stage evidence cùng Assessment, gọi LLM một lần, validate answer/findings/citations rồi giữ Assessment chính thức ở `ResponseResult`. LLM chỉ diễn giải, không sửa verdict.

Luồng Investigation đầy đủ thông thường có 3 LLM calls tổng cộng (Query Understanding, Hypothesis Generation, Response). Survey-only/fallback có ít hơn. Lịch sử REF.05B ghi survey: 1 retrieval stage/6 Planner calls; follow-up: 2 stages/8 Planner calls; planning incremental không bị gộp. Không gọi thêm retrieval hoặc LLM trong REF.06A.

## 5. ReasoningResult field–consumer matrix

Model thực tế: `modules/investigation/models.py:ReasoningResult`. Dòng “Response” nghĩa là được đọc trực tiếp bởi ResponseService hoặc component nó gọi.

| Field | Producer và consumer hiện tại | Query | Investigation | Response/context | API/Workspace/metrics | Cần nằm trong response input? |
| --- | --- | --- | --- | --- | --- | --- |
| `contract_version` | Default model field; không có consumer nghiệp vụ response | Có ở wrapper | Có | Không | Không serialize trực tiếp vào Workspace | Không |
| `catalog_version` | Query đặt rỗng; Investigation lấy version catalog; không có response consumer | Rỗng | Có | Không | Không xuất trong Workspace v2 | Không |
| `query` | GraphRAG/Investigation producer; Response reads status/mode/question/request context/time/objectives | Thực tế | Thực tế | Cần | Workspace interpretation + mode/status | Có; reuse QueryResult |
| `playbook` | Investigation selector; Workspace xuất playbook tag | Không | Thực tế | Không | Có, Workspace | Không; cần ở orchestration/output |
| `subject` | Investigation anchor; HypothesisGeneration checks subject match | Không | Thực tế | Không | Không xuất trực tiếp | Không |
| `hypotheses` | HypothesisGeneration | Rỗng | Thực tế | Context statement/assessment join; format validates basis; ResponseResult returns | Response/Workspace and UI | Có cho Investigation; empty Query default |
| `assessments` | Evaluator | Rỗng | Thực tế | Context, limits, fallback findings; ResponseResult preserves | Response/Workspace; UI reads activation/status/conditions | Có for Investigation; empty Query default |
| `stages` | Graph Retrieval/Investigation | One stage | One or two | Context, local formatting and HTTP view | Workspace stages/evidence/graph | Có, or existing stage/results view |
| `status` | Retrieval/Investigation run | Actual | Actual | Gate, retrieval status, empty/partial rules | GraphRAG aggregate status | Có |
| `diagnostics` | GraphRAG/Investigation orchestration | Actual | Actual | Not consumed by ResponseService | GraphRAG aggregates into result diagnostics | No |
| `tool_calls` | Retrieval budget | Actual | Actual | Not consumed by ResponseService | `RunMetrics.retrieval_tool_calls` | No |
| `max_tool_calls` | Budget copy | Actual | Actual | Not consumed by ResponseService | No direct Workspace field | No |
| `additional_llm_calls` | Hypothesis generation | 0 | 0/1 | Not consumed by ResponseService | GraphRAG total call count | No |
| `hypothesis_attempt` | Hypothesis provider | None | Optional | Not consumed by ResponseService | GraphRAG token/latency calculation | No |
| `session_snapshot` | Constant `False`; no runtime consumer found | False | False | Not consumed | Not exposed | No; defer until snapshot behavior exists |

The narrow response dependency is `query`, `stages`, `status`, `hypotheses`, `assessments`. Query does not require `playbook`, `subject`, catalog, planner budget, diagnostics or hypothesis metrics to form an answer. This is the evidence for the coupling finding, not a claim that these fields are globally unused.

## 6. Evidence context payload structure

`context_builder.build_context()` validates retrieval target/environment/mode against `query.request.context`, rejects failed stages, duplicate stage/objective refs, unresolved evidence and aggregate count mismatches, and collects only objective-linked refs plus explicitly linked event/entity endpoints. It never serializes `InvestigationEvidenceSet` wholesale.

The provider payload top-level fields are:

| Field | Source and behavior |
| --- | --- |
| `mode`, `question` | QueryResult; question is withheld if secret/graph-ID filter matches |
| `context_truncated`, `limitations` | Backend-derived cloud-projection/incomplete/no-session flags plus trim/budget status |
| `objectives` | One row per coverage Objective: retrieved/cloud evidence counts, citation aliases; response mode adds output, complete, exact count, exists, uncovered seeds; applicable constraints and sanitized group rows may be included |
| `evidence` | Map of temporary `E<n>` aliases to a type and a safe, per-kind projection. Real `StageEvidenceRef` stays in backend `ResponseContext.citations`, not sent to provider |
| `scope` | Response-only coarse status (`selected`/`authorized`, scope-selected bool) and requested time window; actual scope/source identifiers are not sent |
| `hypotheses` | Investigation-only assessment ID/status/coverage/conditions/missing codes and support/refute citation aliases; safe hypothesis statements; unassessed generated hypothesis statements are included |

Field details and privacy:

- Events: source event type, allowlisted numeric class/activity/time/network/auth fields, allowlisted enum values; numeric `analytic_uid` is allowed. `finding_title` is sent only for two exact approved alert titles. URL, free-text, account/source/scope identity, graph ID, normalized payload and raw bytes are omitted.
- Entities: only entity type and a local anonymous `entity_ref`; not identity value. A verified observation may point to the same alias. DNS query names are converted to a local `dns_name_ref`, not sent literally.
- Relationships/observations: role, selected identity-status/record-type facts, plus event/entity aliases. Endpoint labels (`event`, `entity`) preserve direction for this relationship view. Actual entity IDs/values and field-path/observed-value details are omitted.
- Correlations: only recognized EC.01/EC.02/EC.03-O rule/outcome and a controlled basis label; `seed` and `match` aliases retain pair direction. No physical edge is asserted for an observational candidate.
- Aggregation: complete exact count only; mismatch with objective coverage is blocked. Group values are allowlisted and source IDs are replaced with stable local `SOURCE_nn` labels.
- Provenance: references are retained and integrity-checked locally, but not sent as source/raw IDs. This prevents source identities or raw references becoming provider evidence.
- Runtime diagnostics, retrieval plans, tool-call state, playbook internals, catalog version and full Assessment are not sent. The payload conveys limited coverage and Assessment facts, not the entire orchestration object.

The projection gives Gemini linked evidence aliases and the direction/role needed for approved correlation and event-entity relations, but not graph IDs or literal entity values. It carries timestamps where safe, aggregate count and evidence coverage. It does not provide all raw relationships/attributes. This is a deliberate Cloud boundary; if a response needs values omitted here, they must be served locally from verified result models, not by uploading raw logs or widening this allowlist silently.

### Verified impact: multi-objective identity is absent in provider payload

`payload()` emits each Objective in order but omits `objective_id` and `goal`; it sends `output`, completion/coverage and aliases. `ResponseContext.coverage` and `ResponseResult.objective_results` preserve IDs locally, but `GeneratedResponse.answer` is free prose and cannot cite a backend Objective ID. Thus backend structured rows retain per-objective results, while the LLM has no explicit stable label to distinguish two same-output Objectives. This is **INSUFFICIENT** context for reliably attributing a natural-language sentence to the requested Objective in a multi-objective query. REF.06B should decide a safe local label-to-objective binding and verify no raw/private Objective data is introduced.

## 7. Graph evidence relationships and correlations

Relationship evidence is passed only when referenced by a returned Objective. `_safe_row()` sends a safe role; the builder then joins referenced event/entity endpoint records to separate `E<n>` entries and adds `event`/`entity` alias links. It does not send physical IDs. Observation identity status is sent only for controlled values (`CONTEXT_ONLY`, `FALLBACK_ONLY`, `RESOLVED_OBSERVED_LABEL`). DNS record type is allowlisted. A DNS name can be used only by local alias.

Correlation evidence is allowlisted to EC.01/EC.02 with `IDENTIFIER_MATCH_MS`, or EC.03-O with `OBSERVATION_CANDIDATE`. It supplies `seed`/`match` aliases and a controlled basis when the row’s rule matches. The prompt explicitly distinguishes correlation from causation and tells the model not to infer identity from aliases. Evidence refs and every cited target are resolved in backend after generation. No evidence of correlation algorithm changes or added graph traversal was found in this module.

## 8. Hypothesis Generation context reuse

`investigation/hypothesis_prompts.py:build_request()` checks for one usable stage 1, matching anchor/output and a valid surveyed view. It uses `RetrievalStage.investigation_view(anchor)` to keep only the anchor and associated survey objective IDs/evidence; this is independent of response’s final multi-stage presentation. It builds a copied ReasoningResult with the anchor Objective and filtered stage, then passes it to the supplied `project` function.

The projection function is `response_generation.context_builder.build_context`, injected in `GraphRAGService.run()`. A non-`None` custom `measure_request` currently switches `for_response=False` inside `build_context`; the resulting projection includes stage and retrieval status and omits response-only scope/result fields. `build_request()` then wraps that projection into a separate hypothesis request with anchor criteria, subject type, evidence, coverage, filtered Semantic Catalog and Fact Catalog. It does **not** reuse ResponseContext as-is, does not expose raw/normalized payload or source labels, and preserves the byte limit.

This is genuine reuse of filtering, endpoint projection, citation aliases and byte enforcement. The mode switch based on whether a callback exists is implicit and couples the API of the shared projector to its two consumers. In REF.06B, keep one shared safe-evidence projection path and make the consumer-specific envelope explicit in the existing builder boundary; do not duplicate filtering or create a generic context framework. The filtered `ReasoningResult` remains Investigation-internal for hypothesis anchoring; REF.06B need not change the algorithm or fabricate response state to achieve safe projection reuse.

## 9. Prompt and provider schema audit

`prompts.system_prompt()` has one shared safety/grounding section and mode-specific instructions. Query directs answer, exact/group counts and true/false/unknown; no findings. Investigation directs an overall account and findings tied to supplied hypothesis IDs, supporting/refuting citations, unresolved conditions; it forbids selecting a winner, reassessing facts and inventing hypotheses. Both specify question language, safe use of supplied evidence, citation placement, no causal inference, no omitted-data reconstruction and Markdown as useful.

`output_schema()` requires only `answer` for Query. Investigation requires `answer` and `findings`; each finding requires text, citation array and hypothesis ID. Dynamic hypothesis IDs are constrained to assessed IDs when present. `GeneratedResponse` permits an optional findings tuple in its Python model; the validator separately enforces required/forbidden findings by mode. The response schema does not ask Gemini to set assessment values, Backend status, retrieval coverage, source identity or raw provenance.

No obsolete `next_steps`, old `REQUESTED` activation semantics, or explicit winner selection remains in the inspected prompt. Assessment is supplied as constrained results and the prompt prevents LLM re-evaluation. The provider schema does not encode all Pydantic character bounds, so the server can reject a response for limits even when provider schema generation accepted it; the hard output/input and field limits are still enforced locally. No evidence in this audit justifies relaxing those limits.

The prompt mentions a distinction between `retrieved_evidence` / `cloud_evidence` rows and total matches and distinguishes incomplete retrieval from context trimming. This is useful because exact counts are separate verified fields and context limits can exclude individual evidence rows.

## 10. Response validation and status behavior

| Check | Actual protection | Audit classification |
| --- | --- | --- |
| UTF-8 output byte limit before parse | Bounds untrusted provider output | NECESSARY |
| Strict JSON duplicate-key/non-finite policy and parse error diagnostics | Prevents ambiguous/malformed structure | NECESSARY; it is followed by Pydantic JSON parsing too, which is a second parse pass. Do not remove the strict policy; any single-parse cleanup needs regression evidence |
| Pydantic strict schema, forbidden extra fields, lengths/item counts | Enforces output contract | NECESSARY |
| Mode-specific presence of findings | Prevents output contract drift | NECESSARY (manual fields-set check supplements shared model) |
| Allowed citation aliases, inline citation consistency, answer citation maximum and minimum when evidence exists | Prevents unsupported/dangling references and requires grounding | NECESSARY |
| Findings hypothesis must be among assessed IDs; inline H IDs must resolve | Prevents fabricated/unknown hypothesis reference | NECESSARY |
| Empty text, graph ID and secret-pattern scan | Prevents unusable or sensitive output leakage | NECESSARY; no measured false-positive case in this audit, so no relaxation proposed |
| GraphRAG post-check that every returned citation resolves in the exact stage/evidence store | Final provenance integrity boundary | NECESSARY |
| Context target/environment/mode checks, duplicate IDs, unresolved refs and aggregate match | Blocks mixing data from another target or mismatched aggregate | NECESSARY |

The strict JSON parse and subsequent `GeneratedResponse.model_validate_json()` parse equivalent text twice. The first pass provides duplicate-key/nonfinite enforcement that the second Pydantic parse does not express using the same hook. This is small bounded work (output ≤ 24 KB by default); classify as **REDUNDANT work around a NECESSARY policy**, not as removable security. Keep unless a focused change can preserve exact behavior and tuple parsing semantics.

State paths are distinct: clarification returns no LLM call and preserves clarification; FAILED/BLOCKED upstream returns a blocked response with no evidence; complete zero/no match can use local fallback with no provider; provider error or invalid output retains validated Backend coverage/objective/assessment data and local citations; partial retrieval carries `RETRIEVAL_INCOMPLETE`; over-budget context does not call provider and keeps local results. The Workspace guard suppresses findings/citations/hypotheses/assessments/coverage/objective presentations/HTTP activity and evidence/graph for failed/blocked status; clarification text is preserved. These guards are necessary.

## 11. Backend formatting and fallback

`result_formatter.format_results()` converts each stage/objective into an `ObjectivePresentation` by expected output type. Counts are surfaced only when complete; EXISTS only publishes cited event evidence if TRUE; partial rows retain partial evidence and citations. It verifies every hypothesis basis reference against the stage evidence set. Per Objective, up to 20 display citation codes are emitted, with `retrieved_count` preserving the full count.

`http_activity()` separately builds a bounded local HTTP view: only completed/partial EVENT objectives, HTTP request rows with raw references, safe method/status/time and sanitized local path; max 20 display rows with total `observed_events`. Request path is intentionally not in cloud `_safe_row`, but the frontend can render it from this verified Backend view. Consequently a generated prose answer may not list URL/path details, while the structured “Hoạt động HTTP đã xác minh” panel can. This boundary is safe; ensure users asking for a listing are shown the structured rows, rather than broadening Cloud context with raw URLs.

Fallback is Backend-generated from coverage and objective presentations. It distinguishes exact count, known existence/non-existence, unknown, retrieved evidence and zero evidence; partial adds incomplete status. Investigation adds a short status/unresolved-condition summary and separately cited supporting/contradicting evidence. It does not generate new hypotheses or alter Assessment. Full `hypotheses` and `assessments` remain on ResponseResult for Workspace display. No repeated full table is created in the answer; detailed objective results and HTTP activities are structured output.

`ResponseResult.citations` is a registry of used aliases to `StageEvidenceRef`, not a count of Events. HTTP `observed_events` is the number of distinct verified HTTP Event keys; rendered rows are a capped subset. This distinction is represented in the model and UI.

## 12. API and Workspace v2 compatibility

`GraphRAGResult` currently retains a `ReasoningResult` plus `ResponseResult`. `api/graphrag.py:workspace_result()` manually serializes `soc.graphrag.workspace.v2`: status/context/response/diagnostics/metrics, interpretation, playbook, stages, evidence and a derived events/entities/relationships graph. It masks evidence for failed/blocked runs and checks citation references against retained evidence. This manual serializer, not direct JSON serialization of `ReasoningResult`, is the public boundary.

Frontend `graphragTypes.ts` and `ResponsePanel.tsx` consume answer/Markdown citations, hypotheses, findings, assessments, `activation_reason`, objective results, coverage/groups, limitations, HTTP activity rows, generation status and diagnostics. `HypothesisAssessment.tsx` displays `Assessment.activation_reason=OBSERVED`; it still has a real UI consumer and must stay in Workspace v2. The UI does not use `catalog_version`, `ReasoningResult.contract_version`, or the Investigation-only `subject` field. `RunMetrics` receives the hypothesis attempt and total call/token/latency values from GraphRAG orchestration.

Do not remove public fields or change Workspace v2 in REF.06B. Internal response input cleanup can be separated from API compatibility. If Query no longer produces a `ReasoningResult`, `workspace_result()` and CLI/verifier consumers must be migrated to a common retrieval outcome; that migration must preserve exact v2 JSON keys and status semantics.

## 13. Context size measurements

Measurements used the existing synthetic fixtures in `scripts/verify-int10e-response-generation.py` and the fixture in `backend/tests/test_int10d_hypothesis_generation.py`, via the existing `backend/.venv` Python 3.12.16. A small local script called `build_context()` and measured UTF-8 payload bytes, `json.dumps(schema)` bytes and `request_bytes()` (system prompt + serialized payload + serialized schema). No provider call occurred. These are **bytes, not token estimates** and exclude SDK/HTTP framing, headers and provider-side tokenization.

| Case | Fixture status | Evidence items | Objectives | Context payload bytes | Schema bytes | System prompt bytes | Total measured request bytes | Truncated |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Query event lookup | `UC.02` evidence shape with mode/context switched to QUERY; synthetic | 1 | 1 | 484 | 119 | 1,499 | 2,102 | No |
| Query aggregation | existing `count`; synthetic | 1 | 1 | 488 | 119 | 1,499 | 2,106 | No |
| Query correlation | existing `correlation`; synthetic | 3 | 1 | 706 | 119 | 1,499 | 2,324 | No |
| Investigation survey-only | existing `UC.02`; one stage and no assessment | 1 | 1 | 508 | 441 | 1,838 | 2,787 | No |
| Investigation follow-up | **NOT_AVAILABLE** as a real two-stage follow-up fixture in response verifier | — | — | — | — | — | — | — |
| Investigation two-stage reference fixture | existing INT.10D test fixture duplicates stage 1 as stage 2 to test stage-scoped refs; not a true follow-up | 6 | 4 | 1,338 | 441 | 1,838 | 3,617 | No |
| Partial evidence | `UC.02` model-copy with partial execution/objective status; synthetic derived fixture | 1 | 1 | 532 | 441 | 1,838 | 2,811 | No |
| Empty evidence | `UC.02` model-copy with empty evidence set and no objective refs; synthetic derived fixture | 0 | 1 | 411 | 441 | 1,838 | 2,690 | No |

The exact response payload top-level fields are 7 for Query (`mode`, `question`, `context_truncated`, `limitations`, `objectives`, `evidence`, `scope`) and 8 for Investigation (plus `hypotheses`). Detail varies by output/coverage. The measured synthetic fixtures are all below the default 24,000-byte cap and therefore not truncated. Existing test `test_context_limits_enforced_in_encoded_bytes` derives a cutoff and verifies the builder keeps measured request within it; `max_input_bytes=1` exercises local fallback without a provider call. No real Development Dataset payload measurement is claimed.

Hypothesis Generation uses a separate schema and prompt around the shared projection. Existing INT.10D test fixture measurement: 2 initial evidence aliases, context payload 2,440 bytes, provider schema 674 bytes, hypothesis system prompt 1,375 bytes, total request 4,489 bytes. This matches the REF.05C report’s post-cleanup measurements. The two stages in that fixture are duplicate-stage test data; the builder filters to stage 1. It does not establish live follow-up context size.

## 14. Logic overlap, dead code and classifications

| Finding | Classification | Evidence and impact | REF.06 action |
| --- | --- | --- | --- |
| Query creates Investigation `ReasoningResult` with empty investigation fields | OVER_RESTRICTIVE internal coupling | `GraphRAGService._run_query()` exists mainly to feed the same ResponseService/GraphRAGResult path; no Query response code needs playbook, subject, catalog or Hypothesis state | Change Response boundary; decide separately how common GraphRAG result carries Query stages without changing Workspace v2 |
| Provider Objective rows omit objective ID and goal | INSUFFICIENT | Context keeps local IDs but model only receives ordered rows/output/coverage/criteria; same-type objectives cannot be explicitly bound in generated prose | Add safe stable objective label/binding in the response projection, keep actual IDs local and validate label mapping |
| Cloud allowlist omits identity values, paths, arbitrary free-text titles, raw/normalized data | NECESSARY privacy boundary; functional limitation | `context_builder._safe_row` and no-literal entity refs; Gemini cannot enumerate those omitted literals from context | Preserve. Use local verified views such as HTTPActivity for answer details. Only add field if Cloud policy explicitly approves |
| Finding title allowlist includes only two exact alert strings | NECESSARY policy with limited coverage | An arbitrary `analytic_uid` is not enough to infer a human title; prompt says not to infer | Preserve no-inference rule; separately approve/version a larger safe catalog if business evaluation demonstrates need |
| `measure_request is None` selects different projection shape | REDUNDANT implicit control coupling (shared projection itself is useful) | `build_context()` switches `for_response`; Hypothesis Generation callback drives a different payload contract by callback presence | Make consumer envelope/measurement mode explicit in existing API; retain shared filtering/alias logic; no new context framework |
| Response validator imports `_strict_object`/`_invalid_constant` private Query Understanding helpers | PREMATURE dependency-direction issue | `response_generation/validator.py` imports private cross-module names; same pattern also exists in HypothesisGeneration | Keep policy; REF.06B decide a minimal stable shared import location or isolated local parser; no architecture-wide validator framework |
| Response code uses `ReasoningResult` only to read a subset of fields | OVER-RESTRICTIVE boundary coupling | Direct field matrix above; investigation-specific model import reaches models, builder, formatter and HTTP formatter | Remove the mandatory ReasoningResult input after selecting A/B; keep all provenance checks |
| Two JSON passes | REDUNDANT work surrounding NECESSARY strict JSON policy | Strict `json.loads` then strict Pydantic JSON parse | Defer optimization until behavior equivalence is tested; not a reason to loosen policy |
| No obviously uncalled Response module file | No change | Every file is reached by ResponseService, Hypothesis projection or public result/UI path | Do not merge/remove files for LOC target |

No measured test demonstrates an over-restrictive `_SECRET`/`_GRAPH_ID` rejection; no regex relaxation is recommended. Context bound and citation validation are correctness/security controls, not general over-validation.

## 15. Response input contract options

| Option | Shape | Benefits | Costs / risks | Assessment |
| --- | --- | --- | --- | --- |
| **A. Direct existing models** | `generate(query: QueryResult, stages: tuple[RetrievalStage, ...], retrieval_status, *, hypotheses=(), assessments=())` using current typed models | No new model/file, no Investigation aggregate required by Query, explicit dependencies and Backend data | Signature has several arguments; callers must pass consistent mode/stages/status; direct `Hypothesis`/`Assessment` and `RetrievalStage` types remain dependencies | **Recommended for REF.06B**: smallest contract that meets current use; validate consistency once at service boundary |
| B. Small shared input contract | One `ResponseInput` in existing `response_generation/models.py` wrapping the fields above | Cohesive argument, invariant checks can be centralized, scales if more actual response inputs are identified | Duplicates a subset of `ReasoningResult`, adds one model and an assembly step; no current need for a new module | Keep as fallback only if A’s call sites prove awkward or inconsistent; not required by current evidence |
| C. Retain `ReasoningResult` | Keep current API and trim/ignore fields | Lowest code churn, preserves current callers | Query wrapper remains coupled to Investigation; 5 fields carry 10 fields Response does not need, and falsely represents catalog/playbook state | Not recommended as target; acceptable short transition only |

The recommendation is A, keyword-only for optional Investigation values. It reuses existing validated models rather than adding a parallel aggregate. It does not change GraphRAG execution, hypothesis planning, Evaluation or API response schema.

## 16. Proposed target architecture

Keep the current module boundary and focused files. Do not merge components merely to hit an LOC target.

```text
response_generation/
├── __init__.py
├── models.py             # existing public result/context + response contracts
├── service.py            # shared response orchestration; takes selected input contract
├── context_builder.py    # one safe evidence projection and byte-budget enforcement
├── prompts.py            # per-mode provider schema and instructions
├── validator.py          # strict schema, citation and safe-output checks
├── result_formatter.py   # backend-verified objective/citation display data
└── http_activity.py      # bounded local HTTP detail view
```

Target dependency direction:

```text
GraphRAG orchestration ──> QueryResult + retrieval stage(s) ──┐
Investigation orchestration ──> QueryResult + stage(s) +      ├─> ResponseService
                                  hypotheses/assessments ─────┘
ResponseService ──> shared safe projection / local formatter / provider / validator
ResponseResult ──> GraphRAGResult + unchanged Workspace v2 + Frontend
```

The Query route passes no investigation state; Investigation passes the verified Hypotheses and Assessments. Preserve one Context Builder, citation aliases, stage-aware local references, Cloud approval, byte limits and final citation resolution. Keep `ResponseResult` and Workspace v2 fields unchanged. Decide in implementation whether `GraphRAGResult.reasoning` is retained temporarily for internal/CLI consumers or replaced by common run output; if changed, migrate all internal consumers while proving exact Workspace v2 serialization. Do not silently put Query fields into the Investigation model to avoid that migration.

**Change classification:** KEEP all eight files; SIMPLIFY response input and projection-mode explicitness; MERGE none; REMOVE none based on current call graph; DEFER public `activation_reason`, Workspace version changes, wider Cloud data access, query/result model migration until compatibility decision. No LOC target should override evidence/citation/security correctness.

## 17. Proposed REF.06B and REF.06C scope

### REF.06B — contract and projection cleanup (after approval)

- Change ResponseService/context formatter entry points from `ReasoningResult` to option A typed inputs; preserve Query/Investigation output and statuses.
- Make response vs hypothesis projection use explicit while retaining the same allowlist/filtering/citation logic and byte accounting.
- Include a safe Objective label/binding in provider context to prevent same-type objective ambiguity; resolve aliases only to Backend-held Objective IDs.
- Keep `Assessment.activation_reason=OBSERVED` and all Workspace v2 JSON unchanged.
- Add focused tests for query direct input, multi-objective binding, projection parity, stage-aware citation, partial/empty/failure, privacy, and response fallback. No live call required.

### REF.06C — integration/acceptance (only if separately authorized)

- Migrate GraphRAG/API/CLI/verifier internal consumers only as needed to remove Query’s fake Investigation wrapper; preserve Workspace v2 response/status/stage/evidence JSON byte/semantic contract.
- Re-run focused INT.10E/F, INT.11G, mock call-count tests, offline verifier and full regression comparison against the recorded REF.05C baseline; preserve the fact that baseline full suite was BLOCKED.
- If full acceptance cannot complete due the known Windows process failure, report BLOCKED with node/status evidence rather than claiming no regressions.
- No Gemini live, Knowledge Graph, retrieval algorithm, data pipeline, Objective Builder or Evaluator changes in this scope.

## 18. Decisions requested before implementation

1. Approve option A (direct existing models) for the ResponseService boundary, or choose B/C.
2. Approve migrating `GraphRAGResult`/CLI internal Query consumption to common run output so Query no longer instantiates `ReasoningResult` at all; Workspace v2 remains fixed. If not, permit only the ResponseService dependency cleanup and document the wrapper as transitional.
3. Approve adding an opaque per-objective alias to provider projection for multi-objective answers, with alias→Objective ID mapping kept Backend-only.
4. Confirm Cloud policy remains unchanged: no raw logs, actual entity identifiers, source/scope identifiers, arbitrary request paths or non-allowlisted finding titles go to Gemini. HTTP path details continue through local verified `http_activities`.
5. Keep `Assessment.activation_reason=OBSERVED` in Workspace v2; remove only in a separately versioned public-contract migration if desired.

## 19. Verification status

- Source/contract audit: complete, on current working tree.
- Context byte measurement: complete for existing/derived offline synthetic fixtures listed above; Python 3.12.16; no provider use.
- Gemini live / runtime graph / full backend regression / test suite: **NOT RUN** in REF.06A.
- Changes made: **only** `docs/ref06a_response_generation_audit.md`.
- No commit, staging, push, database access or data changes.
