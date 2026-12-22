# INT.10A-FIX.B — Constraints & Context

## Vấn đề và cách sửa

| Vấn đề | Thay đổi |
| --- | --- |
| Tìm theo IP hoặc tài khoản quan sát bị buộc chọn một nguồn hoặc scope. | Prompt và Validator cho phép Event lookup trên phạm vi được cấp quyền. Kết quả theo giá trị quan sát giữ Event ID và provenance riêng, không phân giải thành một danh tính chung. Cơ chế khôi phục câu điều tra IP đã có không còn bắt buộc chọn một scope. |
| Planner từ chối allowlist có nhiều nguồn hoặc scope. | Planner chuyển allowlist thành điều kiện có kiểu trong EventFilter. Neo4j lấy hợp các giá trị trong từng chiều và giao giữa nguồn, scope, thời gian và bộ lọc khác. Aggregate dùng một tập Event khớp truy vấn, nên Event nằm trong nhiều scope không bị đếm lặp. Executor kiểm giới hạn trước khi đọc và đối chiếu bundle sau khi đọc. |
| Entity discovery bị chặn khi allowlist chứa cả loại scope không liên quan. | Planner chỉ tìm ở các scope đã cấp quyền và phù hợp với loại Entity. Scope tường minh không tương thích vẫn bị từ chối. Mỗi Entity giữ riêng ID, identity scope và provenance. |
| Mốc trong câu hỏi có thể bị bỏ sót nếu UI cấp một mốc khác. | Validator yêu cầu các mốc ISO trong câu hiện diện trong tập Objective Event. Prompt hướng dẫn đưa mốc vào đúng nhánh được yêu cầu. Bộ lọc thời gian tường minh từ UI tiếp tục áp dụng ở cấp lượt hỏi. Nếu mốc bị bỏ sót hoặc mâu thuẫn với cấu hình, Validator báo lỗi thay vì chạy phạm vi rộng hơn. |

Objective Schema không đổi. Chỉ thêm hai giá trị danh sách nội bộ vào EventFilter. Explorer vẫn dùng contract cũ. Điều kiện ACK, fingerprint, nguồn, scope, các điều kiện ở hai đầu tương quan và giới hạn aggregate vẫn được kiểm tra. Correlation hiện có tiếp tục fail-closed với giới hạn nguồn khi reader không thể chứng minh authority ở cả hai đầu.

## Kiểm chứng

| Hạng mục | Kết quả |
| --- | --- |
| Hồi quy tập trung INT.09, INT.10 và INT.11G | 543 PASS trong 94,04 giây. Ruff và git diff --check đạt. |
| Oracle nghiệp vụ offline | 50/50 PASS, 0 PENDING_REVIEW. U43 và U44 READY, giữ nguyên văn câu hỏi và tiêu chí chấm. |
| INT.10C trên SQLite và Neo4j Development chỉ đọc | 41 PASS, 8 EXPECTED_BLOCK, 1 KNOWN_CONTRACT_LIMIT (U36). Tập ID của U43 là 72 HTTP Event, U44 là 15 Authentication Event. Kiểm tra raw digest trên mẫu của 17 nguồn. |
| Workspace với provider mock và dữ liệu Development | 9 cảnh báo mặc định. Hai nguồn và hai scope được chọn cho số đếm đúng 9. Chọn riêng sensor intranet_server cho số đếm 6. U43 và U44 có cùng tập ID với reader tham chiếu. |
| Dữ liệu | SHA-256 tệp SQLite và kết quả kiểm kê Neo4j giữ nguyên trong ma trận Workspace. Verifier INT.10C cũng báo state_preserved. |
| Gemini live | NOT_RUN, 0 lượt gọi. |

Kiểm thử scope bao phủ cả Event khớp nhiều token, source ngoài allowlist, bảo toàn bound UI một phía và Objective độc lập. Lượt Workspace đi qua adapter request và pipeline hiện tại trong cùng tiến trình, dùng mock cho provider. Lượt INT.10C dùng oracle và reader kiểm tra baseline, không chạy Gemini.

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
$tests = @(rg --files backend/tests -g 'test_int09*.py' -g 'test_int10*.py' -g 'test_int11g_graphrag_workspace.py')
& $py -B -m pytest -q -p no:cacheprovider @tests
& $py -B scripts/verify-int10a-soc-business.py --offline --review-file docs/int10a_fix02_oracle_reviews.json
```

## File và lý do thay đổi

- Trong `backend/src/soc_graphrag/modules/query_understanding/`, cập nhật `prompts.py`, `validator.py` và `investigation_seed.py` để sửa ràng buộc. Cập nhật `business_evaluation.py` để kiểm phân bố mới của U43/U44.
- Cập nhật `retrieval_planning/planner.py`, `evidence_access/graph.py`, `evidence_access/retrieval.py`, `retrieval_execution/executor.py` và `retrieval_execution/bundle_validation.py` để biên dịch, thực thi và kiểm lại điều kiện theo tập. Request bundle giữ cấu trúc cũ khi không dùng điều kiện danh sách.
- Trong `resources/query_understanding/`, cập nhật `kg_semantic_catalog.json` từ FIX.A, oracle U43/U44 trong `soc_business_evaluation_v2.json` và Q43 trong `evaluation.json`. Cập nhật pin corpus trong `docs/int10a_fix02_oracle_reviews.json`. Nội dung các review giữ nguyên và đã chạy đối chiếu lại.
- Cập nhật `scripts/verify-int10c-retrieval-execution.py` để oracle runtime so khớp điều kiện tập và kỳ vọng mới.
- Trong `backend/tests/`, cập nhật `test_int09b_graph_query.py`, `test_int10a_business_evaluation.py`, `test_int10a_fix02.py`, `test_int10a_fix03.py`, `test_int10a_fix05.py`, `test_int10a_investigation_clarification.py`, `test_int10a_query_understanding.py`, `test_int10b_retrieval_planning.py` và `test_int10c_retrieval_execution.py` cho contract mới và các ca hồi quy.
- Cập nhật contract tại `docs/int10a_query_understanding.md` và `docs/int10b_retrieval_planning.md`. Thêm báo cáo này. Không xóa file.

## Giới hạn còn lại

- Mặc định gồm toàn bộ tập dữ liệu mà TrustedContext cho phép. Nếu context giới hạn theo verified scope, Event thiếu scope vẫn nằm ngoài tập đó. Source/scope tường minh đi qua bộ lọc UI hoặc ID/token đã được grounding. FIX.B chưa thêm cơ chế phân giải tên nguồn hoặc scope viết tự do trong câu hỏi.
- Prompt định hướng LLM gắn mốc thời gian vào Objective đúng. Validator kiểm căn cứ mốc và phát hiện mốc bị bỏ sót. Độ chính xác của việc hiểu cụm thời gian và chọn đúng nhánh trong mọi cách diễn đạt chưa được đo với Gemini live.
- Các operation cần identity scope cụ thể vẫn giữ guard, gồm đọc observation chọn lọc và tương quan khi không chứng minh được quyền ở hai đầu. U36 vẫn là giới hạn đã biết. Bảng HTTP vẫn hiển thị tối đa 20 dòng mặc dù lấy được 72 Event. Các vấn đề trình bày và Inspector không thuộc FIX.B.
