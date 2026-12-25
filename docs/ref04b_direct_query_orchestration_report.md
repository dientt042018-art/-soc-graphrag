# REF.04B – Direct Query Orchestration

## Baseline và phạm vi

Working tree giữ các thay đổi REF.03A–C và REF.04A chưa stage. Các điểm gọi, model và serialization được kiểm tra trước khi sửa. Baseline REF.04A có 679 test tập trung PASS. Lượt trước chỉnh sửa mới đạt 679 PASS trong 104,21 giây. Full baseline REF.04A có 2.289 PASS, 62 FAIL, 61 ERROR, 19 SKIP và 803 subtest PASS.

## Call graph

| Mode | Trước | Sau |
| --- | --- | --- |
| Query | GraphRAGService → InvestigationOrchestrator → Query Understanding → RetrievalService → Response Generation | GraphRAGService → Query Understanding → RetrievalService → Response Generation |
| Investigation | GraphRAGService → InvestigationOrchestrator → Query Understanding → survey → hypotheses → follow-up nếu cần → đánh giá → Response Generation | Luồng tương đương. Lớp Hypothesis Generation được khởi tạo trong nhánh Investigation. |

Ứng dụng cung cấp Mode trong trusted context. GraphRAGService giữ context resolution, cloud approval, secret guard và kiểm tra graph target ở trước cả hai nhánh. Query chạy Query Understanding rồi đối chiếu request và mode. Một Query hợp lệ gọi RetrievalService với đúng evidence provider và budget của lượt hiện tại. Planner hoặc Validator từ chối sẽ dừng truy xuất với diagnostics tương ứng. Execution đã chạy được giữ nguyên plan, trạng thái, stage, evidence và tool calls.

Investigation Orchestrator chỉ phục vụ Investigation. Nhánh Query cũ bị bỏ. Nhánh Investigation không chọn được Playbook vẫn hỗ trợ truy xuất và giữ diagnostics. Direct caller trong verifier dùng Investigation; phần Query của test gọi trực tiếp cũ được chuyển sang GraphRAGService với assertion về evidence và context giữ nguyên.

## Compatibility và giới hạn

- `ReasoningResult` vẫn là đầu vào của ResponseService và đầu ra trung gian mà GraphRAGResult và Workspace sử dụng. Query tạo model này tại biên từ QueryResult và stage truy xuất thực tế. Playbook và subject để trống, hypotheses và assessments là tuple rỗng.
- `catalog_version` vẫn có kiểu string. Với Query, giá trị giờ là chuỗi rỗng vì lượt chạy không tải catalog. Workspace v2 không xuất trường này. Investigation vẫn báo version thật. REF.06 có thể thay phần kết nối tương thích này khi sửa đầu vào Response Generation.
- Query dùng chung formatter, citation guards, token aggregation, latency và diagnostics hiện có. Early termination, empty evidence, fallback và các trạng thái partial hoặc blocked được xử lý ở các biên cũ.
- Query Understanding chỉ gọi seed recovery trong Investigation. Query không khởi tạo HypothesisGenerationService hoặc InvestigationOrchestrator, không tải catalog và không chọn hoặc đánh giá Playbook. Các dependency kiểu dữ liệu Evidence Reasoning vẫn tồn tại, và đây là độc lập về luồng chạy.
- Fresh process import GraphRAG service, runtime, Graph Retrieval, Evidence Reasoning và Response Generation đạt. So sánh sáu JSON Schema, provider schema, system prompt và danh sách route với snapshot REF.04A trùng khớp. Test workspace dùng serialization hiện hành.

## File thay đổi và LOC

| File production | Trước | Sau |
| --- | ---: | ---: |
| `graphrag/service.py` | 168 | 214 |
| `graphrag/query_understanding.py` | 151 | 152 |
| `evidence_reasoning/orchestrator.py` | 270 | 265 |
| Tổng ba file | 589 | 631 |

Đếm dòng vật lý. Tăng 42 dòng cho direct Query, chuyển đổi kết quả và chuyển khởi tạo hypothesis vào nhánh Investigation. Thay đổi test ở `test_int10f_graphrag_integration.py` và `test_int10d_evidence_reasoning.py`. Có thêm báo cáo này, không thêm file production.

## Số lần gọi và kiểm chứng

- Query thường: spy xác nhận 1 RetrievalService, 2 Planner và 2 LLM mock. Spy chặn Orchestrator, Hypothesis Generation, catalog, Playbook selection/build, đánh giá, follow-up và seed nếu Query gọi nhầm.
- Investigation survey: 1 stage, 6 lần Planner và 3 LLM mock. Investigation có follow-up: 2 stage, 8 lần Planner với budget đo được 100 rồi 99, và 3 LLM mock.
- Bộ 104 ca liên quan đạt. Bao gồm trường hợp Query bị Validator hoặc Planner từ chối, cần clarification, có dependency, evidence rỗng hay partial, lỗi retrieval/response, quyền truy xuất theo scope/source/time và cloud gate. Coverage Investigation và Workspace dùng test hiện có. Không chạy Gemini hoặc Neo4j live riêng.
- Ruff, import smoke và `git diff --check` đạt.

## Hồi quy cuối và verdict

| Bộ kiểm thử | REF.04A | REF.04B |
| --- | --- | --- |
| INT.09, INT.10, INT.11G | 679 PASS | 681 PASS |
| Toàn backend | 2.289 PASS, 62 FAIL, 61 ERROR, 19 SKIP, 803 subtest PASS | 2.291 PASS, 62 FAIL, 61 ERROR, 19 SKIP, 803 subtest PASS |

Lượt full mất 211,36 giây. Nhóm INT.09, INT.10 và INT.11G được thống kê từ lượt full. Đối chiếu XML xác nhận tên và trạng thái của từng ca FAIL, ERROR và SKIP trùng REF.04A. Hai ca mới đạt, một ca kiểm tra Validator từ chối và một ca kiểm tra bảo toàn lỗi retrieval.

**Verdict: PASS cho REF.04B.** Không phát hiện hồi quy mới. Index Git vẫn trống.
