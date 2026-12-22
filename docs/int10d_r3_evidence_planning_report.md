# INT.10D-R3 — Evidence Planning

## Thiết kế

Trước R3, orchestrator giao các Task từ playbook hoặc mẫu H01–H04 cho `build()`. R3 bổ sung `plan_supplementary(query, anchor, subject, hypotheses, stages, planner)` trong cùng module. Hàm dùng cách tiếp cận Evidence Requirements và phân rã mục tiêu nêu trong đặc tả. Đầu vào vẫn là các contract đã có. Đầu ra là `(QueryResult | None, diagnostics)`, phù hợp với Validator và Retrieval Planner hiện hành. Hàm `build()` giữ nguyên.

| Fact | Task theo thứ tự phụ thuộc |
| --- | --- |
| `APPROVED_ALERT_SIGNATURE` | `alert` |
| `EC01_MATCHING_FLOW` | `alert`, `alert_flow` |
| `DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW` | `http_request` |
| `INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW` | `user_auth` |
| `H03_FAILURE_CHAIN` | `user_auth` |
| `LINKED_LATER_SUCCESS` | `user_auth`, `ssh_login_accepted` |

Hai kỳ vọng đối lập của cùng predicate dùng chung Task. Hàm gộp Task theo mục đích truy xuất, bỏ qua ID giả thuyết và văn bản statement. Hypothesis có anchor, loại subject hoặc basis không phù hợp sẽ bị loại khỏi lượt lập kế hoạch. Với basis, hàm đối chiếu bước đã lập cho anchor và kiểm tra ref có trong kết quả stage 1 của bước đó. Objective ID được kiểm tra cùng bước truy xuất vì ID có thể lặp giữa các kế hoạch.

## Coverage, tái sử dụng và ngân sách

- So sánh FindEvents đã thực thi với tham số do Planner tạo cho Task, gồm subject, loại Event, trạng thái, source, scope và khoảng thời gian. Chỉ xét stage có TrustedContext, environment, graph target và mode phù hợp. Dùng trạng thái từng step để phân biệt truy xuất đã đủ với stage chỉ hoàn tất một phần. `Inventory.complete` tổng hợp theo loại Event với kiểm tra scalar, nên R3 dùng tham số thực tế của từng step để kiểm cả các tập source hoặc scope.
- FindEvents chỉ lấy trạng thái thất bại không bao phủ FindEvents cần mọi trạng thái. Task tương đương đã hoàn tất được tái sử dụng. Task từng bị giới hạn trả `RETRIEVAL_INCOMPLETE` và được bỏ khỏi lượt bổ sung. Ref hoặc thuộc tính thiếu trên dữ liệu đã truy xuất được ghi nhận là giới hạn. Không truy xuất lại cùng tập để tìm lại thuộc tính đó.
- EC.01 chỉ tái sử dụng kết quả theo seed khi plan trước mang cùng bộ lọc và typed binding. `Inventory.events`, `Inventory.checked_alerts` và các correlation ref đã kiểm tra giúp phân biệt seed hoàn tất có match, hoàn tất không có match và chưa kiểm tra. Seed liên quan lấy theo chữ ký đã duyệt trong catalog. Nếu thiếu seed hoặc signature, hàm báo diagnostic. Nếu cần truy xuất bổ sung, Find Alert Events làm seed cho CorrelateEvent ngay trong cùng plan.
- Trường hợp CorrelateEvent bị từ chối vì quyền source, capability hoặc ngân sách, các Objective hợp lệ khác vẫn có thể được trả về. Hàm không thêm lại bước seed đã đủ nếu bước tương quan không thể lập. Với tương quan còn thiếu, hàm giữ ít nhất một tool call cho bước bị bind và báo giới hạn nếu số seed đã biết vượt ngân sách. Planner và Executor vẫn giữ nguyên giới hạn phân trang, binding và tool call.
- `(None, ())` nghĩa là không cần truy xuất bổ sung trong phạm vi đã kiểm tra. `(None, diagnostics)` ghi rõ phần thiếu, bị giới hạn hoặc bị từ chối. Trạng thái coverage phục vụ quyết định truy xuất, còn việc xác nhận hay bác bỏ Fact thuộc evaluator.

## Ví dụ từ Planner thật

Fixture dùng `EC01_MATCHING_FLOW` với `expected=false`. Alert đã được đọc trong đúng sensor scope, nhưng EC.01 chưa chạy. Task yêu cầu là `alert → alert_flow`. Plan mới dùng cùng scope và tạo hai bước:

```json
[
  {
    "objective": "pb_task_1",
    "operation": "FindEvents",
    "dependencies": [],
    "bindings": []
  },
  {
    "objective": "pb_task_2",
    "operation": "CorrelateEvent",
    "dependencies": ["pb_task_1"],
    "bindings": [{
      "upstream_step_id": "pb_task_1",
      "result_type": "EVENTS",
      "argument": "record_id",
      "result_field": "data.events[].props.record_id",
      "cardinality": "FOR_EACH"
    }]
  }
]
```

Fixture thứ hai dùng hai Hypothesis có cùng chuỗi xác thực và kỳ vọng đối lập về `LINKED_LATER_SUCCESS`. Cả hai cần `user_auth` và `ssh_login_accepted`. Vì `user_auth` đã được truy xuất đầy đủ, Planner chỉ tạo một FindEvents cho `ssh_login_accepted`.

## File và số dòng

Số dòng đối chiếu với snapshot working tree trước R3. Một cặp dòng thay thế được tính là sửa, các dòng dư tính là thêm hoặc xóa.

| File | Thay đổi | Thêm | Sửa | Xóa |
| --- | --- | ---: | ---: | ---: |
| `evidence_reasoning/playbooks.py` | Ánh xạ sáu Fact sang Task | 9 | 0 | 0 |
| `evidence_reasoning/objective_builder.py` | Chọn bằng chứng còn thiếu, xác minh coverage và dựng Objective bổ sung | 324 | 1 | 0 |
| **Tổng mã nguồn** | | **333** | **1** | **0** |
| `backend/tests/test_int10d_evidence_planning.py` | Fixture RetrievalStage, đối chiếu Planner thật và hồi quy | 537 | 0 | 0 |

Báo cáo này là file Markdown duy nhất được thêm. Thay đổi nằm trong phạm vi dự kiến. Orchestrator, R2, evaluator và GraphRAG runtime tiếp tục dùng luồng hiện tại.

## Kiểm chứng và giới hạn

- **23 ca R3 PASS**, kiểm tra Fact, coverage, nhãn trạng thái, chênh lệch scope/source/subject/time, basis ngoài anchor, số lượng Task, EC.01, ngân sách và kế hoạch rỗng. Test dùng Validator và Retrieval Planner thật với fixture RetrievalStage. Có kiểm tra fail nếu gọi Gemini, RetrievalExecutor hoặc evaluator trong lúc lập kế hoạch.
- **189 test hồi quy PASS** cho INT.10D-R1/R2/R3, INT.10E, INT.10F và INT.11G. Ruff, Ruff format check và `git diff --check` đạt.
- R3 không có cơ chế tiếp tục trang hoặc seed cũ, nên trả diagnostic khi đọc tương đương đã bị giới hạn. EC.01 vẫn chịu giới hạn source/scope của Planner. Với câu hỏi có nhiều mốc thời gian phân bổ cho nhiều Objective độc lập, Validator hiện có có thể trả `TIME_REQUIRED` khi kế hoạch bổ sung chỉ chứa anchor và không thể đại diện mọi mốc trong câu hỏi. Fixture đã xác nhận nhánh này và giữ nguyên các mốc.
- R4 sẽ kết nối R2 với R3, thực thi kế hoạch bổ sung trong ngân sách còn lại và đánh giá Fact. R4 cũng cần xử lý coverage từ truy xuất bổ sung và nhánh không thể lập kế hoạch. R3 chưa chạy Neo4j hoặc Gemini Live.
