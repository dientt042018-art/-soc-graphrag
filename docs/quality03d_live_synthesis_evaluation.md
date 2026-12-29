# QUALITY.03D — Minimal Live Synthesis Evaluation

**Giữ deterministic response làm mặc định.** Ba lượt DeepSeek tạo được phân tích có ích trong raw draft, nhưng cả ba đều quay về deterministic sau validation. Restricted bị chặn trước khi gửi vì lộ khả năng đối chiếu identity ngoài quyền truy cập. Panel chưa đạt điều kiện để bật synthesis trên nhánh thử nghiệm.

## Phạm vi và preflight

Đây là đánh giá riêng Response Generation trên frozen projection. Harness giữ checkpoint QUALITY.03C, không gọi QU hay đọc lại Knowledge Graph. Instruction và JSON Schema thực tế khớp artifact QUALITY.03C. Payload được ghi tại HTTP transport trước khi gửi, chỉ ghi request body và không ghi headers. Mỗi ca qua preflight được gọi một lần, không retry.

Payload U15 và H02 giữ bounds đã đăng ký. H01 không có explicit time bounds, nên gửi `time={}`. Không dùng timestamp trong sample để tạo trusted bounds. Các ca được gửi qua kiểm tra source/scope alias, quyền đọc Event, citation, redaction và kiểu dữ liệu được phép. Canonical pair H01 giữ seed/match và rationale. H02 giữ physical path và liên kết của Flow expansion tới scoped Entity. U15 có cờ sampled, riêng H01 và H02 có đầy đủ sample đã chọn theo payload builder.

Restricted đã loại identity value và scope trực tiếp khỏi ineligible endpoint. Ba path vẫn dùng lại cùng alias cho Account có `scope_eligible=false`. Alias dùng lại cho phép ghép các occurrence với cùng identity, nên preflight từ chối cả ca. Không thay đổi payload builder hay đánh giá giả lập ca này như một lượt live. Pagination là negative control deterministic, giữ tổng exact 72 với trang 50 hàng và không gọi model.

## Đối chiếu theo ca

| Ca | Giá trị bổ sung trong raw draft | Kết quả công bố và nguyên nhân |
| --- | --- | --- |
| U15 | Nêu shared IP value qua hai scope riêng, liên hệ thời gian và giới hạn khi đối chiếu nguồn. Câu trả lời đi xa hơn bảng deterministic và có thể dùng để định hướng đối chiếu | **FALLBACK**. Model gắn nhãn `correlation` cho nhận định tương cận thời gian dù chỉ dẫn event citations. Validator đúng với contract yêu cầu canonical pair cho nhãn này. Đoạn nói thiếu request path cũng cần giữ rõ rằng trường này bị bỏ khỏi payload |
| H01 | Diễn giải lý do khớp EC.03-O, vai trò USER_ACCT, thời điểm Audit sau SSH và giới hạn xác minh phiên | **FALLBACK**. Bộ lọc số liệu chặn cụm “hai bản ghi”, vốn chỉ chỉ hai endpoint của một cặp. Đây là false positive đối với mục tiêu giữ authoritative counts. Cùng câu đó còn diễn đạt PID match như bằng chứng thiếu, trong khi rationale đã xác nhận điều kiện khớp PID. Raw PID value không được cung cấp, nhưng rule outcome hỗ trợ việc khớp |
| H02 | Nối alert, scoped IP identity và flow qua SOURCE_IP. Nêu giá trị truy vết và giới hạn về session, actor và nhân quả | **FALLBACK**. Model gắn nhãn `correlation` cho câu mô tả đúng quan hệ vật lý. Validator từ chối vì chỉ có path/Event citations. Phát biểu hữu ích về quan hệ vật lý bị loại cùng toàn bộ draft |
| Restricted | Chưa có raw draft live | Chặn tại preflight vì alias scope-ineligible tiết lộ identity equality. Giữ deterministic |
| Pagination | Không có generation | Negative control hiển thị exact 72 và trang 50, giữ pagination và citations |

Chấm 18 mục trong raw output. **16 mục được evidence hỗ trợ và 2 mục hỗ trợ một phần**. Đây là đánh giá semantic support theo nội dung, độc lập với kết quả validator. U15 và H02 có lỗi phân loại output dù nội dung mục bị loại hữu ích. H01 có false positive về dạng số và vấn đề diễn giải rationale. Từng mục, citation, kết quả validation riêng và lý do chấm được lưu trong claim-level adjudication. Không có claim synthesis nào xuất hiện trong câu trả lời công bố.

## Telemetry thực tế

DeepSeek Flash dùng reasoning high, max output tokens 8.192 và HTTP timeout 90 giây ở cả ba lượt. U15 là lượt đầu tiên và hoàn thành với synthesis JSON Schema hiện hành. Tất cả response provider có status completed. Chi phí là khoảng ước tính của harness, chưa đối chiếu hóa đơn.

| Ca | Input / cached | Output / reasoning | Provider latency | Chi phí ước tính USD |
| --- | ---: | ---: | ---: | ---: |
| U15 | 4.174 / 0 | 3.977 / 3.124 | 29,093 giây | 0,003012–0,006025 |
| H01 | 2.089 / 256 | 4.482 / 3.784 | 29,937 giây | 0,002965–0,005930 |
| H02 | 2.088 / 256 | 2.070 / 1.325 | 15,484 giây | 0,001518–0,003035 |
| Tổng | 8.351 / 512 | 10.529 / 8.233 | 74,514 giây | 0,007495–0,014990 |

Reasoning nằm trong output tokens. Tổng latency chỉ tính các call, không tính nhịp nghỉ. Không gọi thêm provider. Runtime LOC diff bằng 0.

## Quyết định

Các draft bổ sung ý nghĩa quan hệ, thời gian và mức độ xác minh so với câu trả lời deterministic. Giá trị đó chưa đến người dùng trong lần chạy này. Cả ba lượt đều fallback, một fixture không đủ điều kiện gửi, và H01 có điểm diễn giải thiếu chính xác. Khoản chi phí của panel hiện chưa tạo giá trị đầu ra đã công bố. Synthesis vẫn mặc định tắt.

Artifact `data/quality03d-live-synthesis.jsonl` giữ actual wire payload, raw model output, deterministic answer, final answer và telemetry. `data/quality03d-preflight.json` giữ audit trước gửi và negative control. `data/quality03d-claim-adjudication.json` giữ chi tiết 18 mục.
