# REF.03A – Graph Retrieval Module Consolidation

## Baseline và phạm vi

- HEAD trước migration: `690dc8f`. Working tree và index ban đầu sạch.
- Kiểm kê 13 file Python và các điểm gọi trong backend, test, script và tài liệu. Planner dùng Objective, TrustedContext và validator hiện tại. Executor dùng Planner, request, bundle validator và assembler. Inspector kế thừa lớp truy xuất bằng chứng. Graph và storage sử dụng các lớp truy cập Knowledge Graph và SQLite hiện có.
- Python từ `backend/.venv`. Baseline tập trung INT.09, INT.10 và INT.11G: 670 PASS. Toàn backend: 2.280 PASS, 62 FAIL, 61 ERROR, 19 SKIP và 803 subtest PASS.

## Ma trận di chuyển

Mọi đường dẫn trong bảng tương đối với `backend/src/soc_graphrag/modules`.

| Trước | Sau |
| --- | --- |
| `retrieval_planning/__init__.py`, `retrieval_execution/__init__.py`, `evidence_access/__init__.py` | `graph_retrieval/__init__.py` |
| `retrieval_planning/models.py`, `retrieval_execution/models.py` | `graph_retrieval/models.py` |
| `retrieval_planning/planner.py` | `graph_retrieval/planner.py` |
| `retrieval_execution/executor.py` | `graph_retrieval/executor.py` |
| `retrieval_execution/assembler.py` | `graph_retrieval/assembler.py` |
| `retrieval_execution/bundle_validation.py` | `graph_retrieval/validator.py` |
| `evidence_access/retrieval.py` | `graph_retrieval/retrieval.py` |
| `evidence_access/graph.py` | `graph_retrieval/graph.py` |
| `evidence_access/storage.py` | `graph_retrieval/storage.py` |
| `evidence_access/inspector.py` | `graph_retrieval/inspector.py` |

Hai nhóm model gộp được vì không có tên định nghĩa trùng. Executor import Planner và model trực tiếp để tránh phụ thuộc vào `__init__.py` khi package đang khởi tạo. Các kiểu request, graph filter và storage vẫn nằm cạnh lớp xử lý hiện có. Giao diện service dùng chung thuộc REF.03B.

## Import và tương thích

- 14 file production cập nhật import trong API Graph Explorer, Evidence Reasoning, GraphRAG runtime và Response Generation.
- 16 file test INT.09, INT.10 và INT.11G cập nhật import. 10 script thực thi và verifier của Graph Explorer, GraphRAG, INT.09 và INT.10 cập nhật import.
- Không còn đường dẫn import Python cũ trong kết quả tìm kiếm. Báo cáo lịch sử Markdown/JSON giữ nguyên tham chiếu tại thời điểm lập báo cáo.
- Không có compatibility shim. Đường dẫn Python cũ được thay thế trong các điểm gọi của repository. API và workspace contract giữ nguyên.

## Thống kê và kiểm tra tĩnh

| Chỉ số | Trước | Sau |
| --- | ---: | ---: |
| Package trong phạm vi | 3 | 1 |
| File Python, gồm `__init__.py` | 13 | 10 |
| Dòng vật lý, gồm dòng trống và chú thích | 3.179 | 3.163 |

So sánh AST sau khi loại import và docstring cấp module cho thấy 9 file triển khai đích tương đương với mã cũ và 40 điểm gọi giữ nguyên phần ngoài import. Import từ tiến trình Python mới thành công cho package, chín submodule, API và runtime. Registry vẫn có FindEvents, FindEntities, GetEvent, ExpandEntity, CorrelateEvent, AggregateEvents và InspectEvidence. Ruff trên các file thay đổi và `git diff --check` đạt.

### File cập nhật import

- `backend/src/soc_graphrag/api/graph_explorer.py`
- `backend/src/soc_graphrag/modules/evidence_reasoning/evaluator.py`
- `backend/src/soc_graphrag/modules/evidence_reasoning/hypothesis_prompts.py`
- `backend/src/soc_graphrag/modules/evidence_reasoning/models.py`
- `backend/src/soc_graphrag/modules/evidence_reasoning/objective_builder.py`
- `backend/src/soc_graphrag/modules/evidence_reasoning/orchestrator.py`
- `backend/src/soc_graphrag/modules/graphrag/models.py`
- `backend/src/soc_graphrag/modules/graphrag/runtime.py`
- `backend/src/soc_graphrag/modules/graphrag/service.py`
- `backend/src/soc_graphrag/modules/response_generation/context_builder.py`
- `backend/src/soc_graphrag/modules/response_generation/http_activity.py`
- `backend/src/soc_graphrag/modules/response_generation/models.py`
- `backend/src/soc_graphrag/modules/response_generation/result_formatter.py`
- `backend/src/soc_graphrag/modules/response_generation/service.py`
- `backend/tests/test_int09a_data_access.py`
- `backend/tests/test_int09b_graph_query.py`
- `backend/tests/test_int09c_evidence_retrieval.py`
- `backend/tests/test_int09d_evidence_inspector.py`
- `backend/tests/test_int09e_graph_explorer.py`
- `backend/tests/test_int10a_fix02.py`
- `backend/tests/test_int10a_investigation_clarification.py`
- `backend/tests/test_int10b_retrieval_planning.py`
- `backend/tests/test_int10c_retrieval_execution.py`
- `backend/tests/test_int10d_evidence_planning.py`
- `backend/tests/test_int10d_evidence_reasoning.py`
- `backend/tests/test_int10d_hypothesis_generation.py`
- `backend/tests/test_int10e_response_generation.py`
- `backend/tests/test_int10f_fix01.py`
- `backend/tests/test_int10f_graphrag_integration.py`
- `backend/tests/test_int11g_graphrag_workspace.py`
- `scripts/run-graph-explorer.py`
- `scripts/run-graphrag.py`
- `scripts/verify-int09a-data-access.py`
- `scripts/verify-int09b-graph-query.py`
- `scripts/verify-int09c-evidence-retrieval.py`
- `scripts/verify-int09d-evidence-inspector.py`
- `scripts/verify-int10b-retrieval-planning.py`
- `scripts/verify-int10c-retrieval-execution.py`
- `scripts/verify-int10d-evidence-reasoning.py`
- `scripts/verify-int10e-response-generation.py`

## Kết quả kiểm thử

| Kiểm thử | Baseline | Sau migration |
| --- | --- | --- |
| INT.09, INT.10 và INT.11G | 670 PASS (206,22 s) | 670 PASS (227,20 s) |
| Toàn backend | 2.280 PASS, 62 FAIL, 61 ERROR, 19 SKIP, 803 subtest PASS | 2.280 PASS, 62 FAIL, 61 ERROR, 19 SKIP, 803 subtest PASS (377,92 s) |

- Cả 123 node ID lỗi sau migration đều có trong cache lỗi trước migration. Cache cũ còn một mục Source Provisioning theo đường dẫn `tests/...` từ lượt chạy khác. Hai summary pytest có cùng số FAIL và ERROR. Đối chiếu node ID dựa trên cache lỗi, vốn không lưu phân loại FAIL/ERROR theo từng node.
- Các suite tập trung kiểm tra bảy thao tác, Query, Investigation hai giai đoạn, dependency, scope/source, thời gian, pagination, budget, correlation và tính toàn vẹn bằng chứng. Lượt này dùng test harness hiện có với fixture và mock LLM. Không chạy verifier riêng trên Neo4j hoặc Gemini thật.
- Các lỗi baseline toàn backend vẫn còn. Giao diện retrieval chung và việc giảm lập kế hoạch lặp lại thuộc REF.03B và REF.03C.

**Verdict: PASS cho REF.03A.** Không phát hiện hồi quy mới. Index Git vẫn trống.
