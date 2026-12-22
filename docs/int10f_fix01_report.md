# INT.10F-FIX.01 – INVALID_STRUCTURE khi liệt kê HTTP Request

**Offline và Development với mock đạt. Gemini live BLOCKED do thiếu API key trong môi trường thực thi.** Đã chạy đúng một lệnh live với câu hỏi được chỉ định. CLI dừng ở `GEMINI_NOT_CONFIGURED`, trước khi gửi request. Số lượt gọi Gemini thật là 0.

## Nguyên nhân và mức độ xác minh

`docs/int10f_first_live.json` ghi INT.10A READY, retrieval COMPLETE, hai retrieval tool call và INT.10E INVALID_OUTPUT. Lượt INT.10E cũ dùng 3.557 input token và 837 output token. Báo cáo chỉ giữ `INVALID_STRUCTURE`. Nó thiếu trường lỗi, kết quả parser và nội dung phản hồi provider, nên không thể xác định chính xác hai lượt cũ vướng lỗi JSON, field hay giới hạn nào.

Đường xử lý cũ kiểm tra byte, parse JSON, rồi chạy `GeneratedResponse.model_validate_json(..., strict=True)`. Cả lỗi parse và lỗi Pydantic được quy về `INVALID_STRUCTURE`. Với JSON hợp lệ, đã xác nhận một bất nhất tại ranh giới contract. Schema gửi Gemini khai báo các mảng mà thiếu `maxItems`, trong khi backend giới hạn 16 citation cấp câu trả lời, 12 citation mỗi finding, 8 finding và 4 bước tiếp theo. Schema provider cũng cho phép mọi chuỗi ở trường hypothesis, còn backend chỉ chấp nhận chuỗi rỗng hoặc H01–H04.

Fixture 72 HTTP Event tái hiện phản hồi có 17 mã citation hợp lệ trong context tại chính nhánh `citations` của validator. Backend từ chối vì `TOO_MANY_ITEMS`, giới hạn 16. Trên cùng context bị cắt, phản hồi tuân thủ contract được chấp nhận. Kết quả này chứng minh lỗi contract có thể tạo ra triệu chứng đã báo, và context truncation tự nó không gây `INVALID_STRUCTURE`. Nó chưa chứng minh trường lỗi của hai phản hồi lịch sử.

## Bản sửa

- `models.py` và `prompts.py` dùng chung giới hạn mảng và ràng buộc enum hypothesis ở schema provider. Giới hạn chuỗi tiếp tục được thực thi ở backend và được nhắc rõ trong prompt. HTTP mock dùng SDK Gemini xác nhận `maxItems` xuất hiện trên wire. [Gemini Structured Outputs](https://ai.google.dev/gemini-api/docs/structured-output)
- `validator.py` và `service.py` giữ nguyên điều kiện chấp nhận và mã fallback ngoài. Metadata mới phân biệt JSON, kiểu, field thiếu, giới hạn, citation và lỗi domain. Chẩn đoán lấy tên field cho phép, mã lỗi và giới hạn số. Output gốc, trị trường lỗi, prompt và credential không được ghi.
- `http_activity.py` dựng danh sách từ Event HTTP thuộc objective EVENTS đã xác minh và có provenance. Danh sách hiển thị tối đa 20 dòng với UTC time, method, path cục bộ được lọc và status code. Path có query hoặc fragment được bỏ phần đó trước khi hiển thị. Trường bị lược giữ trống. Citation trỏ về stage và Event tương ứng. Số sự kiện hiển thị dựa trên Event ID riêng biệt trong evidence, có phạm vi và retrieval coverage đi kèm.
- `scripts/run-graphrag.py` hiển thị danh sách HTTP khi sinh thành công hoặc fallback. Dữ liệu HTTP bổ sung nằm ở backend. URL, path, query string và raw log vẫn nằm ngoài payload Gemini.
- `backend/tests/test_int10f_fix01.py` kiểm tra lỗi cấu trúc, chẩn đoán an toàn, context truncation, SDK mock và fallback HTTP.

## Kiểm chứng trước và sau

| Kiểm tra | Kết quả |
| --- | --- |
| Báo cáo live ban đầu | READY và COMPLETE, 2 retrieval tool call, INT.10E fallback `INVALID_STRUCTURE`. |
| Regression INT.09–INT.10F | 492 PASS, gồm đủ 481 ca baseline và 11 ca FIX.01. Ruff và kiểm tra whitespace đạt. |
| F02 Development sau sửa, provider mock | COMPLETE, 2 retrieval tool call, khớp 72 HTTP Event với reference; hiển thị 20 dòng có citation, method, path và status code. Context vẫn bị cắt. SQLite và Neo4j giữ nguyên trạng thái theo đối chiếu trước và sau. |
| Đúng một ca Gemini live sau sửa | BLOCKED ở kiểm tra cấu hình. 0 lượt gọi Gemini. Chưa xác minh chất lượng câu trả lời live hay schema phục vụ bởi API thật. |

## Lệnh PowerShell

Chạy từ project root trong môi trường đã cấu hình `GEMINI_API_KEY` hoặc `SOC_GEMINI_API_KEY`. Lệnh chỉ chạy câu hỏi cần tái kiểm chứng.

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
& $py -B scripts/run-graphrag.py --live --allow-cloud-data `
  --replay-plan .\resources\source_registry\development-ds02-scopes.json `
  --replay-dataset 'D:\SOC-Datasets\russellmitchell_development' `
  --environment 'SOC Development' --mode QUERY `
  --allow-source 'ds02-apache_access-intranet_server' --allow-scope 'host:intranet_server' `
  --question 'Liệt kê các hoạt động truy cập web của IP 172.19.131.174.' `
  --json .\backend\.pytest_cache\int10f-fix01-live.json
```

Đối chiếu `response.status`, `response.generation.validation` nếu có, `response.coverage` và `response.http_activities`.
