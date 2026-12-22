# INT.10A-FIX.C — Objective & Validation

## Vấn đề và cách sửa

| Vấn đề | Cách xử lý |
| --- | --- |
| Provider phải khai báo cùng một phụ thuộc ở `subjects` và `depends_on`. Bỏ trống khai báo thứ hai làm Objective hợp lệ bị từ chối. | `depends_on` có thể vắng mặt hoặc rỗng. Validator điền dependency từ các subject `OBJECTIVE`, chuẩn hóa khai báo lặp và xác lập thứ tự topo. Danh sách không rỗng phải khớp tập tham chiếu có kiểu. |
| Validator suy quyền truy xuất từ `expected_output`. Ví dụ `EVENTS` kiểm quyền `FindEvents` dù một Event ID cần `GetEvent`. | Planner chọn operation từ output, subject, binding và constraint, rồi kiểm capability của operation đó. Validator tiếp tục kiểm grounding, context và tính nhất quán của Objective. |
| Planner chặn `entity_type` trên Event objective ngay cả khi Entity seed hoặc relationship đã chứng minh chính kiểu đó. | Chấp nhận qualifier đã được chứng minh. Nếu qualifier mâu thuẫn với seed hoặc cần một bộ lọc mà operation chưa có, Planner chặn có mã lý do. |
| Một số trường hợp mâu thuẫn bị diễn giải thành thiếu thông tin. | Dependency sai nguồn/scope, lớp và subtype mâu thuẫn, hoặc role không thể trỏ đến kiểu Entity khai báo trả `INVALID_OUTPUT`. Thiếu Event seed cho yêu cầu cần seed vẫn trả `NEEDS_CLARIFICATION`. Event type ngoài catalog và correlation bị chặn theo policy vẫn trả `UNSUPPORTED`. Objective hợp lệ nhưng operation không được cấp quyền trả `BLOCKED` ở Planner. |

Kiểm tra đích tham chiếu tồn tại, kiểu kết quả, self-reference và chu trình vẫn áp dụng. Planner vẫn chỉ xử lý một typed binding trên mỗi bước. Trường hợp nhiều cha có thể biểu diễn trong DAG nhưng bị chặn trước truy xuất. Quy tắc chọn scope, giới hạn thời gian, evidence pin và điều kiện tương quan từ FIX.A–B được bảo toàn.

Evaluator và diagnostic đối chiếu dependency hiệu lực khi khai báo được bỏ trống. Một khai báo mâu thuẫn vẫn bị từ chối và hiển thị trong phần chẩn đoán draft. Bộ 50 câu, oracle, review ledger và ngưỡng nghiệm thu giữ nguyên.

## File thay đổi

- `backend/src/soc_graphrag/modules/query_understanding/` gồm `models.py` cho trường tùy chọn và tham chiếu có kiểu, `validator.py` cho chuẩn hóa và kiểm tra nhất quán, `prompts.py` cho hướng dẫn provider, `business_evaluation.py` và `output_diagnostics.py` cho đối chiếu dependency hiệu lực.
- `backend/src/soc_graphrag/modules/retrieval_planning/planner.py` xử lý dependency đã được chuẩn hóa, kiểm quyền của operation được chọn và chỉ chấp nhận qualifier dư khi đã có căn cứ.
- `backend/tests/` gồm `test_int10a_query_understanding.py`, `test_int10a_business_evaluation.py`, `test_int10a_fix02.py`, `test_int10a_fix04.py`, `test_int10a_fix05.py`, `test_int10a_investigation_clarification.py`, `test_int10b_retrieval_planning.py` và `test_int10c_retrieval_execution.py`. Các ca cũ cập nhật ranh giới bị chặn. Các ca mới bao phủ bỏ khai báo phụ thuộc, chu trình từ tham chiếu, chọn GetEvent, qualifier dư và từ chối bộ lọc không thể thực thi.
- Cập nhật contract tại `docs/int10a_query_understanding.md` và `docs/int10b_retrieval_planning.md`. Thêm báo cáo này. Không xóa file.

## Kiểm chứng

| Hạng mục | Kết quả |
| --- | --- |
| Hồi quy backend INT.09, INT.10 và INT.11G | 558 PASS trong 99,57 giây. |
| Business Evaluation offline | 50/50 PASS, 50/50 REPRESENTABLE, 0 PENDING_REVIEW. |
| Frontend unit | 11 PASS. |
| Kiểm tra mã nguồn | Ruff và `git diff --check` đạt. |
| Gemini live, Neo4j Development và browser live | NOT_RUN. Provider mock, graph double và SQLite fixture được dùng trong các test backend liên quan. |

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
$tests = @(rg --files backend/tests -g 'test_int09*.py' -g 'test_int10*.py' -g 'test_int11g_graphrag_workspace.py')
& $py -B -m pytest -q -p no:cacheprovider @tests
& $py -B scripts/verify-int10a-soc-business.py --offline --review-file docs/int10a_fix02_oracle_reviews.json
```

## Giới hạn

- Mỗi Planner step vẫn chỉ tiêu thụ một typed reference. Thêm `entity_type` không tạo phép lọc Entity mới cho Event; kiểu phải đã được chứng minh bằng seed hoặc role.
- FIX.C kiểm contract và hành vi offline. Kết quả chưa đo khả năng Gemini tạo đúng Objective và dependency từ câu hỏi thực tế.
- Mode, Intent và `investigation_seed.py` thuộc FIX.D. Trong FIX.C, test về recovery chỉ đổi chỗ xác minh quyền từ kết quả hiểu câu sang kết quả lập kế hoạch.
