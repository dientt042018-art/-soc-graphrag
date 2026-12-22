# INT.10A-FIX.D.1 và FIX.D.2 — Bỏ Intent và hoàn thiện Mode

## Thay đổi

- `Interpretation`, `QueryResult`, schema Gemini và prompt bỏ trường `intent`. Validator không còn dùng nhãn của provider để cho phép hoặc chặn một Mode. Planner giữ nguyên ánh xạ Objective sang operation và toàn bộ kiểm tra quyền theo capability. Client dùng `soc.query-understanding.v2` và `soc.graphrag.workspace.v2`.
- QUERY chỉ thực thi các Objective truy xuất bằng chứng đã được yêu cầu. Nếu yêu cầu chỉ cần Playbook, Query Understanding có thể trả `NEEDS_CLARIFICATION / INVESTIGATION_MODE_REQUIRED` cùng hướng dẫn chọn Investigation. Khi yêu cầu gồm cả bằng chứng cụ thể và điều tra rộng hơn, prompt chỉ giữ phần truy xuất trực tiếp và prompt trả lời hướng dẫn chuyển chế độ cho phần còn lại. Workspace hiển thị hướng dẫn theo Mode, kể cả khi sinh phản hồi phải dùng fallback.
- INVESTIGATION tiếp tục chọn Playbook từ đối tượng và ngữ cảnh đã xác minh. Backend giữ Mode do ứng dụng cấp trong suốt lượt. Recovery trong `investigation_seed.py` chỉ bỏ trường cũ khỏi kết quả, giữ nguyên Regex, điều kiện và tác vụ khởi đầu.
- Business Evaluation **2.1** bỏ C03 và giữ nguyên mã của bảy tiêu chí còn lại. C02 và diagnostics dùng trạng thái sau validation để xác định diễn giải được chấp nhận. Sai trạng thái nghiệp vụ vẫn bị C01 đánh FAIL. Hai ca âm về thay phép đếm HTTP bằng dò Entity hoặc thêm relationship thiếu seed vẫn FAIL tại C01, với reason đã được kiểm tra. Ngưỡng 46/50 và các ngưỡng theo nhóm được giữ.
- Hai fixture giữ nguyên câu hỏi, ngữ cảnh, Objective, ràng buộc và rubric. Manifest mới pin phiên bản, danh sách tiêu chí, corpus, prompt và schema. 28 review được gắn lại digest sau khi xác nhận dữ liệu nghiệp vụ và kết quả plan tương đương. Nội dung, reviewer và verdict cũ được giữ trong ledger mới. Ledger lịch sử vẫn được lưu riêng.

## Kiểm chứng

| Hạng mục | Kết quả |
| --- | --- |
| Hồi quy backend INT.09, INT.10 và INT.11G | 561 PASS trong 98,37 giây. |
| So sánh FIX.C và FIX.D.1–D.2 | 50/50 `PlanResult` tương đương, gồm 42 READY và 8 BLOCKED. So khớp toàn bộ plan sau khi đối chiếu thứ tự tuần tự hóa của tập capability, cùng 50 kết quả hiểu câu hỏi sau khi loại trường đã bỏ và metadata phiên bản/thời gian. |
| Business Evaluation offline v2.1 | 50/50 PASS, 50 REPRESENTABLE, 0 PENDING_REVIEW. Kết quả chỉ có C01, C02 và C04–C08. |
| QUERY trong pipeline mock | Yêu cầu hỗn hợp trả đúng Event ID của Objective trực tiếp, không có Playbook hay hypothesis. Yêu cầu chỉ chạy Playbook trả hướng dẫn với 0 lượt truy xuất. Ca INVESTIGATION với cùng dạng đối tượng vẫn chọn PB.02. |
| Frontend | 11 test PASS. ESLint, TypeScript và production build PASS. Vite vẫn cảnh báo bundle chính vượt 500 kB. |
| CLI và mã nguồn | Demo INT.10A READY, verifier Planner offline PASS. Ruff và `git diff --check` đạt. |
| Gemini live, browser live và cơ sở dữ liệu vận hành | NOT_RUN. Hồi quy dùng provider mock, graph double và SQLite fixture. |

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
$tests = @(rg --files backend/tests -g 'test_int09*.py' -g 'test_int10*.py' -g 'test_int11g_graphrag_workspace.py')
& $py -B -m pytest -q -p no:cacheprovider @tests
& $py -B scripts/verify-int10a-soc-business.py --offline --review-file docs/int10a_fixd_oracle_reviews.json
```

## File thay đổi

- `backend/src/soc_graphrag/modules/query_understanding/`: `models.py`, `prompts.py`, `validator.py`, `service.py`, `investigation_seed.py`, `business_evaluation.py`, `output_diagnostics.py` cho contract, Mode, recovery và chấm điểm.
- `backend/src/soc_graphrag/modules/retrieval_planning/planner.py`, `modules/response_generation/prompts.py` và `api/graphrag.py` cho Planner, hướng dẫn trả lời và response Workspace. Orchestrator giữ nhánh Playbook vốn đã dựa vào Mode.
- Trong `frontend/src/features/graphrag/`: `types/graphragTypes.ts`, `hooks/useGraphRAG.ts` và `components/GraphRAGContextBar.tsx` cho contract v2 và hướng dẫn chọn Mode.
- Trong `scripts/`: `verify-int10a-query-understanding.py`, `verify-int10a-soc-business.py`, `verify-int10b-retrieval-planning.py`, `verify-int10d-evidence-reasoning.py`, `verify-int10f-graphrag.py` để cập nhật fixture mock, manifest và đường dẫn ledger.
- Trong `backend/tests/`: `test_int10a_query_understanding.py`, `test_int10a_business_evaluation.py`, `test_int10a_fix02.py`, `test_int10a_fix03.py`, `test_int10a_fix05.py`, `test_int10a_investigation_clarification.py`, `test_int10b_retrieval_planning.py`, `test_int10c_retrieval_execution.py`, `test_int10d_evidence_reasoning.py`, `test_int10f_graphrag_integration.py` và `test_int11g_graphrag_workspace.py` để cập nhật contract và kiểm hồi quy.
- Cập nhật `resources/query_understanding/evaluation.json`, `resources/query_understanding/soc_business_evaluation_v2.json`, `docs/int10a_query_understanding.md`, `docs/int10a_soc_business_evaluation_v2.md` và `docs/int11g_graphrag_workspace.md`. Thêm `docs/int10a_fixd_oracle_reviews.json` và báo cáo này. Không xóa file.

## Giới hạn

Tách phần bằng chứng cụ thể khỏi mục tiêu điều tra rộng trong câu hỏi tự nhiên dựa trên prompt và cần kiểm chứng riêng khi có lượt Gemini live được phép. Điều kiện backend không kích hoạt Playbook trong QUERY đã được kiểm tra với mock. Benchmark và báo cáo 2.0 vẫn có giá trị lịch sử, còn gate hiện hành yêu cầu manifest 2.1. FIX.D.3 chưa được thực hiện.
