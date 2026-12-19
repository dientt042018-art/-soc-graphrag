# INT.10A-FIX.02 — Scoped Entity Discovery và Event Time

**Tương thích contract: PASS 50/50. Nghiệm thu offline: PASS 50/50. Gemini live: NOT_RUN.**

## Nguyên nhân và bản sửa

Bản nghiệm thu v2.0 ghi bốn CONTRACT_GAP. Guard trong `validator.py::_domain` từng yêu cầu source/scope cụ thể cho mọi literal IP/account, kể cả khi objective dùng FindEntities. `_apply_context` từng gắn khoảng thời gian cho mọi output, trong khi FindEntities chỉ hỗ trợ loại, giá trị và identity scope. Probe trước FIX.02 đã cô lập lỗi thứ hai bằng cách bỏ literal, sau đó nhận `UNSUPPORTED_CAPABILITY` tại guard ENTITIES có thời gian.

FIX.02 dùng lại `soc.query-understanding.v1` cùng FindEntities và ExpandEntity. Tìm Entity đã nhận diện áp kiểu literal tương ứng với Entity type. Nếu context cho phép toàn bộ nguồn và không chọn source, có thể biểu diễn lookup qua những identity scope được cấp quyền của environment và target. Trường hợp source-restricted được từ chối vì FindEntities hiện không lọc theo nguồn. Nếu context chỉ cấp một danh sách scope, ứng dụng phải thực hiện từng lookup theo scope chính xác trong danh sách đó. Readback mô phỏng xác minh đường gọi hiện có giữ đúng ID, loại, identity scope, provenance và môi trường. Hai Entity trùng tên được mở rộng riêng theo ID. Scope sai environment hoặc sai provenance bị từ chối.

Mục tiêu ENTITIES không nhận Event bounds. Validator từ chối các bound khai trực tiếp trên ENTITIES, yêu cầu làm rõ khi có thời gian nhưng chỉ yêu cầu Entity, và gắn các bound đã cấp vào từng mục tiêu truy xuất Event phụ thuộc. Các nhánh dùng timestamp ISO từ câu hỏi phải giữ đủ các mốc đã khai báo. Quan hệ phụ thuộc mang kiểu ENTITIES và được giải quyết bằng Entity ID. Guard truy vấn trực tiếp Event theo observed IP/account tiếp tục yêu cầu source hoặc scope.

## Kết quả nghiệp vụ

| Case | Production validator | Bằng chứng |
|---|---|---|
| U15 | REPRESENTABLE / READY | Tìm IPAddress, Alert và HTTP nhận cùng seed ENTITIES. Hai nhánh Event giữ T1 |
| U28 | REPRESENTABLE / READY | Tìm Account ait theo từng identity scope, không gắn thời gian |
| U37 | REPRESENTABLE / READY | Tìm Account ait, mở rộng SSH theo từng ID và giữ T2 |
| U40 | REPRESENTABLE / READY | Tìm Account jhall, mở rộng SSH theo từng ID và giữ T2 |
| U43, U44 | REPRESENTABLE / NEEDS_CLARIFICATION | Hai ca trả SCOPE_REQUIRED. Các draft cố thực hiện trực tiếp observed Event cũng bị validator chặn |

Đã phát lại toàn bộ 50 oracle bằng service production với client offline. Có 22 case PASS tự động và 28 case PASS sau khi review theo rubric. Tổng cộng 50 PASS, 0 FAIL, 0 PENDING_REVIEW, 0 CONTRACT_GAP và 0 NOT_EVALUATED. Khả năng biểu diễn và kết quả chấm ngữ nghĩa được ghi riêng trong JSON.

| Case đã rà soát | Mục đích được làm rõ trong goal |
|---|---|
| U15 | Đối chiếu thời điểm Alert và HTTP theo từng Entity ID, giữ riêng nguồn ghi nhận và scope để đánh giá căn cứ liên hệ |
| U16 | Kiểm tra HTTP và USER_AUTH độc lập trong cùng host và cửa sổ thời gian, xác định hai nhóm có cùng được quan sát trước khi đánh giá liên hệ |
| U37 | Xem bằng chứng ủng hộ hoặc giới hạn liên hệ SSH giữa các host, giữ riêng host scope, Entity ID và thời gian |
| U40 | Kiểm tra hoạt động SSH có xuất hiện ở nhiều host scope riêng hay không, giữ danh tính trên từng host |

Đã đối chiếu với Business Evaluation Design v2.0 và sửa đúng sáu trường `goal` trong bốn oracle. So sánh cấu trúc fixture xác nhận nguyên văn 50 câu hỏi, bộ lọc, subject, dependency, nghĩa vụ nghiệp vụ, rubric và ngưỡng nghiệm thu giữ nguyên. SHA-256 fixture mới là `2508c5689bdfc6345fe25a668bec6d1c499770b1a0e7634123abb05ba8b997b3`.

Ledger offline lưu bốn verdict mới cùng lý do và digest của diễn giải đã qua validation. Toàn bộ 24 verdict trước vẫn khớp digest sau khi phát lại. Chạy evaluator có ledger cho kết quả PASS. Khi chạy cùng oracle thiếu review tương ứng, kiểm thử vẫn xác nhận trạng thái PENDING_REVIEW. Điểm Gemini chưa được đo.

## Kiểm thử và phạm vi

| Hạng mục | Kết quả |
|---|---|
| INT.10A kỹ thuật, nghiệp vụ và FIX.02 | 139/139 pytest PASS, gồm 50 kỹ thuật, 75 nghiệp vụ, 14 FIX.02 |
| Technical Evaluation Q01–Q50 | 50/50 oracle replay offline PASS qua service và scorer hiện có |
| INT.09A–E | 105/105 pytest, 5/5 Node test PASS |
| Ruff check/format, uv lock check, Git whitespace | PASS |
| Neo4j thật và Gemini | NOT_RUN. Fixture reader mô phỏng kết quả Cypher, các test INT.09 dùng SQLite tạm và graph double |

Không thay đổi schema, dịch vụ hoặc dữ liệu vận hành. INT.10A chỉ biểu diễn mục tiêu. Thực thi theo scope, truy xuất phân trang và orchestration không được triển khai trong FIX.02.

## Kiểm chứng lại bằng PowerShell

```powershell
$py = ".\backend\.venv\Scripts\python.exe"
& $py -B .\scripts\verify-int10a-soc-business.py --offline --review-file .\docs\int10a_fix02_oracle_reviews.json --json offline-fix02.json --compatibility-json compatibility-fix02.json
```

Lượt trên trả mã 0. Chỉ chạy smoke sau khi người vận hành chủ động bật live và cấu hình Gemini trong môi trường hiện có.

```powershell
& $py -B .\scripts\verify-int10a-soc-business.py --live --smoke --reviewer analyst01 --json smoke-fix02.json --markdown smoke-fix02.md
```

Bộ bàn giao FIX.02 gồm các file triển khai trước đó và sáu file cập nhật ở lượt nghiệm thu cuối. Sáu file gồm fixture, kiểm thử review, ledger, báo cáo tương thích, báo cáo Markdown và kết quả kiểm chứng JSON. ZIP giữ đường dẫn tương đối từ project root.
