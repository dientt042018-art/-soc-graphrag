# QA.03F — Query Understanding Prompt và Semantic Catalog

## Đầu vào và thay đổi

`QueryUnderstandingService` gọi một lần với `SYSTEM`, JSON payload và structured response schema. Payload chứa câu hỏi, mode, cờ lựa chọn/phạm vi, capabilities và catalog. Các ID runtime và bằng chứng vận hành nằm ngoài payload này. Gemini nhận prompt qua `system_instruction`, payload qua `input` và schema qua `response_format`.

- `graphrag/prompts.py` bỏ các ví dụ JSON dùng output `COUNT` và phần ví dụ dài. Prompt hướng dẫn role theo từng subject, bộ lọc AND, truy vấn tương quan từ seed có thể tìm kiếm, một Objective cho từng metric và `AGGREGATION` với `group_by`, `order`, `limit`. Ví dụ giữ lại là một fragment tổng hợp độc lập. Chỉ dẫn ID ngắn phản ánh pattern được validator áp dụng tại backend.
- `kg_semantic_catalog.json` giữ các subtype, lớp OCSF, Entity, vai trò, status và quy tắc tương quan. Bổ sung 11 thuộc tính đã đối chiếu với graph mapping và tách tập filterable khỏi tập group/distinct và numeric metrics. `total_bytes`, `total_packets` và `response_bytes` dùng được cho metric số, không phải property filter. `severity_id` sử dụng enum OCSF; mức High chính xác là 4.
- Test Query Understanding kiểm tra catalog khớp tập thuộc tính, subtype và role của runtime. Các test prompt cũ được cập nhật theo cách diễn đạt mới; kiểm tra scope, tính độc lập và việc tránh lộ nội dung corpus vẫn được giữ.

## Kích thước

Đo trên cùng 50 câu, giữ nguyên câu hỏi và context. Tổng là system prompt + JSON payload UTF-8 + JSON Schema tuần tự hóa gọn, tính trung bình trên mỗi lượt. Số liệu không bao gồm lớp bao HTTP.

| Hạng mục | Trước | Sau |
| --- | ---: | ---: |
| System prompt, ký tự | 2.913 | 2.390 |
| Payload, ký tự trung bình | 5.645,24 | 5.985,24 |
| Structured schema, ký tự | 6.468 | 6.468 |
| Tổng ký tự trung bình | 15.026,24 | 14.843,24 |
| Tổng byte UTF-8 trung bình | 15.060,94 | 14.877,94 |
| Ước tính thô theo 4 ký tự/token | 3.757 | 3.711 |

Tổng giảm 183 ký tự/lượt, khoảng 1,2%. Payload tăng do các thuộc tính mới; phần giảm nằm ở system prompt. Ước tính thô không phải token Gemini. Hai lượt hoàn tất trên prompt cuối báo **1.957** token vào cho top N và **1.965** cho U07. Không đo token provider cho prompt cũ.

## Kiểm chứng offline

- 50/50 oracle đúng contract Planner; 42 READY và 8 BLOCKED theo kỳ vọng. U36 vẫn có giới hạn về điều kiện subtype phía đích của correlation.
- Verifier nghiệp vụ ghi nhận 22 PASS, 28 PENDING_REVIEW, 0 ca chấm FAIL. Kết luận tổng thể của verifier là FAIL do chưa hoàn tất review. Oracle và ledger không được sửa.
- Hồi quy INT.09, INT.10A–C và QA.03B–E đạt 516 PASS. Sau thay đổi cuối về ID, 6 test prompt/catalog chạy lại đều PASS. Ruff và `git diff --check` đạt.

## Gemini thực tế

| Phạm vi | Kết quả quan sát |
| --- | --- |
| Smoke bộ đã duyệt | Dừng ở U04 với API_FAILURE. Lượt chẩn đoán riêng U04 trả READY và PASS. |
| S01–S07 | PASS ở lượt thử trước hiệu chỉnh ID; Planner READY. Bao phủ đếm Event, đếm IP nguồn phân biệt, nguồn/đích + port, severity High, tên miền truy vấn, GET + 404 và SSH đã chấp nhận theo tài khoản. |
| S08 (ba subtype Linux Audit độc lập) | Hai lượt trả HTTP 503. Chưa có Objective để chấm. |
| S09 (SUM/AVG/MIN/MAX) | Lượt đầu từ chối khả năng này. Khi yêu cầu một Objective cho mỗi metric, Gemini trả bốn Objective nhưng ID của cả bốn vi phạm pattern. Lượt thử sau chỉ dẫn ID ngắn bị HTTP 503; chưa xác minh được kết quả cuối. |
| S10 (top 5 IP nguồn) | Trước hướng dẫn ID ngắn, ID vi phạm pattern. Bản cuối PASS với COUNT Event, group theo ENTITY_VALUE của SOURCE_IP, VALUE_DESC, limit 5; Planner READY. |
| S11 (Alert–Flow) | PASS qua evaluator và Planner ở bản thử trước hiệu chỉnh ID. |
| S12 (DNS NXDOMAIN) | Bản thử đầu từ chối đúng phạm vi nhưng chọn UNSUPPORTED_CAPABILITY thay cho UNSUPPORTED_DATA trong oracle tổng hợp. Lượt sau bị HTTP 503. |
| U07 (tương quan) | Bản cuối Gemini yêu cầu SEED_REQUIRED dù oracle cho phép tìm tập seed. Đây là sai lệch diễn giải trước Planner; Planner giữ trạng thái BLOCKED. |

Các ID vi phạm pattern được xác định bằng lỗi `string_pattern_mismatch` tại `objectives[*].objective_id`. Schema gửi provider vốn loại bỏ `pattern` trong bước chuẩn hóa; kiểm tra Pydantic vẫn chặn output sai. HTTP 503 xảy ra trước khi có Structured Output. Chưa nghiệm thu bộ Gemini live đủ 50 câu; U34, U41 và U50 chưa được đánh giá trong các lượt này.

## Bước tiếp theo

QA.03G cần kiểm chứng end-to-end trên các ca còn thiếu kết quả, đặc biệt nhiều phép thống kê, ba subtype Linux Audit và seed tương quan. QA.04 cần kiểm tra cách trình bày tổng Event, metric, số nhóm và danh sách nhóm đã giới hạn, cùng phạm vi bằng chứng thực sự được truy xuất.
