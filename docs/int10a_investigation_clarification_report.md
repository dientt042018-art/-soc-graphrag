# INT.10A – Làm rõ nhầm trong INVESTIGATION

Hai báo cáo live cũ đều có sensor scope đã chọn. Lượt chỉ chọn scope ghi `SCOPE_REQUIRED`. Lượt chọn thêm một nguồn ghi `AMBIGUOUS_REQUEST`. Một lượt trước đó với cùng mục tiêu đã đạt READY. Phản hồi gốc của Gemini không có trong báo cáo nên không thể khẳng định quá trình diễn giải nội bộ của model.

## Nguyên nhân đã xác nhận

- Prompt đã gửi cờ `has_scope` và `has_source`, đồng thời giữ scope token và source ID ở backend. Prompt thiếu chỉ dẫn rõ rằng backend sẽ gắn lựa chọn có sẵn và mục tiêu điều tra đã rõ có thể bắt đầu từ một seed để Playbook triển khai tiếp.
- Khi Gemini trả `NEEDS_CLARIFICATION` hợp lệ với danh sách objective rỗng, validator xác nhận cấu trúc rồi trả về ngay. Binding nguồn, scope và thời gian chỉ được áp dụng lên từng objective READY. Service trước đó chuyển nguyên trạng thái làm rõ về người dùng.
- Đã tái hiện cả hai mã và ba biến thể câu hỏi bằng provider mock. Cả năm ca trước sửa bị làm rõ dù đã có authority và mục tiêu cụ thể.

## Bản sửa

`prompts.py` ghi rõ cách dùng lựa chọn được backend cấp và cách bắt đầu INVESTIGATION khi người dùng chưa chỉ định loại Event, Entity hoặc bằng chứng. `validator.py` đổi lời làm rõ cho `AMBIGUOUS_REQUEST` trong INVESTIGATION để hỏi đối tượng hoặc mục tiêu còn thiếu. Kiểm tra authority, grounding, capability và time binding giữ nguyên.

`investigation_seed.py` và `service.py` chỉ phục hồi từ hai mã làm rõ trên khi toàn bộ câu hỏi khớp một dạng điều tra IP đơn giản, có đúng một IP hợp lệ, một mục tiêu duy nhất trong catalog Playbook và một phạm vi hoặc nguồn được chọn có thể thực thi. Seed dùng Event task đầu tiên đã có trong catalog. Seed phải qua validator INT.10A và planner INT.10B như các interpretation khác. Callback vẫn nhận draft gốc của provider. Không phát sinh lượt gọi Gemini bổ sung.

Các câu có đối tượng mơ hồ, nhiều IP, điều kiện thêm, thời gian dạng văn bản chưa giải quyết, scope thuộc environment khác hoặc Event seed chưa xác định tiếp tục dùng đường xử lý thông thường. Fallback này chỉ bao phủ các mẫu IP tiếng Việt/Anh được kiểm thử. Prompt dùng chung cho các chủ đề điều tra khác. Playbook và giới hạn tương quan giữ nguyên.

## Kiểm chứng Development

Cả hai lượt dùng đúng câu hỏi **“Điều tra dấu hiệu dò quét của IP 172.19.131.174.”**, với provider mock và SQLite/Neo4j Development ở chế độ chỉ đọc. Kiểm tra trước và sau xác nhận dữ liệu giữ nguyên.

| Draft mock | Quyền đầu vào | Kết quả |
| --- | --- | --- |
| `SCOPE_REQUIRED` | Cấp toàn bộ nguồn tường minh, sensor scope đã chọn | INT.10A READY, PB.01, 3 Alert và 3 cặp EC.01 khớp đối chiếu, H01 SUPPORTED. |
| `AMBIGUOUS_REQUEST` | Cấp một nguồn Suricata và cùng sensor scope | INT.10A READY, PB.01, 3 Alert đúng nguồn, H01 PARTIALLY_SUPPORTED. EC.01 vẫn bị chặn bởi giới hạn lọc nguồn của tương quan. |

Gemini live `NOT_RUN`, 0 lượt gọi. Regression tập trung INT.09–INT.10F đạt 528 ca, gồm 510 ca baseline và 18 ca mới trong `backend/tests/test_int10a_investigation_clarification.py`. Ruff check, Ruff format và kiểm tra whitespace đạt.

## Lệnh kiểm chứng PowerShell

Chạy từ project root. Lệnh thứ hai dành cho một lượt runtime dùng Gemini trong môi trường đã cấu hình key và được phép gửi dữ liệu lên Cloud.

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
& $py -B -m pytest backend/tests/test_int10a_investigation_clarification.py -q

& $py -B scripts/run-graphrag.py --live --allow-cloud-data `
  --replay-plan .\resources\source_registry\development-ds02-scopes.json `
  --replay-dataset 'D:\SOC-Datasets\russellmitchell_development' `
  --environment 'SOC Development' --mode INVESTIGATION `
  --all-sources --allow-scope 'sensor:intranet_server' `
  --question 'Điều tra dấu hiệu dò quét của IP 172.19.131.174.'
```
