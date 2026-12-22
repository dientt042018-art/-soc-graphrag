# INT.11G — GraphRAG Workspace

Tại `/graphrag`, chọn Query hoặc Investigation, nhập câu hỏi và chọn đồng ý Cloud cho lượt hiện tại nếu môi trường cho phép. Advanced Filters mặc định thu gọn. Các bộ lọc đang áp dụng được giữ riêng với nội dung câu hỏi.

## API

| Endpoint | Contract |
| --- | --- |
| `GET /api/v1/graphrag/context` | Trả các environment của target đã xác minh, nguồn đang hoạt động, verified scope theo từng nguồn, mode, tên/model provider và hai cờ cấu hình provider/Cloud |
| `POST /api/v1/graphrag/query` | Nhận `question`, `mode`, `environment_id`, `source_ids` tùy chọn, `scope`, `time` gồm inclusive `start_ms/end_ms` và `cloud_approved` |

API giữ biên đọc loopback và cùng origin, chọn target từ runtime và kiểm tra nguồn/scope bằng catalog phía server. Nguồn ngoài catalog hoặc scope ngoài các nguồn được chọn trả 403 trước provider. Môi trường được chọn tự động khi catalog chỉ có một lựa chọn. ContextCatalog tiếp tục chọn nguồn hoặc scope duy nhất khi có đủ căn cứ. Một số operation INT.10 chỉ biểu diễn được một scope hoặc một nguồn. Khi các scope được cấp quyền không biểu diễn được bằng operation, kết quả có thể bị chặn và giao diện hướng dẫn người dùng thu hẹp phạm vi. Không có bước gọi LLM riêng để chọn scope.

Response `soc.graphrag.workspace.v2` tách trạng thái pipeline, interpretation, retrieval và generation. Evidence List giữ tuple `stage, kind, key` để nối citation. Evidence Graph chỉ chứa Event, Entity và cạnh vật lý có trong tập bằng chứng của lượt này. Khi mở Inspector, dữ liệu runtime được đối chiếu với source, payload digest và projection fingerprint của Event ở stage được trích dẫn. Inspector chỉ tải raw theo ordinal người dùng yêu cầu.

Query chỉ chạy các mục tiêu truy xuất bằng chứng trực tiếp. Chọn Investigation để cho phép Playbook chạy khi có đối tượng phù hợp. Workspace giữ chế độ đã chọn trong suốt lượt xử lý.

## Windows PowerShell

Chạy Main API trong terminal từ gốc repo. Đặt hai đường dẫn đúng với replay plan và dataset đã pin của target hiện tại. Không cấu hình biến này cho target không dùng replay plan.

```powershell
Set-Location D:\soc-graphrag
$env:SOC_GRAPHRAG_REPLAY_PLAN = 'resources/source_registry/development-ds02-scopes.json'
$env:SOC_GRAPHRAG_REPLAY_DATASET = 'D:\SOC-Datasets\russellmitchell_development'
.\backend\.venv\Scripts\soc-graphrag-api.exe
```

Khởi động riêng [Explorer API INT.09E](int09e_graph_explorer.md#khởi-chạy) cho Evidence Inspector, sau đó chạy frontend.

```powershell
Set-Location D:\soc-graphrag\frontend
npm.cmd ci
npm.cmd run dev
```

Mở [GraphRAG Workspace](http://127.0.0.1:5173/graphrag). Khi được phê duyệt gửi câu hỏi và bằng chứng đã giảm trường lên Gemini, đặt `$env:SOC_GRAPHRAG_ALLOW_CLOUD = 'true'` trong terminal Main API rồi khởi động lại. API key phải có sẵn trong môi trường Backend theo cấu hình LLM hiện có. Dùng Query và chọn một sensor scope đã duyệt để thử câu “Có bao nhiêu cảnh báo trong phạm vi đã chọn?”. Chỉ chọn ô đồng ý Cloud cho lượt đã được duyệt.

Pipeline dùng client Gemini, kiểm tra đầu vào và giới hạn tối đa hai lượt gọi hiện có của INT.10F. Không có lịch sử hội thoại lâu dài. Khi Cloud tắt, Context vẫn dùng được và thao tác hỏi sẽ bị chặn.
