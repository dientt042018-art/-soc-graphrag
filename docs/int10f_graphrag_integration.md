# INT.10F – Pipeline GraphRAG

`GraphRAGService.run(GraphRAGRequest)` resolve context, tạo `QueryRequest`, gọi `InvestigationOrchestrator` rồi chuyển kết quả sang `ResponseService`. QUERY giữ hành vi truy xuất của INT.10A–C. INVESTIGATION dùng Playbook và assessment từ INT.10D. INT.10E diễn giải kết quả và giữ số liệu chính thức ở backend.

`GraphRAGResult` giữ request, `TrustedContext`, `ReasoningResult`, `ResponseResult`, diagnostics và metrics. Query Understanding, plan, coverage, assessment và provenance vẫn nằm trong các model bàn giao ban đầu. Mỗi citation được đối chiếu lại với evidence store theo số stage và key trước khi trả câu trả lời. JSON do CLI xuất chứa metadata và pointer trích dẫn. Dữ liệu evidence để resolve pointer được giữ trong `GraphRAGResult` của ứng dụng.

## Context và vòng đời runtime

Runtime dùng Settings và đường dẫn SQLite có sẵn. Nó đọc database ID từ Neo4j, kiểm tra ownership marker và SQLite binding, rồi dựng các lựa chọn metadata bằng Source Registry và replay scope plan đã xác minh. Khi mở reader cho câu hỏi, runtime kiểm tra lại binding và intent chưa xử lý. Mọi phiên Neo4j do context manager đóng, kể cả khi gặp lỗi.

CLI là điểm gọi dành cho operator tin cậy. Các quyền cấp qua tham số CLI, tách khỏi câu hỏi. Context chấp nhận tên environment, tên database hoặc target ID, tên source hoặc alias và tên scope ngắn như `sensor:intranet_server`. Với một environment, một nguồn hoặc một scope đã được cấp duy nhất, service tự chọn giá trị đó. Nếu người dùng không cấp nguồn, service yêu cầu làm rõ. `--all-sources` là lựa chọn tường minh. Với nguồn có scope được biết, cần cấp scope. Những giá trị ngoài allowlist bị chặn trước khi gọi provider.

Mỗi yêu cầu có tối đa hai giai đoạn truy xuất, tám Objective mỗi plan, 100 retrieval tool call và hai lượt gọi Gemini. INT.10A tắt repair và adapter hiện có tắt retry. `--live` và `--allow-cloud-data` cần được bật cùng nhau. Câu hỏi có mẫu credential, URL hoặc ID nội bộ bị giữ lại trước cả INT.10A. Prompt INT.10E dùng bản chiếu giới hạn trường. Bộ nhận diện mẫu không thể nhận biết mọi bí mật trong văn bản tự do, nên operator chỉ bật live cho câu hỏi và dữ liệu đã được duyệt.

## PowerShell

Chạy từ project root bằng venv hiện có. Các lệnh Development sử dụng replay plan và dataset đã pin khi xây dựng graph.

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
$dev = @('--replay-plan', '.\resources\source_registry\development-ds02-scopes.json',
         '--replay-dataset', 'D:\SOC-Datasets\russellmitchell_development')

& $py -B scripts/run-graphrag.py --list-context @dev

& $py -B scripts/run-graphrag.py @dev --live --allow-cloud-data `
  --environment 'SOC Development' --mode QUERY `
  --allow-source 'ds02-apache_access-intranet_server' --allow-scope 'host:intranet_server' `
  --question 'Liệt kê các hoạt động truy cập web của IP 172.19.131.174.'

& $py -B scripts/verify-int10f-graphrag.py
& $py -B scripts/verify-int10f-graphrag.py --runtime @dev
& $py -B scripts/verify-int10f-graphrag.py --live --allow-cloud-data @dev
```

Thay `--question` bằng câu tùy chọn hoặc bỏ tham số để nhập tại terminal. `--mode INVESTIGATION` bật điều phối playbook. Dùng `--start-ms` và `--end-ms` cho Unix milliseconds, `--capability` lặp lại để giới hạn phép truy xuất, và `--max-tool-calls` để giảm ngân sách. Với tương quan xuyên nguồn trong một scope, có thể cấp `--all-sources` tường minh nếu được phép. Dùng `--json <đường-dẫn>` để xuất kết quả kiểm tra.

Verifier mặc định dùng fixture. `--runtime` chạy năm case trên Development với hai lượt provider mock khi đủ điều kiện cho mỗi case. `--live` cần API key đã cấu hình và phê duyệt Cloud. Verifier đối chiếu số đếm, tập Event, cặp EC.01, assessment và citation. Khi live, phải đọc riêng văn bản và kiểm tra citation có thực sự hỗ trợ từng phát biểu trước khi nghiệm thu ngữ nghĩa.
