# INT.10A — SOC Business Evaluation v2.0

## Kết quả ngày 19/12/2026

**Offline Acceptance: BLOCKED. Live Acceptance: NOT_RUN.** Fixture và CLI đã triển khai. Đối chiếu nguyên văn đạt 50/50 với cả hai tài liệu đã duyệt. Tất cả oracle được thử bằng production validator. Có 46 REPRESENTABLE, 4 CONTRACT_GAP và 0 AMBIGUOUS_SPEC.

| Nhóm | Tổng | Validator chấp nhận | Chấm tự động PASS | Chờ review ngữ nghĩa | Contract gap |
|---|---:|---:|---:|---:|---:|
| UC.01 | 20 | 19 | 6 | 13 | 1 |
| UC.02 | 20 | 17 | 6 | 11 | 3 |
| LIMITS | 10 | 10 | 10 | 0 | 0 |
| Tổng | 50 | 46 | 22 | 24 | 4 |

Chấm oracle offline ghi 0 FAIL, 24 PENDING_REVIEW và 4 NOT_EVALUATED vì contract gap. 46 lượt replay nội bộ dùng mock, 0 lượt gọi Gemini. Mẫu này kiểm tra validator và evaluator; độ chính xác, token usage và latency của Gemini chưa được đo. Kết quả theo từng tiêu chí, use case, loại câu hỏi và mode nằm trong JSON.

## Khoảng trống cần quyết định

| Case | Mục tiêu bị chặn | Bằng chứng |
|---|---|---|
| U15 | Tìm IPAddress đã nhận diện ở nhiều scope rồi lấy Alert và HTTP theo từng Entity ID | SCOPE_REQUIRED. Probe bỏ literal để cô lập guard thời gian trả UNSUPPORTED_CAPABILITY |
| U28 | Tìm Account ait và giữ riêng các host scope | SCOPE_REQUIRED |
| U37 | Tìm Account ait rồi truy xuất SSH có thời gian theo từng Entity ID | SCOPE_REQUIRED. Probe thời gian trả UNSUPPORTED_CAPABILITY |
| U40 | Tìm Account jhall rồi xác minh hoạt động SSH ở nhiều host scope | SCOPE_REQUIRED. Probe thời gian trả UNSUPPORTED_CAPABILITY |

Trong `validator.py:146`, literal IP/account cần source hoặc scope cụ thể. `_apply_context` tại dòng 89 gắn thời gian đã chọn cho mọi objective, còn nhánh ENTITIES tại dòng 148 từ chối thời gian. Probe bỏ literal chỉ cô lập guard thứ hai. Bốn câu giữ nguyên oracle và kỳ vọng nghiệp vụ. Quyết định cần phê duyệt riêng là có mở rộng lookup cho Entity đã nhận diện trong environment được cấp quyền hay không. Nếu mở rộng, cần giữ riêng Entity ID và scope, truyền thời gian cho mục tiêu Event phụ thuộc, và tiếp tục chặn observed-event search thiếu source/scope như U43/U44.

## Hồi quy và trạng thái hệ thống

| Hạng mục | Kết quả |
|---|---|
| Business Evaluation mới | 75/75 pytest PASS |
| INT.10A hiện có | 50/50 pytest PASS |
| Technical Evaluation Q01–Q50 | 50/50 offline replay PASS qua production service và hàm chấm CLI cũ |
| INT.09A–E | 105/105 pytest và 5/5 Node test PASS |
| Ruff check và format | PASS trên ba file Python mới |
| uv lock check offline | PASS, 51 packages đã pin |
| Git whitespace | PASS trên diff tracked và các file bàn giao |
| Full backend suite | NOT_RUN, phạm vi hồi quy của lượt này là INT.09A–E và INT.10A |
| SQLite Development | Hai inventory chỉ đọc khớp nhau. Có 266 raw, 267 receipts, 266 normalized events, 266 projection states và 10 migrations. quick_check OK, 0 lỗi khóa ngoại |
| Neo4j Development | NOT VERIFIED. Audit chỉ đọc trước và sau đều trả ServiceUnavailable tại 127.0.0.1:7687 |

Phạm vi thay đổi gồm evaluator `business_evaluation.py`, CLI `verify-int10a-soc-business.py`, test `test_int10a_business_evaluation.py`, fixture U01–U50 và bốn tài liệu/bằng chứng INT.10A. Không có thay đổi contract, provider, DB, Graph Schema, INT.09, Kafka hay Docker trong lượt này.

Các lệnh PowerShell offline, live smoke và full nằm trong tài liệu triển khai. Full live bị chặn trước khi gọi provider vì còn bốn contract gap. Bộ bàn giao chỉ đóng gói tám file của milestone.
