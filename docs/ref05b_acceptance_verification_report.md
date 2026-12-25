# REF.05B – Acceptance Verification

## Kết luận

**Verdict: PASS.** Đã khắc phục lỗi collection, chạy full backend không loại trừ test file nào, và JUnit xác nhận từng node ID FAIL/ERROR/SKIP giữ nguyên trạng thái so với REF.04B. REF.05B và các regression INT.09/10/11G đều PASS.

## 1. Worker collection blocker

Ba test file bị ảnh hưởng lúc collection:

- `backend/tests/test_normalization_worker.py`
- `backend/tests/test_raw_consumer.py`
- `backend/tests/test_runtime_attribution.py` (import helper từ `test_normalization_worker.py`, nên kế thừa lỗi)

Traceback đi từ hai test đầu vào package module (`soc_graphrag.worker.normalization_worker` hoặc `soc_graphrag.worker.raw_consumer`), Python nạp `soc_graphrag.worker.__init__`, rồi dừng tại dòng import `.credentials` với `ModuleNotFoundError: No module named 'soc_graphrag.worker.credentials'`. `credentials.py`, `errors.py`, `models.py`, `repository.py` và `service_models.py` không tồn tại trong `soc_graphrag.worker`.

Kiểm tra cho thấy `worker/__init__.py` không chứa export Worker; toàn bộ 219 dòng của nó là bản sao byte-for-byte của `modules/source_registry/service.py` (SHA-256 `C7579037F6E90F863CADA35AC85606FE419A4A6543AD12CA73EA8A9DB65C282B` khi phát hiện). Git HEAD ghi nhận `worker/__init__.py` rỗng. REF.04B đã chạy full suite tới pytest summary, vì vậy lỗi import này chưa có ở baseline đó. Mốc ghi file hiện tại cũng nằm trong đợt thay đổi REF.05B. Đây là file contamination phát sinh trong working-tree implementation window, độc lập về nội dung với rename `evidence_reasoning` → `investigation`; không phải lỗi package resolution do migration.

Đã khôi phục `worker/__init__.py` về package marker rỗng đúng như HEAD. Không thay đổi Worker runtime modules, không thêm credentials module, không đổi import của Worker. Sau sửa, `import soc_graphrag.worker` thành công; `find_spec('soc_graphrag.worker.credentials')` trả `None` như dự kiến vì credentials của Source Registry ở module riêng.

## 2. Full regression

Chạy nguyên bộ, không loại trừ file:

```powershell
backend\.venv\Scripts\python.exe -m pytest backend/tests -q
```

Kết quả: **2,316 passed, 62 failed, 61 errors, 19 skipped, 803 subtests passed**. Collection hoàn tất; không còn Worker import error. So với REF.04B aggregate baseline (**2,291 passed, 62 failed, 61 errors, 19 skipped, 803 subtests passed**), FAIL/ERROR/SKIP không tăng và PASS tăng 25 nhờ test mới.

INT.09/10/11G được chạy riêng sau khi bổ sung spy assertions: **706 passed in 106.03s**. Hai test call-count mới đều pass. Không có lỗi test trong suite tập trung.

JUnit baseline `backend/.pytest_cache/ref04b-final.xml` và JUnit hiện tại `backend/.pytest_cache/ref05b-acceptance.xml` được đối chiếu theo `classname::name` và trạng thái. Baseline có 62 FAIL, 61 ERROR, 19 SKIP; hiện tại có đúng cùng 62/61/19. Tập node ID và trạng thái của từng ca đều trùng, không có node ID mới bị FAIL/ERROR/SKIP; 25 node ID mới đều PASS. Không sửa test baseline, migration, Worker runtime behavior hay module ngoài phạm vi để giảm lỗi.

## 3. Runtime call counts bằng spy/mock

Đếm Planner qua `RetrievalPlanner.plan`, RetrievalService qua `RetrievalService.execute`, và LLM qua `Mock.calls` cùng `RunMetrics.llm_calls`. Kết quả:

| Luồng | LLM calls | Planner calls | RetrievalService calls | Retrieval stages | Ghi chú |
| --- | ---: | ---: | ---: | ---: | --- |
| Query thông thường | 2 | 2 | 1 | 1 | Query Understanding + Response; không gọi Investigation |
| Investigation survey-only | 3 | 6 | 1 | 1 | Query Understanding, Hypothesis Generation, Response |
| Investigation follow-up | 3 | 8 | 2 | 2 | Budget Planner của stage hai còn 99 sau stage một |
| Catalog unavailable fallback | 2 | 3 | 1 | 1 | Query Understanding + Response; không Hypothesis/Evaluator; PARTIAL |
| Ambiguous anchor fallback | 2 | 3 | 1 | 1 | Cùng retrieval-only behavior, diagnostic `AMBIGUOUS_PLAYBOOK_ANCHOR` |

Hai fallback count gồm Query Understanding validation, Investigation preflight và plan thực thi trong RetrievalService. Các số survey/follow-up giữ đúng REF.04B baseline; không có batch planning và không giảm số Planner calls. Assertions spy nằm trong `test_int10f_graphrag_integration.py`.

## 4. LOC toàn bộ production files bị ảnh hưởng

Đếm dòng vật lý. Bảy integration file chỉ đổi import path và giữ nguyên số dòng. Bảng tổng:

| Nhóm production | Trước REF.05B | Sau REF.05B | Delta |
| --- | ---: | ---: | ---: |
| Investigation package, toàn bộ files | 1,982 | 2,100 | +118 |
| `graphrag/query_understanding.py` | 152 | 130 | -22 |
| Import-only integration files: GraphRAG models/service và Response Generation context/http/models/service/formatter | 1,436 | 1,436 | 0 |
| **Tổng tất cả production files bị ảnh hưởng** | **3,570** | **3,666** | **+96** |

Phân loại thay đổi:

- **Di chuyển:** 1,982 dòng của package đổi đường dẫn package; đây không phải LOC thêm. 87 dòng selector được gộp vào `playbooks.py`, không còn file riêng. Trách nhiệm seed recovery chuyển khỏi Query Understanding sang Investigation service.
- **Loại bỏ khỏi Query Understanding:** 22 dòng physical call/recovery path. Seed full-match helper vẫn tồn tại trong Investigation.
- **Bổ sung/đổi cấu trúc trong Investigation:** package tăng ròng 118 dòng, chủ yếu do catalog-unavailable fallback, ambiguity handling và Investigation-owned recovery. Con số là net physical-line delta, không phải gross dòng mới: package đồng thời nhận selector logic và có chỉnh sửa service/playbooks.
- **Tổng:** sau khi cộng Query Understanding giảm 22, toàn bộ phạm vi tăng ròng 96 dòng. Không thể tách gross additions/deletions thành con số chính xác hơn vì không có snapshot source hoàn chỉnh của working tree trước REF.05B; báo cáo REF.05A cung cấp aggregate và file LOC, còn các integration imports không làm đổi line count.

## 5. Kiểm tra khác

- Ruff trên Investigation, Query Understanding, GraphRAG/Response integration và test liên quan: **Passed**.
- Fresh-process import của Investigation, GraphRAG, Graph Retrieval, Response Generation và API: **Passed**.
- Search stale refs (`modules.evidence_reasoning`, `investigation.orchestrator`, `investigation.selector`): không có kết quả trong `backend/src`, `backend/tests`, `scripts`.
- `git diff --check`: **Passed**, chỉ có cảnh báo Git chuẩn hóa LF/CRLF.
- Worker package marker đã khôi phục; không thay đổi Worker runtime contract.
- Không gọi Gemini/Neo4j live, không sửa dữ liệu, không commit/push, không triển khai REF.05C.

## Verdict

**PASS.** Collection được khôi phục; full backend chạy không loại trừ file; toàn bộ node ID FAIL/ERROR/SKIP khớp REF.04B; 25 test mới đều pass; INT.09/10/11G đạt 706 pass. JUnit artifacts: `backend/.pytest_cache/ref04b-final.xml` (baseline) và `backend/.pytest_cache/ref05b-acceptance.xml` (current). Không triển khai REF.05C, không commit/push.
