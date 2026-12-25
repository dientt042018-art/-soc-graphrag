# REF.04A – Query Understanding Module Consolidation

## Baseline

Working tree đã có thay đổi chưa stage của REF.03A–C. Migration bảo toàn các thay đổi đó. REF.03C có 679 test tập trung PASS, 2.289 PASS, 62 FAIL, 61 ERROR, 19 SKIP và 803 subtest PASS trong full suite. Chạy mới toàn bộ INT.09, INT.10 và INT.11G trước migration đạt 679 PASS trong 109,94 giây.

## Cấu trúc và ma trận file

Các đường dẫn tương đối với `backend/src/soc_graphrag/modules`.

| Trước | Sau | Trách nhiệm |
| --- | --- | --- |
| `graphrag/__init__.py` | Cùng đường dẫn, nạp export khi được yêu cầu | Giữ bốn export Python cũ, dùng cho caller tương thích. |
| `graphrag/models.py` | Cùng đường dẫn | GraphRAGRequest, GraphRAGResult và metrics cấp điều phối. |
| `graphrag/context.py` | Cùng đường dẫn | Context đáng tin cậy và phân giải quyền. |
| `graphrag/runtime.py` | Cùng đường dẫn | Kết nối hạ tầng và tạo service. |
| `graphrag/service.py` | Cùng đường dẫn | Điều phối GraphRAG. |
| `query_understanding/__init__.py` | Bỏ | Package cũ không còn là điểm import Python. |
| `query_understanding/models.py` | `graphrag/query_models.py` | Model dùng chung gồm Objective, QueryRequest, QueryResult, TrustedContext và Mode. |
| `query_understanding/service.py` | `graphrag/query_understanding.py` | Query Understanding, JSON parsing, provider diagnostics và token usage. |
| `query_understanding/prompts.py` | `graphrag/prompts.py` | System prompt, provider schema và semantic catalog. |
| `query_understanding/validator.py` | `graphrag/validator.py` | Kiểm tra Objective, thời gian, dependency, source và scope. |
| `query_understanding/investigation_seed.py` | `evidence_reasoning/investigation_seed.py` | Khôi phục seed trong Investigation. |
| `query_understanding/business_evaluation.py` | `graphrag/business_evaluation.py` | Tooling test và verifier nghiệp vụ. |
| `query_understanding/output_diagnostics.py` | `graphrag/output_diagnostics.py` | Tooling chẩn đoán đánh giá. |

Hai file tooling chỉ được test và verifier gọi. Chúng đặt cạnh contract mà chúng đánh giá, ngoài đường nạp runtime. Verifier và tài nguyên semantic catalog tiếp tục dùng các đường dẫn file dữ liệu hiện tại trong `resources/query_understanding`. Tham chiếu trong báo cáo lịch sử được giữ.

## Dependency và circular import

| Trước | Sau |
| --- | --- |
| GraphRAG service → package Query Understanding → model, prompt, validator, seed. | GraphRAG service → các submodule tương ứng trong GraphRAG. Seed được import tại điểm sử dụng từ Evidence Reasoning. |
| Graph Retrieval, Evidence Reasoning và Response Generation → shared model trong package Query Understanding. | Các caller → `graphrag.query_models` độc lập. Planner và Executor import cùng lớp QueryResult. |
| API và CLI có thể nạp GraphRAG qua các export package. | Các điểm gọi trong repository import trực tiếp từ `models`, `service` hoặc `runtime`. Bốn export package hiện có được nạp theo yêu cầu để giữ tương thích. |

`graphrag/models.py` phụ thuộc RetrievalBudget và ReasoningResult. `graphrag/query_models.py` giữ riêng model đầu vào truy xuất để Graph Retrieval không phải nạp model điều phối của GraphRAG. Không có định nghĩa model trùng. Import seed tại thời điểm sử dụng tránh vòng Query Understanding → Evidence Reasoning → Objective Builder → Query Understanding khi nạp module. Luồng Query và Investigation vẫn qua Orchestrator như trước.

Đã cập nhật import cho API, runtime, các module nghiệp vụ, test, CLI và verifier. Không có shim cho package `soc_graphrag.modules.query_understanding`. Các export của package `graphrag` cũ vẫn hoạt động.

## Thống kê

| Phạm vi | Trước | Sau |
| --- | ---: | ---: |
| Module nghiệp vụ | 11 | 10 |
| File Python trong toàn bộ phạm vi di chuyển, gồm tooling và seed | 13 | 12 |
| Dòng vật lý trong phạm vi trên | 2.444 | 2.460 |
| Dòng vật lý nếu loại hai file tooling | 1.545 | 1.561 |

Phần tăng 16 dòng dành cho nạp export GraphRAG theo yêu cầu và import seed tại điểm sử dụng, sau khi bỏ init cũ.

## Xác minh tĩnh và contract

- So sánh AST với snapshot ngay trước migration cho 54 file, loại import khỏi phép so sánh. Phần còn lại khớp. Hai init được xử lý riêng theo thay đổi nạp package.
- So sánh đúng nội dung sáu JSON Schema, provider schema, system prompt và route path/method với snapshot baseline. Xác nhận Objective, QueryRequest, QueryResult và TrustedContext là cùng một định nghĩa lớp giữa các consumer.
- Fresh process cho Graphrag, Graph Retrieval, Evidence Reasoning và Response Generation; import API, Query Understanding service và các export runtime. Root import không tự nạp runtime.
- Ruff và `git diff --check` đạt.

## Kết quả kiểm thử và giới hạn

| Bộ kiểm thử | Trước | Sau |
| --- | --- | --- |
| INT.09, INT.10 và INT.11G | 679 PASS | 679 PASS trong lượt full |
| Toàn backend | 2.289 PASS, 62 FAIL, 61 ERROR, 19 SKIP, 803 subtest PASS | 2.289 PASS, 62 FAIL, 61 ERROR, 19 SKIP, 803 subtest PASS |

Lượt full sau migration mất 210,44 giây. XML của hai lượt full trùng từng tên ca và trạng thái FAIL, ERROR hoặc SKIP. Các test Query Understanding, Validator, Query/Investigation và workspace sử dụng harness hiện có với mock provider và graph fixture. Chưa chạy verifier live riêng.

**Verdict: PASS cho REF.04A.** Không phát hiện regression mới. Tách Query Orchestration khỏi Investigation là công việc REF.04B. Index vẫn trống.
