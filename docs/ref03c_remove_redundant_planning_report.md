# REF.03C – Remove Redundant Planning

## Baseline

REF.03B đang nằm trong working tree và được bảo toàn. Baseline đã ghi nhận 672 test tập trung PASS. Toàn backend có 2.282 PASS, 62 FAIL, 61 ERROR, 19 SKIP và 803 subtest PASS. Trước khi đổi runtime, chạy spy trên các luồng Query và Investigation để đo số lần gọi thực tế.

## Điểm gọi Planner trong sản phẩm

| Điểm gọi | Đầu vào và mục đích | Xử lý |
| --- | --- | --- |
| `InvestigationOrchestrator.run`, preflight | QueryResult gốc, budget lượt chạy. Khi bị từ chối, dừng trước truy xuất và giữ reason. | Query dùng kết quả lập plan của RetrievalService, giữ nguyên BLOCKED, diagnostics và stages rỗng. Investigation giữ preflight trước khi chọn Playbook và suy ra anchor. |
| `select_playbook` | Objective, subject và phạm vi nguồn/thời gian từ query. | Không gọi Planner. Giữ chính sách từ chối khi có nhiều candidate khác nhau. |
| `objective_builder._build` | Objective cộng dồn sau từng task, authority, thời gian anchor và budget hiện hành. | Giữ kiểm tra từng tập Objective khác nhau để không làm mất partial work và diagnostics. Survey và supplementary đều dùng bước này. |
| `plan_supplementary`, tra candidate | Candidate một task vừa được `_build` duyệt. Đọc parameters để tìm evidence có coverage tương đương. | Bỏ lần gọi lặp. Dùng parameters từ đúng plan đã chấp nhận trong cùng lần build, cùng Objective, dependency, context, time window và budget. Plan này chỉ dùng để so coverage. |
| `objective_builder`, kiểm tra coverage của stage cũ | Query được khôi phục và budget của stage đã thực thi. | Giữ việc dựng plan rồi so bước đã chạy để xác minh phạm vi và kết quả cũ trước khi dùng lại. |
| `RetrievalService.execute` | QueryResult cuối cùng và budget của từng stage. | Giữ lần lập plan chính thức. Service giữ nguyên signature và kết quả. Follow-up lập plan với budget còn lại. |
| `RetrievalExecutor.execute → RetrievalPlanner.verify_plan → plan` | Plan cần kiểm tra, QueryResult và budget do backend cấp. | Giữ kiểm tra trước mọi lần đọc. Direct Executor và đường gọi chung đều áp dụng cùng quy tắc. |

**Luồng trước**: Query qua preflight → plan ở service → replan xác minh ở Executor. Investigation còn có lập plan cho từng candidate, gồm lần lặp để lấy parameters.

**Luồng sau**: Query qua plan ở service → replan xác minh ở Executor. Investigation giữ preflight, dùng plan đã duyệt để lấy parameters của candidate và tiếp tục lập plan chính thức khi thực thi từng stage. Survey và follow-up có thể trùng với một candidate cuối, nhưng tiếp tục đi qua cùng biên service. Tái sử dụng plan ở biên đó sẽ cần thêm cách truyền plan và ràng buộc nó với QueryResult và budget mà bước này không đưa vào.

## Plan integrity

`verify_plan` tính lại plan từ QueryResult chính tắc. Planner kiểm tra trạng thái READY, schema, Mode/context, dependency và thứ tự, thời gian, capability, bộ lọc nguồn và scope, lựa chọn operation và parameters, budget trang/seed/aggregate/tool call. So sánh bao gồm toàn bộ `RetrievalPlan` với context, budget và các bước đã sắp thứ tự. Kiểm tra kiểu hoặc tính bất biến của object riêng lẻ không chứng minh được các ràng buộc này. Executor còn pin graph target và xác minh bundle/provenance. Các ca chỉnh plan, đổi target trong plan, đổi objective, vượt budget và dependency treo đều bị chặn trước tool call.

## Số lần gọi đo bằng spy

| Trường hợp | Trước | Sau |
| --- | ---: | ---: |
| Query thông thường | 3 | 2 |
| Query bị Planner từ chối vì budget | 1 | 1 |
| Query có Objective phụ thuộc | 3 | 2 |
| Investigation chỉ survey | 6 | 6 |
| Investigation có survey và follow-up | 9 | 8 |
| Investigation có hai Playbook candidate, không chọn Playbook | 3 | 3 |

Với follow-up, chuỗi budget đo được trước là 100 × 4, 99 × 5. Sau là 100 × 4, 99 × 4. Lần bị bỏ thuộc candidate dùng budget 99. Ở ca có hai Playbook candidate, preflight tiếp tục chạy trước policy selection để giữ kiểm tra từ chối ban đầu và thứ tự xử lý.

## File và LOC

- `evidence_reasoning/orchestrator.py`: chuyển Query sang một điểm lập plan ban đầu. Giữ preflight Investigation.
- `evidence_reasoning/objective_builder.py`: trả plan đã duyệt qua helper nội bộ, giữ contract `build()` của các caller khác.
- `test_int10f_graphrag_integration.py`: spy và assertion cho sáu kịch bản.
- `test_int10c_retrieval_execution.py`: bốn biến thể chống thay plan hoặc chạy ngoài budget.
- Báo cáo này.

Graph Retrieval giữ 11 file và 3.187 dòng vật lý, service giữ 24 dòng. Hai file Evidence Reasoning tăng từ 715 lên 735 dòng vật lý, chủ yếu do helper typed giữ contract `build()` và nhánh giữ diagnostics khi Planner từ chối Query. Không thêm production file hoặc model.

## Kiểm thử và kết luận

- Nhóm test liên quan chạy riêng: 138 PASS. Lượt toàn backend bao gồm INT.09, INT.10 và INT.11G, thống kê từ XML: 679/679 PASS, tăng bảy ca.
- Toàn backend: 2.289 PASS, 62 FAIL, 61 ERROR, 19 SKIP và 803 subtest PASS trong 223,29 giây. Danh sách và trạng thái từng ca FAIL, ERROR và SKIP trùng REF.03B theo XML.
- Sau khi khởi động lượt full, ca budget được chỉnh để kiểm tra trực tiếp budget của Executor nhỏ hơn số Objective trong plan. Bốn ca integrity chạy lại trên phiên bản test cuối đều PASS. Runtime không thay đổi giữa hai lượt.
- Ruff, smoke import RetrievalService và API, và `git diff --check` đạt. Test tích hợp dùng fixture graph và mock LLM, chưa chạy verifier live riêng.
- Còn giữ bước xác minh plan trong Executor và bước tái lập plan để xác minh coverage. Chưa đạt một lần gọi Planner trên mỗi stage.

**Verdict: PASS cho REF.03C.** Không phát hiện hồi quy mới. Index Git vẫn trống.
