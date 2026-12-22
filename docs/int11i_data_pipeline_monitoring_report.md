# INT.11I — Data Pipeline Monitoring

## Giao diện và contract

Route `/pipeline` dùng danh sách môi trường đang hoạt động từ `GET /api/v1/environments` và lấy một bản tổng hợp tại `GET /api/v1/pipeline/summary?environment_id=<UUID4>`. API chấp nhận kết nối loopback cùng origin và đặt `Cache-Control: no-store`.

| Trường | Nội dung |
| --- | --- |
| `environment_id`, `generated_at` | ID môi trường đã xác minh và thời điểm API hoàn thành bản tổng hợp, UTC. |
| `summary` | `raw_records`, `normalized_events`, `graph_events`, `quarantined_records`. Giá trị `null` biểu thị thiếu số liệu. |
| `stages[]` | Các bước từ Data Sources đến Knowledge Graph, với ID, trạng thái, số đếm và mã chẩn đoán khi có. Số đếm ở bước chuẩn hóa lấy từ trạng thái `COMPLETED`, gồm cả `HOLD`. |
| `services[]` | Trạng thái toàn hệ thống của Gateway, Kafka, Processing Worker, SQLite và Neo4j. Trạng thái gồm `HEALTHY`, `DEGRADED`, `UNAVAILABLE`, `UNKNOWN`. |
| `source_statistics[]` | ID, tên và bốn số đếm của nguồn đã đăng ký trong môi trường. Hai nguồn trùng tên vẫn có hai hàng riêng. |
| `recent_errors[]` | Tối đa 20 mục, mới nhất trước, gồm thời điểm, source ID, công đoạn, mã cố định và record reference. |
| `diagnostics[]` | Mã giải thích số liệu hoặc lịch sử chưa đọc được. |

API trả 404 với môi trường không tồn tại, 403 với môi trường đã vô hiệu hóa hoặc kết nối ngoài ranh giới truy cập, và 503 nếu kho Source Registry không khả dụng để xác minh môi trường. Nếu đã xác minh được môi trường và chỉ một phần truy vấn thất bại, API giữ các số liệu đọc được.

## Nguồn số liệu

| KPI | Cách tính |
| --- | --- |
| Raw Records | Đếm hàng đã lưu trong `raw_records`, theo môi trường và source ID. SQLite dùng index client của archive sau khi tìm các client thuộc môi trường. |
| Normalized Events | Đếm hàng đã commit trong `normalized_events` bằng index môi trường/nguồn. |
| Graph Events | Đếm Event v2.1 hiện diện trong Neo4j theo môi trường và source ID sau khi xác minh target, catalog và ownership marker. Neo4j trả các nhóm tổng hợp, không tải Event, Entity hoặc relationship về API. Catalog hiện không có index riêng trên environment cho toàn bộ Event, nên chi phí lọc Event có thể tăng khi graph lớn hơn. |
| Quarantined Records | Đếm hàng quarantine liên kết được với raw record gốc đã lưu. Hàng được quy về nguồn của bản ghi gốc. Các mục không có liên kết tin cậy không thể quy về môi trường hay nguồn. |

Bảng lỗi hiển thị trạng thái chuẩn hóa `FAILED`, `RETRY_WAIT`, `HOLD`, lỗi ở mức graph sync item, và quarantine có raw reference thuộc môi trường. SQLite chỉ giữ trạng thái chuẩn hóa hiện tại và trạng thái của từng graph sync item. API sử dụng mã an toàn theo trạng thái thay cho chuỗi lỗi nội bộ. Gateway và Kafka chưa có lịch sử lỗi lưu trữ để API đọc. Processing Worker hiển thị Unknown vì chưa có heartbeat. Gateway dùng trạng thái admission của coordinator. Kafka dùng probe metadata raw topic đang có. Neo4j dùng cùng probe kết nối như Health API. SQLite được kiểm tra qua kết nối chỉ đọc; API không gọi phép kiểm tra readiness có khả năng tạo file hoặc bật WAL.

Simulator chỉ cung cấp thống kê replay và HTTP/Kafka acceptance của chính lần chạy. Monitoring đọc dữ liệu của SOC GraphRAG. Các phép đếm SQLite và Neo4j là những lần đọc riêng và có thể phản ánh hai thời điểm khác nhau khi pipeline đang ghi đồng thời.

## File triển khai

- `backend/src/soc_graphrag/api/pipeline.py` — endpoint, mô hình phản hồi và các truy vấn giám sát.
- `backend/src/soc_graphrag/api/acquisition_runtime.py` — tái sử dụng riêng trạng thái admission và probe metadata đã có.
- `backend/src/soc_graphrag/main.py` — đăng ký router.
- `backend/tests/test_int11i_pipeline.py` — kiểm thử với SQLite tạm và probe dịch vụ có kiểm soát.
- `frontend/src/features/data-pipeline/DataPipelinePage.tsx` — thay placeholder bằng màn hình giám sát.
- `frontend/src/features/data-pipeline/pipeline.api.ts`, `pipeline.types.ts`, `pipeline.css` — HTTP client, kiểu dữ liệu và bố cục.

Trang tải ngay, đặt lịch 10 giây sau khi request trước kết thúc, dừng khi tab ẩn hoặc rời route và hủy request cũ khi đổi môi trường. Lỗi cập nhật giữ bản kết quả gần nhất của môi trường hiện tại và đánh dấu dữ liệu có thể đã cũ.

## Kết quả kiểm chứng

- Backend: **130 PASS** trên 7 bộ test gồm monitoring, Dashboard, Source Registry, Acquisition Gateway, Acquisition Service, Health và Kafka. Bao gồm kiểm tra index SQL, scope, trường hợp rỗng, dữ liệu từng phần, probe dịch vụ lỗi qua fixture, phân biệt `COMPLETED` với số normalized event đã lưu, giới hạn 20 và tính bất biến file SQLite tạm.
- Development chỉ đọc: **266 Raw Records**, **266 Normalized Events**, **266 Graph Events** và **0 quarantine có liên kết** trên **20 nguồn**. Khớp truy vấn SQLite và Cypher độc lập. Có 266 bản ghi ở trạng thái chuẩn hóa `COMPLETED` và 0 mục lỗi trong phản hồi. Gateway kiểm tra bằng HTTP health của tiến trình hiện có. Kafka và Neo4j dùng probe thật. Worker hiển thị Unknown.
- Năm request Development trên localhost ở lượt cuối mất **67,7 / 36,2 / 35,7 / 36,0 / 34,4 ms** theo thứ tự. SHA-256 của file SQLite giữ nguyên trước và sau lượt đọc. Chưa đo tải lớn.
- Chrome headless trên bản production build hiển thị đúng bốn KPI Development. Đạt **12/12** cấu hình giao diện ở 1024×768, 1366×768 và 1920×1080, với Dark/Light và sidebar mở/thu gọn. Cả 12 cấu hình đều không cuộn ngang toàn trang.
- Trình duyệt ghi nhận lượt poll đầu cách request trước **10.061 ms**. Các ca lỗi 503, request chậm, môi trường thứ hai và sự kiện tab ẩn dùng fixture trong trình duyệt. Đã kiểm chứng giữ số liệu khi báo stale, tự phục hồi, dừng khi ẩn/rời route, tự tải khi hiện lại và hủy request cũ mà không chồng request khi đổi môi trường.
- Ruff, `git diff --check`, TypeScript, ESLint và production build đạt. Vite báo cảnh báo kích thước bundle.

## Khởi chạy trên Windows PowerShell

Trong hai cửa sổ PowerShell, dùng các cổng chưa có tiến trình chiếm dụng. Nếu môi trường demo đã chạy, chỉ cần nạp mã mới theo quy trình hiện có.

```powershell
Set-Location D:\soc-graphrag
uv run --project backend --locked --no-python-downloads soc-graphrag-api
```

```powershell
Set-Location D:\soc-graphrag\frontend
npm run dev
```

Mở [Data Pipeline](http://127.0.0.1:5173/pipeline). Trang tự chọn môi trường đang hoạt động đầu tiên và giữ số đếm đã đọc gần nhất nếu một lần cập nhật thất bại.
