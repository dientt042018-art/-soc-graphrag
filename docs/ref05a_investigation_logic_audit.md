# REF.05A – Investigation Logic Audit

## Phạm vi và cách xác minh

Đã đọc toàn bộ Python production hiện có trong `modules/evidence_reasoning/`, các điểm tích hợp GraphRAG, Query Understanding, Graph Retrieval, Response Generation, workspace/API, tài liệu Playbook, cùng test và verifier INT.10D/10E/10F/11G có liên quan. Đây là audit tĩnh trên working tree hiện tại. Không chạy test, Gemini, Neo4j hoặc verifier trong công đoạn này.

Working tree đã có nhiều thay đổi chưa commit thuộc REF.03A–C và REF.04A–B cùng các test, API, script và báo cáo liên quan. Trạng thái đó được giữ nguyên. REF.05A chỉ thêm báo cáo này; không sửa production code.

Các dòng LOC dưới đây là số dòng vật lý của mười file Python hiện có trong `evidence_reasoning/`, bao gồm `__init__.py`, theo working tree tại thời điểm audit. Tổng: **1.982 LOC**.

## 1. Verified current workflow

### Investigation có Playbook, survey và follow-up

```text
GraphRAGService.run
  → resolve TrustedContext, cloud approval, target check
  → QueryUnderstandingService.understand (LLM call 1)
  → InvestigationOrchestrator.run
      → preflight RetrievalPlanner.plan(query)
      → select_playbook(catalog, query)
      → objective_builder.build(survey + query objectives)
      → RetrievalService.execute (Planner + Executor, survey stage 1)
      → HypothesisGenerationService.generate (LLM call 2)
      → plan_supplementary (validate existing coverage / build missing objectives)
      → RetrievalService.execute nếu còn việc (follow-up stage 2)
      → Inventory + evaluator.evaluate
  → ResponseService.generate (LLM call 3 khi cần Gemini)
  → GraphRAGResult / workspace_result
```

`GraphRAGService.run` tại `backend/src/soc_graphrag/modules/graphrag/service.py:94-149` giữ kiểm soát context, cloud approval, target và sau đó chọn nhánh theo Mode. Query không gọi Investigation Orchestrator. Investigation khởi tạo Hypothesis Generation bên trong nhánh của nó. `InvestigationOrchestrator.run` tại `evidence_reasoning/orchestrator.py:86-260` nhận QueryResult đã được hiểu, kiểm tra mode/request/status, thực hiện preflight, chọn Playbook và chạy tối đa hai stage.

Survey ghép Objective ban đầu với Playbook survey tasks (`objective_builder.py:53-155`); `_retrieve` chuyển kết quả qua RetrievalService (`orchestrator.py:71-84`). Nếu survey execution FAILED/BLOCKED hoặc context/target đổi, dừng trước Hypothesis Generation. Partial survey vẫn có thể đi tiếp nhưng kết quả cuối phải PARTIAL. Hypothesis Generation chỉ được gọi một lần và chỉ sau stage 1 usable.

Follow-up chỉ được dựng cho fact predicates do Hypothesis Generation trả về. `plan_supplementary` xác minh hypothesis anchor, fact/subject applicability, evidence alias và đã truy xuất coverage (`objective_builder.py:282-442`). Nếu có tác vụ còn thiếu thì chạy stage 2; nếu không, assessment dựa trên survey. `_conflict` chặn khi cùng key evidence có props khác giữa hai lượt; `_wrong_target` và context pin bảo đảm cả hai lượt cùng target/authority (`orchestrator.py:24-50, 132-141, 207-244`).

### Investigation không chọn được Playbook

Sau khi query hợp lệ và preflight thành công, `select_playbook` có thể trả `None` nếu không có literal subject tương thích hoặc ứng viên không đơn nghĩa. Orchestrator vẫn chạy QueryResult qua một RetrievalService stage, rồi trả kết quả retrieval cùng diagnostic `NO_UNAMBIGUOUS_PLAYBOOK_SUBJECT` (`orchestrator.py:113-129`). Không gọi Hypothesis Generation, không tạo assessment và không chạy stage hai. Vì vậy đây là “Investigation mode nhưng chỉ truy xuất”, không phải Playbook investigation bị giả lập thành thành công.

Điểm cần lưu ý: `InvestigationOrchestrator.__init__` nạp catalog trước khi biết có Playbook phù hợp hay không (`orchestrator.py:52-68`). Do đó nhánh no-Playbook không độc lập với file catalog: catalog thiếu, sai schema hoặc document rỗng sẽ làm khởi tạo orchestrator thất bại thay vì chạy no-Playbook path. “Playbook optional” đúng ở lựa chọn runtime, nhưng chưa đúng ở dependency khởi tạo.

### Survey-only, rejected và thiếu bằng chứng

- **Survey-only:** Hypothesis Generation trả `GENERATED` với danh sách rỗng. Orchestrator giữ nguyên stage 1 và không chạy evaluator. Trạng thái theo `initial_status`; không có hypothesis/assessment giả (`orchestrator.py:166-200`).
- **Query không sẵn sàng hoặc plan ban đầu bị từ chối:** trả BLOCKED trước retrieval (`orchestrator.py:92-111`).
- **Survey không usable:** FAILED/BLOCKED dừng trước generation (`orchestrator.py:132-160`).
- **Hypothesis generation unavailable/provider error/invalid output:** giữ survey, trả PARTIAL với diagnostic, không chạy follow-up (`orchestrator.py:172-197`).
- **Follow-up thiếu budget hoặc không thể lập plan:** giữ diagnostics, đánh giá từ inventory usable nếu có; kết quả PARTIAL. Follow-up FAILED hoặc sai target/evidence conflict trả FAILED (`orchestrator.py:207-260`).
- **Evidence không có nhưng coverage hoàn chỉnh:** evaluator ghi predicate `observed=False`; fact kỳ vọng true có thể bị CONTRADICTED. **Coverage không đủ:** `observed=None`, predicate được ghi vào `missing_evidence`; kết quả có thể INSUFFICIENT_EVIDENCE hoặc PARTIALLY_SUPPORTED. Đây là phân biệt nghiệp vụ có giá trị, không nên gộp thành “không có giả thuyết” hay “không có bằng chứng”.

### Số lần gọi

`docs/ref04b_direct_query_orchestration_report.md` ghi spy baseline: Query thông thường 1 RetrievalService, 2 Planner, 2 LLM; Investigation survey 1 stage, 6 Planner, 3 LLM; Investigation có follow-up 2 stage, 8 Planner, 3 LLM. Đây là số đo baseline REF.04B, không được chạy lại ở REF.05A.

Investigation thành công thông thường gồm Query Understanding, Hypothesis Generation và Response Generation. Nếu no-Playbook, generation bị chặn/lỗi, hypothesis rỗng, response fallback sớm hoặc clarification, số call thực tế thấp hơn. Metrics tổng hợp trong `GraphRAGService.run` cộng query attempts, `additional_llm_calls` và Response Generation; token/latency được đưa vào `RunMetrics` (`graphrag/service.py:157-212`).

Planner nhiều hơn số stage vì Builder dùng Planner để chấp nhận từng candidate task trước khi RetrievalService lập plan để thực thi. Executor còn gọi `verify_plan` độc lập trước khi chạy operation (`graph_retrieval/executor.py:475`); kiểm tra đó không nên bị loại bỏ cùng với planning lặp.

## 2. File inventory và responsibility matrix

| File | LOC | Trách nhiệm, methods chính | Caller / consumer và dependency | Đánh giá |
| --- | ---: | --- | --- | --- |
| `evidence_reasoning/__init__.py` | 9 | Export `AssessmentStatus`, `ReasoningResult`, `InvestigationOrchestrator` | `graphrag/service.py`; public Python imports/tests | **KEEP** ở REF.05; điểm import ổn định, không có logic dư. |
| `orchestrator.py` | 251 | Mode/request/status gate, catalog/select, survey/follow-up stages, budget, target/conflict, assessment; `_retrieve`, `run` | `GraphRAGService`; phụ thuộc Query Understanding, Graph Retrieval, Builder, Hypothesis Generation, evaluator | **SIMPLIFY**. Điều phối thật và checks an toàn cần giữ; lớp hiện vừa điều phối vừa ghi nhiều nhánh tạo `ReasoningResult`. |
| `objective_builder.py` | 442 | Sinh survey/supplementary Objective, kiểm tra candidate coverage/anchor/binding, truy lại plan để xác thực bằng chứng | Orchestrator; phụ thuộc validator và Planner, `Inventory`, Plan/Execution models | **SIMPLIFY** ưu tiên cao. Đây là file lớn nhất và nơi tập trung rõ nhất của planning lặp. Không loại bỏ authority/plan proof. |
| `playbooks.py` | 157 | Fact meanings/tasks, claim-to-fact catalog, typed Playbook/HypothesisTemplate/Catalog, strict loader | Selector, Builder, evaluator, hypothesis prompt; resources `hypotheses.json` và 2 tài liệu md | **KEEP**, có thể **MERGE** selector an toàn sau kiểm tra test/import. Policy và fact meaning là kiến thức điều tra, không phải Retrieval. |
| `selector.py` | 87 | `select_playbook`; `requested`; `observed` | `select_playbook` được Orchestrator gọi. `requested` và `observed` chỉ được test gọi, không có production caller theo `rg` toàn `backend/src`, `backend/tests`, `scripts` | **MERGE/REMOVE có điều kiện**. Gộp selector thực dùng vào `playbooks.py`; xóa hai helper không dùng runtime sau khi chốt semantics và cập nhật test. |
| `hypothesis_generation.py` | 170 | `HypothesisGenerationResult`; chặn input, build context, một structured LLM call, parse/schema/domain validation, alias→evidence refs | GraphRAGService tạo service; Orchestrator gọi `generate`; phụ thuộc LLM, context projector, models/prompts | **KEEP**, giảm nhánh lặp/giữ status mapping rõ. Lớp này bảo vệ boundary model/provider và không trùng Response Generation. |
| `hypothesis_prompts.py` | 202 | Prompt/schema, semantic catalog cache, byte measurement, projected hypothesis request | HypothesisGenerationService; gọi `response_generation.context_builder.build_context` | **KEEP/SIMPLIFY**. Prompt và payload có vai trò riêng; dependency tới projector tái sử dụng allowlist/citation bảo vệ. Tránh tách payload builder thành framework mới. |
| `evaluator.py` | 427 | `Inventory`, authority/coverage reconstruction, independent window grouping, alert/HTTP/auth predicates, status/evidence output | Orchestrator; tests D; ResponseService/API consume Assessment | **KEEP**. LOC phản ánh các chính sách evidence khác nhau; không nên rút gọn bằng cách bỏ scope, provenance, independence hoặc incomplete coverage. |
| `models.py` | 149 | Draft/verified Hypothesis, Fact/Condition/Assessment, stage reference/view, `ReasoningResult` | Hypothesis service, Builder, evaluator, GraphRAG, Response, API/tests | **KEEP** ở REF.05. Một số model là boundary có mục đích; `ReasoningResult` còn là compatibility carrier ngoài Investigation. |
| `investigation_seed.py` | 88 | Full-match recovery cho một số clarification INVESTIGATION IP, dựa keyword từ Playbook; kiểm tra IP/scope token | QueryUnderstandingService dynamic import; còn dùng test/verify | **SIMPLIFY/RELOCATE**. Logic mode-specific nhưng hiện Query Understanding import ngược vào Investigation; giữ behavior, đổi owner ở bước refactor. Không mở rộng regex trong REF.05. |

### Public/internal surface và serialization

`ReasoningResult` gồm QueryResult, catalog/playbook/subject, hypotheses, assessments, stages, status/diagnostics/tool calls và hypothesis-call metadata (`models.py:161-180`). `GraphRAGResult.reasoning` dùng trực tiếp model này (`graphrag/models.py:58`); `ResponseService.generate` nhận nó (`response_generation/service.py:60`); context builder, formatter và HTTP formatter đọc stages/hypotheses/assessments. `api/graphrag.py:214-355` dựng Workspace v2 từ reasoning/response, còn frontend đọc hypotheses, assessments, stages và citation types.

Các model này vì vậy không chỉ nội bộ evaluator. Không xóa `ReasoningResult`, stages hoặc evidence refs trong REF.05 nếu không đồng thời đổi boundary Response/API. Prompt output draft (`HypothesisDraftOutput`) được chuyển thành model có anchor ID và StageEvidenceRef; Assessment là kết quả đã kiểm định, không phải output của LLM.

## 3. Playbook audit

`resources/investigation_playbooks/hypotheses.json` có hai Playbook PB.01/PB.02 và bốn H01–H04. Resource chứa document ID, subject type, survey task, keywords, requirements, signatures, thresholds/windows và limitations. `network_web.md`/`account_authentication.md` mô tả cách điều tra và giới hạn kết luận; loader hiện chỉ xác nhận document tồn tại và có tối thiểu một byte, không đưa nội dung Markdown vào LLM prompt hoặc thực thi nó.

Một phần policy không nằm trong resource: `FACT_CATALOG`, `FACT_TASKS`, `_CLAIMS` và `Catalog.check_catalog` ở `playbooks.py:14-156` hard-code meanings, task mapping và cấu hình đúng hai playbook/bốn hypothesis. Validator của catalog từ chối danh mục thiếu/thừa/không khớp định nghĩa. Đây là policy chặt, không phải catalog extension tự do. Nó giúp evaluator và planner dùng cùng policy nhưng khiến thêm Playbook/Hypothesis đòi sửa code.

`select_playbook` (`selector.py:15-39`) lựa theo literal subject type và một authority envelope gồm playbook ID, literal, source, scope, start/end. Nó không dùng keyword hay mục tiêu câu hỏi để chọn; kết quả cần đúng một tuple khóa. Khi nhiều candidate có cùng khóa, trả `candidates[0]`, tức anchor là objective đầu tiên theo thứ tự QueryResult. Cần test rõ trường hợp nhiều Objective cùng literal/envelope nhưng ý nghĩa khác nhau; uniqueness hiện chỉ xét envelope, không xét goal/event type/output.

`requested()` keyword regex và `observed()` heuristic (`selector.py:42-87`) không được gọi production. Runtime chỉ gọi `select_playbook`. Hơn nữa `HypothesisGenerationService.generate` có `explicitly_requested=False` mặc định; Orchestrator gọi ba positional args và không truyền cờ (`orchestrator.py:180`), nên production path hiện không đánh dấu REQUESTED từ các keyword. Đây là contract mismatch thật giữa helper/prompt/model và runtime, không phải lý do để tự động chuyển mọi hypothesis thành REQUESTED.

**Giá trị thực sự của Playbook:** định nghĩa task khảo sát, tập fact có thể kiểm định, ngưỡng/window/identity rules, evidence limitations và mapping fact→retrieval tasks. **Không thuộc Playbook:** operation selection, capability permission, execution order hoặc authority enforcement; các trách nhiệm này thuộc Graph Retrieval.

## 4. Objective Builder và planning lặp

`build()` là wrapper trả `QueryResult` và diagnostics; `_build()` (`objective_builder.py:38-155`) dựng objective lần lượt theo task, dedupe, cấp ID, gọi production validator rồi `planner.plan()` sau từng candidate. Mỗi plan tích lũy candidate đã chấp nhận. `_build()` trả `accepted_plan`, nhưng wrapper `build()` bỏ nó; Orchestrator sau đó gọi `RetrievalService.execute`, nơi plan thực tế lại được lập. Pre-plan ở Orchestrator còn lập `planner.plan(query)` trước Playbook selection.

Supplementary path có thêm các lần kiểm tra có tác dụng riêng:

| Điểm | Điều kiện được bảo vệ / kết quả sử dụng | Nhận định |
| --- | --- | --- |
| `_trusted_stages` | Chỉ nhận stage đúng Query context, status COMPLETE/PARTIAL, environment/target/mode | Cần giữ. |
| `_anchor_basis` | Tái lập stage 1 plan từ QueryResult để chứng minh anchor step cùng objective ID khớp plan trước khi tin hypothesis basis refs | Bảo vệ identity trong hai plan có ID cục bộ; không xóa nếu chưa thay bằng chứng tương đương. |
| `_reads` | Ghép result step với planned step, objective và operation | Cần giữ để prior coverage không bị gán nhầm. |
| `_build(... include_base=False)` cho từng task | Sinh candidate, validate authority/time, lập candidate plan; candidate plan parameters dùng để đối chiếu previous step result và quyết định task đã covered hay cần retrieval | Có giá trị coverage. Tuy vậy đang dùng Planner để lấy cấu trúc operation/parameters có thể dựng từ candidate constraints hoặc một plan batch có chứng minh tương đương. |
| `build()` cuối | Dựng lại các task còn thiếu, planning incremental lần nữa; returned plan bị wrapper bỏ | Đây là planning lặp rõ nhất, nhưng plan cuối vẫn phải được kiểm tra/thi hành qua RetrievalService và verify_plan. |
| `_ec01_coverage` | Chỉ coi correlation complete nếu EC.01 plan binding trỏ đúng FindEvents seed, filters/authority khớp và result/correlation witnesses đúng | Cần giữ nguyên, không được “batch optimize” bỏ binding proof. |

**Đề xuất batch:** REF.05B nên tách candidate construction/cheap structural validation khỏi planner feasibility. Tập task unique được tạo một lần theo thứ tự ổn định; objective dependency (alert→EC.01) được resolve trước; coverage được so bằng operation parameters đã xác định từ objective. Planner lập một batch plan cho các ứng viên cần chạy. Nếu một candidate làm hỏng batch, chỉ loại candidate cụ thể bằng logic chẩn đoán deterministic, không bỏ các objective hợp lệ còn lại. Giữ `verify_plan` của Executor, budget/source/scope/time/capability checks và exact EC.01 binding. Trước khi chốt, phải chứng minh partial work, invalid task, duplicate task, dependency order, remaining budget và diagnostics tương đương bằng test hiện hữu. Không nên simply “bỏ từng `planner.plan`” hoặc chấp nhận mọi candidate.

## 5. Hypothesis Generation audit

### Prompt, schema và input thực tế

`SYSTEM_PROMPT` (`hypothesis_prompts.py:16-29`) yêu cầu sinh hypothesis có thể kiểm chứng, grounded vào objective/evidence/catalog, chỉ dùng Fact predicates được cung cấp, không bịa subject/event/fact, không sinh operation/assessment/verdict, dùng alias initial evidence và trả list rỗng khi không có hypothesis thích hợp. Nó yêu cầu ngôn ngữ câu hỏi.

Provider schema do `output_schema()` dựng có root `hypotheses`; mỗi item gồm `statement`, `activation_reason` (OBSERVED/REQUESTED), `basis_evidence` alias strings và `facts` gồm `predicate` + boolean `expected`; object cấm additional properties. Predicate enum bị giới hạn theo `FactCatalog` cho loại subject. Pydantic strict model ở `models.py:76-84` xác thực lại output.

`build_request()` (`hypothesis_prompts.py:82-202`) chỉ lấy đúng một stage 1, đúng objective anchor và objective status usable, rồi gọi `RetrievalStage.investigation_view()` để lọc evidence view về anchor/survey tasks liên quan. Dữ liệu JSON thực gửi gồm:

- `objective_context`: câu hỏi gốc, expected output, criteria lấy từ objective, subject **type**, và `explicitly_requested` (runtime hiện false).
- `initial_evidence`: bản projection allowlist của evidence stage 1, dùng alias E-n; alias được ánh xạ nội bộ về StageEvidenceRef sau khi nhận.
- `coverage`: objective/retrieval status, số evidence theo kind, evidence có trong payload Cloud, truncation và limitations.
- `semantic_catalog`: event/entity/relationship/correlation/status meanings được lọc theo subject/criteria/evidence.
- `fact_catalog`: fact meanings, subject applicability và limitations thuộc subject.

Literal subject không được đặt riêng trong `objective_context`; câu hỏi gốc vẫn có thể chứa giá trị. Raw log, normalized payload, private graph IDs và free text tùy ý không được đưa trực tiếp qua projection. Alert title chỉ được phép khi thuộc allowlist trong `response_generation/context_builder.py:174-180`. `build_context` cũng kiểm soát trusted mode, private values, citation aliases, evidence cap và giới hạn bytes. Đây là reuse có giá trị bảo vệ, dù tạo coupling Hypothesis Generation→Response Generation.

Playbook Markdown, hypothesis title, keyword, threshold/window và toàn bộ catalog raw JSON không được gửi trực tiếp. Fact meanings được gửi từ hard-coded FACT_CATALOG; semantic descriptions được đọc từ `kg_semantic_catalog.json`. LLM chọn predicate/fact, còn threshold/window và evaluation logic vẫn do backend/catalog quyết định.

### Token, validation, lỗi và fallback

`HypothesisGenerationService.generate` (`hypothesis_generation.py:67-184`) đo input bằng SYSTEM_PROMPT + encoded projected payload + schema, giới hạn mặc định 24.000 bytes. Output có giới hạn 24.000 bytes. Một provider call tối đa; không có repair/retry. `Attempt` ghi latency và token usage. LLM error được phân loại PROVIDER_ERROR, riêng output limit INVALID_OUTPUT; NOT_CONFIGURED/INPUT_LIMIT không được tính là provider call. Output qua duplicate-key/nonfinite strict JSON, strict Pydantic validation, basis alias check, OBSERVED basis, REQUESTED authorization, subject predicate applicability và contradiction check.

Fallback không sinh hypothesis thay Gemini: Orchestrator giữ survey và trả PARTIAL với diagnostic nếu generation unavailable/error/invalid; output rỗng là survey-only. ResponseService sau đó có thể trình bày fallback từ Backend evidence/Assessment. Đây là hành vi fail-closed có ý nghĩa và phải bảo toàn.

### Cơ hội giản lược

- `hypothesis_prompts.py` gọi projector bằng `ReasoningResult` trung gian chỉ để có payload, citation map và coverage; có thể thu hẹp dữ liệu tạo intermediate ở REF.05C nhưng phải reuse cùng allowlist, measurement callback và citation contract.
- `ReasoningResult.model_copy` tạo bản copy đã lọc objective/stage trước khi project; cách này vừa lọc anchor vừa tách model khỏi mutation và cần giữ tính cô lập. Chưa có căn cứ để bỏ.
- Prompt schema thủ công trùng một phần với Pydantic model nhưng schema phải giới hạn provider subset/predicate enum; bỏ schema thủ công có thể mở rộng output, nên hiện KEEP.

## 6. Evidence Assessment audit

`Inventory` (`evaluator.py:49-165`) nhận stage + subject + anchor. Event chỉ đi vào inventory nếu execution/plan usable, provenance có raw reference, subject khớp, source/scope khớp anchor và thời gian được báo cáo thỏa anchor window. Correlation rows được giữ khi matched event/provenance tồn tại. Coverage `complete` chỉ công nhận FindEvents hoàn tất có source/scope set đúng authority, time bounds đúng, filter observed subject đúng, không có class/status filter ngoài dự kiến và evidence refs còn trong inventory.

`_window` (`evaluator.py:173-193`) yêu cầu mốc event time hợp lệ, giới hạn cửa sổ; không đếm trùng raw reference hoặc identity/path. `_alerts` yêu cầu signature ID được duyệt và đối chiếu EC.01 `IDENTIFIER_MATCH_MS`, không phải physical edge. `_http` kiểm tra HTTP 404, client IP, distinct paths, environment/source/host scope đã xác minh và thời gian. `_authentication`/`_auth_facts` phân nhóm theo environment/account observation scope/host/source/service, kiểm tra independent raw events, failure window và later success cùng key trong cửa sổ quy định.

`evaluate()` (`evaluator.py:374-449`) tính mỗi FactCode một lần, sau đó so `observed` với `expected`. `met=True` evidence refs thành support, `met=False` thành contradict, `met=None` thành missing. Khi coverage đầy đủ nhưng witness không có, predicate là false; khi coverage chưa đủ, predicate là unknown. Status ưu tiên CONTRADICTED nếu có điều kiện sai; tất cả true là SUPPORTED; true+unknown là PARTIALLY_SUPPORTED; toàn unknown là INSUFFICIENT_EVIDENCE. Retrieval coverage độc lập ghi COMPLETE_FOR_REQUIREMENTS hay LIMITED. Limitations được lấy từ Fact catalog.

Conflict giữa hai lượt không nằm trong evaluator; Orchestrator `_conflict` dừng trước đánh giá nếu cùng evidence key nhưng props khác. Provenance/citation refs mang stage ID; Response formatter kiểm tra refs tồn tại trong evidence set trước khi xuất. Các bước này không trùng nhau hoàn toàn: evaluator xác định coverage/meaning, orchestrator kiểm tra cross-stage consistency, formatter/API kiểm tra xuất citation.

Một phần lặp policy đáng xem xét: `INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW` và `H03_FAILURE_CHAIN` hiện cùng được `_auth_facts` gán **cùng một Check** từ đúng cùng `_authentication()` result (evaluator.py:322-371). Chúng có hai tên nghĩa khác nhau trong catalog/H04, nhưng hiện không có phép kiểm tra phân biệt “failure count” và “chain”. Không gộp predicate trong REF.05A; REF.05B/C cần quyết định liệu hai nghĩa có thực sự đồng nhất trong policy hay evaluator thiếu distinction.

## 7. Models and dependency audit

| Model | Producer | Consumer / role | Serialization/publicity |
| --- | --- | --- | --- |
| `Condition` | `evaluate()` | `Assessment`, Response/API | Backend-derived observed/met integrity. |
| `Fact` | Provider draft hoặc Playbook claim | Hypothesis/evaluator | Input hypothesis predicates; boolean expectation. |
| `HypothesisDraft`, `HypothesisDraftOutput` | Gemini JSON validation | HypothesisGenerationService | Provider boundary only; aliases remain strings. |
| `Hypothesis` | HypothesisGenerationService | Builder, evaluator, Response, API/frontend | Verified normalized references, anchor ID, statement, facts. |
| `StageEvidenceRef` | Service/evaluator/adaptation | Hypothesis, Assessment, Response citation | Adds stage identity to generic evidence ref. |
| `Assessment` | evaluator | Response, API/frontend | Official backend assessment; not LLM-authored. |
| `RetrievalStage` | Graph Retrieval/orchestrator | Builder, Response, API | Stage number plus actual plan/execution/diagnostics; filtered view is helper. |
| `ReasoningResult` | Orchestrator and Query branch in GraphRAGService | ResponseService, GraphRAGResult, verifier/API | Compatibility carrier; current GraphRAGResult includes it, Workspace projects fields from it. |
| `HypothesisGenerationResult` | HypothesisGenerationService | Orchestrator | Internal dataclass, not public contract. |
| `Inventory.Event`/`Inventory` | evaluator | Fact check helpers | Internal extracted verified rows, no serialization. |

`Fact` versus `Condition` is intentional: a hypothesis states expected fact values, an assessment adds observed/met. Draft versus verified `Hypothesis` is also intentional: provider aliases become scoped stage references and attach an anchor. `ReasoningResult.tool_calls`, `additional_llm_calls`, and `hypothesis_attempt` are summary/metrics alongside stage executions and attempt; they duplicate derivable values, but GraphRAG metrics and API use the summary. They are not safe to remove without changing consumer and aggregation behavior.

The strongest architectural coupling is `graphrag/models.py → evidence_reasoning.models.ReasoningResult`, and Response Generation importing that same model. REF.06 is the right place to decide the response input contract; do not break it while consolidating Investigation. The query branch currently constructs a ReasoningResult with empty `catalog_version`, no hypothesis/assessment and one RetrievalStage to reuse ResponseService. This is explicit compatibility, not an Investigation requirement.

## 8. Findings: complexity and correctness impact

| Component | Issue and code evidence | Business impact | Disposition |
| --- | --- | --- | --- |
| Objective Builder / orchestration | Per-task planning in `_build`, supplementary candidate planning, `_anchor_basis` reconstruction, preflight and final RetrievalService planning (`objective_builder.py:53-155, 251-442`; `orchestrator.py:105-110, 135-141`; RetrievalService `service.py:10-22`) | Baseline 6/8 Planner calls per survey/follow-up despite one/two retrieval stages; harder to reason about accepted plan versus executed plan | **SIMPLIFY, P1** in REF.05B; batch candidate planning with preservation proof. |
| Playbook load | Catalog eagerly loaded in Orchestrator constructor (`orchestrator.py:52-68`) before optional selection | Missing/malformed Playbook resource blocks even the supported no-Playbook retrieval branch | **SIMPLIFY, P1**; make optionality explicit while keeping malformed-config diagnostics distinguishable. |
| Selector dead paths | Production caller search finds only `select_playbook`; `requested` and `observed` have tests but no production caller. Generation always receives default `explicitly_requested=False` (`orchestrator.py:180`) | REQUESTED activation behavior is documented/modelled but unreachable in current app flow; unused heuristics add maintenance surface | **REMOVE or wire semantics only by approval, P1**; do not delete requested behavior silently. |
| Duplicate auth fact | H03 failure and H03 chain map to same check (`evaluator.py:322-371`) | H04 can list two conditions with equivalent observations; may suggest two independent checks where only one exists | **SIMPLIFY, P2** only after product/policy decision and fixture parity. |
| Query→Investigation seed dependency | QueryUnderstanding dynamic-imports a regex/playbook helper (`graphrag/query_understanding.py:115-137`; `evidence_reasoning/investigation_seed.py:41-88`) | Mode-specific recovery is hidden in query parsing; coupling and test ownership unclear | **RELOCATE/SIMPLIFY, P2** in Investigation boundary, preserve full-match, selected-scope and no-extra-time behavior. |
| ReasoningResult public/response coupling | GraphRAGResult and ResponseService depend on it (`graphrag/models.py:58`, `response_generation/service.py:60`, API workspace) | Blocks deleting/merging investigation-only fields in REF.05 | **DEFER to REF.06**. |
| Inventory and evidence checks | Builder and evaluator both inspect stage plans/results but for distinct questions: task coverage versus predicate truth; stage/citation checks elsewhere | Some traversal repeats; removing it may create false completeness or untraceable claims | **KEEP core checks**, consider sharing a small local verified view only if it reduces repeated traversal without adding an abstraction layer. |

## 9. Target architecture proposal

Suggested working target (not a requirement to hit eight files):

```text
evidence_reasoning/
  __init__.py
  models.py
  orchestrator.py       # Investigation service boundary and state flow
  playbooks.py          # Catalog, policy, active selector
  objective_builder.py  # Survey + supplementary task construction/coverage
  hypothesis_generation.py
  hypothesis_prompts.py
  evaluator.py
  investigation_seed.py # Or relocated to investigation entry boundary
```

| Decision | Proposed action | Reason / guard |
| --- | --- | --- |
| Keep | `models.py`, `evaluator.py`, Hypothesis Generation boundary, `playbooks.py` | Distinct trust/policy responsibilities; not mere file-count overhead. |
| Merge | `selector.select_playbook` into `playbooks.py` | Catalog selection is a small policy operation over Catalog; only production caller is Orchestrator. Keep ambiguity tests. |
| Remove | `selector.requested` and `selector.observed` only after resolving REQUESTED semantics | No production callers. Keep or connect explicit-requested derivation intentionally; no implicit activation. |
| Simplify | `objective_builder.build/_build/plan_supplementary` | Separate candidate/coverage analysis from final batch planning; retain validator, plan-integrity and EC.01 proof. |
| Simplify | Orchestrator repeated Result construction and eager catalog load | Centralize state exits only if diagnostics, partial stages and counters remain identical; defer catalog policy result to selected path. |
| Relocate | Investigation seed recovery to the Investigation-owned entry path | Break Query Understanding’s runtime import into Evidence Reasoning without removing recovery. |
| Defer | `ReasoningResult` contract migration / Response input redesign | REF.06 owns it; preserve API/workspace contract meanwhile. |

No justified exact LOC target can be calculated without implementing and measuring. Plausible savings come from eliminating per-candidate Plan objects and plan reconstruction, and removing genuinely unused selector helpers. The 1,982 LOC count is inventory, not a target. Do not merge evaluator or Playbook policy merely to hit a LOC budget.

## 10. REF.05B and REF.05C proposal

### REF.05B – Investigation orchestration and task planning

1. First resolve catalog optionality and unambiguous anchor selection. Preserve no-Playbook retrieval, and distinguish resource/configuration failure from no matching Playbook.
2. Build survey/supplementary candidate Objectives as deterministic data before planning. Maintain deduplication, task order, anchor authority/time/source/scope, objective budget, typed dependency and diagnostics.
3. Compare previously retrieved coverage against the candidate operation definition without invoking a complete Planner per task. Batch-plan the tasks that genuinely need retrieval; retain a deterministic path for dropping an invalid task while keeping independent valid tasks.
4. Preserve two stages maximum, remaining tool/seed budget, EC.01 alert→correlation binding, trusted stage/context checks, `verify_plan`, conflict detection and PARTIAL/BLOCKED/FAILED distinctions.
5. Move seed recovery to the Investigation-owned boundary while preserving its strict matching and scope validation.

Regression focus: survey no-playbook, ambiguity, query/plan rejection, per-task invalid/partial acceptance, duplicate tasks, dependency ordering, prior COMPLETE/PARTIAL coverage, anchor basis mismatch, time/source/scope, EC.01 seed binding, exhausted budgets, changed target/context, evidence conflict, no hypotheses, provider/invalid output and stage-two partial/failure.

### REF.05C – Hypothesis and evidence contract cleanup

1. Decide whether activation reason `REQUESTED` is a supported product behavior. If yes, define and pass an application-owned basis through Orchestrator; if not, remove the unused helper and contract branch only with API/test approval. Do not let LLM infer “requested” by itself.
2. Decide whether `INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW` and `H03_FAILURE_CHAIN` are one fact or two distinct checks; align catalog, supplementary task requirements and evaluator, retaining current rules until approved.
3. Keep provider draft schema separate from verified hypothesis refs, keep Assessment backend-owned, and preserve per-stage citations/provenance. Review whether generation needs the full context-builder intermediary or only its safe projected payload, without duplicating allowlist, byte budget or citation verification.
4. Keep `ReasoningResult` compatibility until REF.06 supplies an approved Response contract. Do not change Workspace v2 or Frontend in REF.05.

Regression focus: strict provider schema, aliases/stage mapping, UNKNOWN/foreign alias, REQUESTED vs OBSERVED, fact applicability/contradictions, empty output, context byte limit/redaction, single-call/token metrics, assessment support/refute/missing and citations surviving API/workspace.

## 11. Decisions for approval

1. Should no-Playbook investigations work when the Playbook catalog is unavailable, or is catalog health a mandatory runtime prerequisite?
2. Should `REQUESTED` remain a first-class activation type, and if so, what trusted input derives it? Current production flow never sets it.
3. Are H03 independent-failure and H03 chain two policy predicates or one? Current evaluator uses the same calculation for both.
4. Should multiple Objectives with the same subject and authority choose the first as anchor, or should selection require a more explicit unique anchor/return ambiguity?
5. May REF.05B replace candidate-by-candidate Planner calls with batch planning, provided invalid-task diagnostics and valid independent task retention remain equivalent?
6. Should `ReasoningResult` stay a GraphRAG/Response compatibility contract through REF.05, with migration deferred to REF.06?

## 12. Test baseline and verdict

No tests were executed for REF.05A by instruction. Baseline values below are copied from the accepted REF.04B report and were not recomputed here:

- Focused INT.09/10/11G: 681 PASS.
- Full backend: 2,291 PASS, 62 FAIL, 61 ERROR, 19 SKIP, 803 subtest PASS.
- REF.04B report states full baseline failures/errors/skips matched REF.04A; no regression introduced in REF.04B.
- REF.04B spy counts: Query 1 RetrievalService / 2 Planner / 2 LLM; Investigation survey 1 stage / 6 Planner / 3 LLM; follow-up 2 stages / 8 Planner / 3 LLM.

**Verdict: COMPLETE for REF.05A audit deliverable.** This is not a production-code acceptance or test verdict. Main decisions for the next implementation steps are listed above.
