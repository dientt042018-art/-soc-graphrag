# INT.10E – Sinh câu trả lời có trích dẫn

`ResponseService.generate(reasoning: ReasoningResult) -> ResponseResult` nhận kết quả INT.10D ở cả QUERY và INVESTIGATION. `ResponseService.from_settings(LLMSettings())` dùng Gemini adapter của INT.10A. Service có tối đa một lần sinh phản hồi, không có retry, repair hoặc lượt gọi để chấm câu trả lời.

## Luồng dữ liệu

| Thành phần | Trách nhiệm |
| --- | --- |
| Context Builder | Đối chiếu environment, graph target, stage và tham chiếu. Giữ coverage theo objective, exact count, EXISTS và assessment. Gán E1, E2 theo các citation có dữ liệu phù hợp để gửi đi. |
| Prompt | QUERY trả lời trực tiếp theo objective. INVESTIGATION diễn giải activity, đánh giá và giới hạn đã có. Dữ liệu đầu vào được đóng gói dạng JSON và được xem là dữ liệu không đáng tin cậy về mặt chỉ dẫn. |
| Validator | Kiểm tra JSON, kiểu và kích thước, E-code, hypothesis ID và các trường cấu trúc. Bản JSON của Gemini chỉ chứa diễn giải, findings, trích dẫn và bước tiếp theo. |
| Response Service | Gọi adapter, giữ kết quả chính thức của backend, chuyển tiếp clarification hoặc sinh fallback xác định trước. |

Việc gọi provider dùng câu hỏi của người dùng và danh sách hẹp các trường có kiểu như loại Event, số liệu, timestamp, loại Entity, role và correlation rule. Các định danh đồ thị, URL, request path, query string, nội dung log tự do, raw payload và normalized payload nằm ở backend. Câu hỏi có mẫu credential, URL hoặc ID nội bộ được giữ lại ở backend và dùng fallback. Lớp gọi vẫn chịu trách nhiệm cho quyết định chia sẻ câu hỏi và các trường được chiếu với Cloud. Bộ nhận diện mẫu không thể xác định mọi bí mật trong văn bản tự do.

Giới hạn tính theo UTF-8 của prompt, payload và schema, cùng tối đa 48 mục bằng chứng. Khi thiếu chỗ, giữ số liệu và assessments chính thức ở backend, đánh dấu `CONTEXT_TRUNCATED` hoặc dùng fallback `CONTEXT_BUDGET_EXCEEDED`. Citation ưu tiên evidence hỗ trợ assessment, sau đó đến objective. E-code chỉ hợp lệ trong một response. `Citation.reference` giữ `StageEvidenceRef(stage, kind, key)` để resolve trong kết quả INT.10D ban đầu. Với tham chiếu correlation, hai đầu chỉ hiện bằng E-code nếu chúng cũng có mặt trong payload.

## Kết quả và giới hạn

`soc.response-generation.v1` trả `GENERATED`, `FALLBACK`, `CLARIFICATION` hoặc `BLOCKED`. Coverage, exact count, kết quả EXISTS và assessments chính thức lấy từ backend. Partial retrieval không được đổi số bản ghi đã lấy thành exact count. Lượt truy xuất đầy đủ và rỗng trả thông báo giới hạn trong phạm vi đã kiểm tra. Sai target, tham chiếu hỏng hoặc lỗi integrity ngăn sinh kết luận. Lỗi quota, timeout hoặc output sai contract trả fallback, giữ các kết quả chính thức còn dùng được.

Validator kiểm chứng citation và contract cấu trúc. Độ chính xác ngữ nghĩa của văn bản và độ phù hợp của citation với từng phát biểu cần review riêng. Khi diễn giải trên UI sau này, dùng trường chính thức từ backend cho số liệu và trạng thái.

## Kiểm chứng PowerShell

Tại project root, dùng môi trường hiện có.

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
& $py -B scripts/verify-int10e-response-generation.py
& $py -B scripts/verify-int10e-response-generation.py --live
```

`--live` cần Gemini API key đã cấu hình trong môi trường hoặc `.env`. Lượt này gửi tối đa năm fixture tổng hợp với câu hỏi đếm, liệt kê, căn cứ tương quan, UC.01 có hypothesis và UC.02 không có hypothesis. Không đọc dữ liệu vận hành. Kiểm tra tự động báo `PASS_AUTOMATED` nếu cả năm JSON qua validator, đồng thời để `semantic_review=PENDING_REVIEW`.

Khi review, đối chiếu số đếm 7 với câu trả lời ca count, loại Entity được cung cấp trong ca listing, EC.01 và giới hạn nhân quả trong ca correlation, H01 SUPPORTED theo heuristic trong UC.01, và phần tổng hợp hoạt động không tạo giả thuyết trong UC.02. Đối chiếu citation với từng nhận định trước khi nghiệm thu ngữ nghĩa live.
