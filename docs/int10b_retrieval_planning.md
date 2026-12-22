# INT.10B — Objective-driven Deterministic Planning

## Interface

`RetrievalPlanner(budget=None).plan(query: QueryResult) -> PlanResult` dùng chung cho QUERY và INVESTIGATION. Planner kiểm tra lại contract bằng validator INT.10A, so sánh objective đã bind và thứ tự topo với kết quả upstream, rồi lập kế hoạch từ output, subject, constraint, dependency và TrustedContext. Goal không tham gia chọn operation. Không có I/O retrieval hoặc LLM.

- `READY` chứa `RetrievalPlan` theo contract `soc.retrieval-plan.v1`.
- `BLOCKED` có mã nguyên nhân và objective nếu xác định được. Trạng thái upstream chưa sẵn sàng giữ lý do đã có.
- `INVALID_PLAN` dành cho READY giả mạo, ràng buộc/thứ tự không khớp, schema sai hoặc kế hoạch khác kế hoạch được cấp quyền.
- `verify_plan(plan, query)` biên dịch lại từ `QueryResult` được ứng dụng cấp quyền rồi so sánh toàn bộ. INT.10C dùng phương thức này trước khi xử lý kế hoạch được nhận qua JSON. Pydantic cũng từ chối kiểu binding, thứ tự, chu trình hoặc kích thước sai.

`RetrievalPlan.context` giữ environment, graph target, mode, allowlist và capability. `steps` sắp xếp topo, có `step_id`, `objective_id`, dạng output, parameters phân biệt bằng `operation`, dependency, input bindings và giới hạn. `RetrievalStep.request_type` tham chiếu đúng lớp request của INT.09C. Kế hoạch chỉ là đầu vào của executor.

## Ánh xạ sang INT.09C

| Output | Request | Tham số và quy tắc cắt phạm vi |
|---|---|---|
| EVENTS | FindEvents | `filters, limit, offset`. Các truy vấn text theo observed IP/account giữ scope/nguồn và dùng giá trị quan sát. |
| EVENTS hoặc EXISTS từ Entity | ExpandEntity | `entity_id, role, filters, limit, offset`. Khi dùng binding, giữ identity scope của từng Entity trong Event filter. |
| EVENTS với Event ID hoặc OBSERVATIONS | GetEvent | `record_id`. `seed_filter` là điều kiện trước khi gọi từ upstream bundle. `projection` xác định dữ liệu Event hay quan sát cần bàn giao. |
| ENTITIES | FindEntities | `entity_type, value, scope, limit, offset`. Nếu có nhiều identity scope hợp lệ thì mỗi scope dùng một luồng phân trang riêng. |
| CORRELATIONS | CorrelateEvent | `record_id, rule`. Chỉ dùng seed Event có kiểu đã chứng minh. `seed_filter` áp vào seed. Giữ yêu cầu cùng rule scope và environment ở hai đầu. |
| COUNT hoặc GROUPED_COUNTS | AggregateEvents | `filters, group_by, entity_id, role, max_events`. Chỉ đọc phép đếm đúng từ bundle. |
| EXISTS trực tiếp | FindEvents | Một mục mỗi trang. Chỉ kết luận không tìm thấy khi đã đọc hết phạm vi có thẩm quyền và bundle đủ dữ liệu. |
| EVIDENCE_DETAILS | InspectEvidence | `record_id, raw_ordinal=None`. Ràng buộc trên seed được kiểm trước khi gọi. Dùng normalized evidence và raw pins theo request mặc định của INT.09C. |

Planner không tự tạo UUID hoặc digest. Literal Event ID/Entity ID phải có đúng kiểu trong objective và được validator INT.10A grounding. Với ID có ngay trong câu hỏi, GetEvent/InspectEvidence chỉ lập kế hoạch khi không cần lọc nguồn, scope hay thời gian trước khi truy xuất. Với lookup bởi Entity ID literal, chặn nếu có hạn chế quyền/scope mà INT.09C không kiểm được trước khi đọc seed.

## Binding, quyền và mức độ đầy đủ

- Mỗi bước hiện hỗ trợ một typed binding. Binding `FOR_EACH` đọc `data.events[].props.record_id` hoặc `data.entities[].props.entity_id` của đúng bước trước đó. Bước chỉ có ID binding sau khi đã nhận bundle có cùng target/environment, đúng loại output và bằng chứng gốc đủ tin cậy. Không chuyển observed IP/account/hostname thành Entity ID. Không hợp nhất Entity khác identity scope.
- Trước GetEvent, InspectEvidence hoặc CorrelateEvent từ binding, kiểm tra đầy đủ `seed_filter` trên Event đã đọc, gồm nguồn, scope, loại, giá trị quan sát và thời gian nếu được yêu cầu. Dữ liệu thiếu để xác minh phải được ghi nhận là incomplete. Nguồn hoặc scope ngoài quyền không được đọc tiếp. Với ExpandEntity từ binding, kiểm authority và provenance của identity scope rồi ràng buộc Event filter theo scope đó. Nếu có thêm scope tĩnh, cả hai phải tương thích; không mở rộng truy vấn để giải quyết xung đột.
- FindEvents và AggregateEvents có thể áp dụng một nguồn/scope tường minh hoặc các tập được cấp quyền trong một EventFilter. Các điều kiện khác chiều lấy giao. Nhiều giá trị trong cùng một chiều lấy hợp, nên Event khớp nhiều scope chỉ được đếm một lần. FindEntities duyệt từng scope phù hợp với loại Entity và vẫn cần toàn quyền nguồn vì lookup hiện không có tham số source.
- EC.01/EC.02 chỉ chứng minh ứng viên cùng sensor scope. EC.03-O cần cùng host và account-observation scope. Planner chặn correlation khi có source restriction hoặc relationship role vì CorrelateEvent thiếu các bộ lọc tương ứng. Khoảng thời gian của objective giới hạn tập seed. Rule áp điều kiện thời gian của nó lên candidate. INT.10C phải xác minh hai đầu theo scope của rule, phạm vi đã cấp và environment trước khi tiêu thụ match. Quan sát không chứng minh quan hệ nhân quả hoặc đồng nhất chủ thể.
- Giữ provenance, bounds thời gian inclusive và các nhóm độc lập. Không gộp COUNT/GROUPED_COUNTS từ nhiều binding Entity có thể cùng trỏ tới một Event. Phần đọc Event/Entity có thể xem lại cùng ID khi phân trang; chỉ khử trùng lặp theo ID đã xác minh cho mục tiêu danh sách.

## Ngân sách và giao thức executor

Mặc định có 8 objective, 50 kết quả mỗi trang, 100 lần gọi tool cho toàn kế hoạch, 50 seed ID duy nhất mỗi bước và 0 lần gọi LLM. Aggregate dùng giới hạn INT.09B hiện tại là 1.000 Event. Kích thước trang của EXISTS là 1. Planner chặn khi số request trực tiếp hoặc số phân vùng tối thiểu vượt ngân sách. INT.10C phải kiểm tra ngân sách trước mỗi lần gọi thực tế, kể cả trang tiếp theo và mỗi lần mở rộng seed.

INT.10C tạo typed request từ tham số nêu trên, dùng `EvidenceRetrievalService.retrieve(request)` trên reader đã pin đúng environment/target, rồi đối chiếu lại bundle và binding. Plan không mang địa chỉ nơi lưu trữ. Pagination chỉ dùng `next_offset` do bundle trả về trên target ổn định. Candidate thiếu dữ liệu, lỗi storage, giới hạn bundle, trang chưa đọc hết và hết ngân sách đều là incomplete. Đầu ra một phần không đủ để khẳng định phủ định. Khi số seed vượt cap, báo incomplete và tránh diễn giải các seed chưa đọc. Không lấy tổng số dòng trang thay cho exact aggregation.

## Giới hạn nghiệp vụ

U36 yêu cầu xét riêng Audit `USER_ACCT` ở phía ứng viên EC.03-O. `QueryResult` hiện giữ chi tiết này trong goal, còn rule và `CorrelateEvent` chỉ có seed ID và rule ID. Planner biểu diễn đúng phần typed của objective và cho ra bước EC.03-O. Verifier ghi riêng U36 là thiếu bao phủ nghiệp vụ. Chưa có typed selector cho candidate subtype, và planner không đọc goal để tự sinh bộ lọc.
