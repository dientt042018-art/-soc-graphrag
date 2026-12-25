# REF.03B – Unified Retrieval Contract

## Baseline và phạm vi

- Working tree ban đầu chứa thay đổi REF.03A chưa stage. Mốc REF.03A có 670 test tập trung PASS, full backend 2.280 PASS, 62 FAIL, 61 ERROR, 19 SKIP và 803 subtest PASS.
- Chạy lại INT.09, INT.10 và INT.11G trước khi sửa: 670 PASS trong 162,24 giây.
- Kiểm kê điểm gọi sản phẩm trong GraphRAG, Evidence Reasoning và Graph Retrieval. GraphRAG chọn context và evidence provider rồi gọi Orchestrator. Orchestrator là điểm gọi Executor cho cả Query và Investigation. Graph Explorer và verifier tiếp tục dùng thành phần cấp thấp của chúng.

## Call graph và contract

| Luồng | Trước | Sau |
| --- | --- | --- |
| Query | GraphRAG → Orchestrator → Planner → Executor | GraphRAG → Orchestrator → RetrievalService → Planner → Executor |
| Investigation | GraphRAG → Orchestrator → Planner → Executor cho mỗi giai đoạn | GraphRAG → Orchestrator → cùng RetrievalService cho survey và follow-up |
| Preflight và bổ sung Objective | Orchestrator và Objective Builder gọi Planner trực tiếp | Giữ cách gọi hiện có |
| Kiểm tra integrity khi thực thi | Executor → verify_plan → Planner | Giữ cách gọi hiện có |

```python
RetrievalService(evidence: EvidenceService)
RetrievalService.execute(
    query: QueryResult, *, budget: RetrievalBudget
) -> tuple[PlanResult, ExecutionResult | None]
```

`QueryResult` đã chứa Objective, thứ tự thực thi, `QueryRequest` với trusted context và time window, cùng `supplementary_time` do backend xác lập. Giữ nguyên đối tượng này qua Planner và Executor để chúng xác minh đúng contract. Budget được truyền nguyên vẹn cho cả hai. Service nhận cùng evidence provider đã được GraphRAG kiểm tra target. Executor tiếp tục xác minh target, scope/source, provenance và evidence bundle.

Service chứa lời gọi lập kế hoạch, kiểm tra có plan và giao plan kèm query cho Executor. Khi lập kế hoạch bị từ chối, trả `PlanResult` với lý do gốc và `None`. Khi thực thi, trả `ExecutionResult` gốc. `PlanResult` đi kèm vì `RetrievalStage` giữ plan cho diagnostics, workspace và đối chiếu evidence. Không thêm hoặc sửa model, schema API hay workspace contract.

Planner vẫn được gọi hai lần cho mỗi giai đoạn thực thi thành công, gồm lập plan và tái lập trong `verify_plan`. Luồng không có Playbook có thêm một lần preflight, tổng ba. Khi chạy Playbook, số lần gọi tăng theo số lần kiểm tra candidate, so sánh plan cho coverage và xây dựng Objective bổ sung. Các điểm gọi đó không đổi. Mode vẫn đi qua `QueryResult` và `ExecutionResult` để đối chiếu context, và service không phân nhánh theo Mode. Graph Retrieval không import Investigation.

## Thay đổi

| File | Hành động |
| --- | --- |
| `backend/src/soc_graphrag/modules/graph_retrieval/service.py` | Thêm điểm gọi chung cho một giai đoạn truy xuất. |
| `backend/src/soc_graphrag/modules/evidence_reasoning/orchestrator.py` | Chuyển survey, Query và follow-up sang service. Giữ xử lý stage, preflight và budget còn lại. |
| `backend/tests/test_int10c_retrieval_execution.py` | Thêm test so sánh kết quả và request có scope/source với Executor trực tiếp, cùng test từ chối vượt budget. |
| `backend/tests/test_int10d_evidence_reasoning.py` | Cập nhật chữ ký mock stage để nhận budget trực tiếp. Giữ nguyên các assertion. |
| `docs/ref03b_unified_retrieval_report.md` | Ghi nhận contract và kết quả. |

Không có file bị xóa. Graph Retrieval tăng từ 10 lên 11 file Python và từ 3.163 lên 3.187 dòng vật lý. Service có 24 dòng vì contract hiện có đã chứa toàn bộ dữ liệu Planner và Executor cần.

## Hồi quy phát hiện trong lượt đầu

Ba biến thể của `test_two_stage_budget_and_conflict` lỗi `AttributeError` vì mock của `_retrieve` vẫn nhận Planner theo chữ ký cũ. Sửa mock để nhận trực tiếp `RetrievalBudget`. Giữ nguyên toàn bộ assertion về budget, số giai đoạn, giả thuyết và xung đột. Chạy lại riêng ba biến thể: 3 PASS. Hai test service mới và hai ca tích hợp Query/Investigation đạt 4 PASS trong lượt kiểm tra tập trung.

Ruff, import smoke cho RetrievalService và API, và `git diff --check` đạt. Các test tích hợp dùng mock LLM và fixture graph. Chưa chạy verifier live riêng.

## Kết quả cuối

| Bộ kiểm thử | REF.03A | REF.03B |
| --- | --- | --- |
| INT.09, INT.10, INT.11G | 670 PASS | 672 PASS, gồm hai test mới |
| Toàn backend | 2.280 PASS, 62 FAIL, 61 ERROR, 19 SKIP, 803 subtest PASS | 2.282 PASS, 62 FAIL, 61 ERROR, 19 SKIP, 803 subtest PASS |

Lượt pytest cuối chạy toàn backend trong 355,31 giây. Đối chiếu XML REF.03A và REF.03B theo tên test và trạng thái cho thấy danh sách FAIL, ERROR và SKIP trùng khớp. Tập 672 test tập trung được thống kê từ cùng lượt chạy cuối.

**Verdict: PASS cho REF.03B.** Không có lỗi mới so với REF.03A. REF.03C còn việc xác định lần lập plan nào dư thừa và lần nào cần giữ để xác minh integrity.
