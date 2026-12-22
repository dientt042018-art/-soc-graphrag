# INT.11D — SOC Dashboard

**Kết quả PASS trong phạm vi đã kiểm chứng.** Dashboard đọc dữ liệu SQLite và Neo4j thật qua một endpoint tổng hợp. Chrome đã hiển thị KPI, ba biểu đồ, bảng cảnh báo và tổng quan graph từ dữ liệu hiện có.

## File bàn giao

```text
backend/
├── src/soc_graphrag/
│   ├── api/dashboard.py
│   └── main.py                         # Đăng ký router và truyền Settings
└── tests/test_dashboard.py
frontend/
├── package.json                        # Recharts 3.11.3, react-is 19.3.1
├── package-lock.json
└── src/features/dashboard/
    ├── DashboardPage.tsx
    ├── dashboard.api.ts
    ├── dashboard.types.ts
    ├── dashboard.css
    └── components/
        ├── DashboardFilters.tsx
        ├── SummaryCards.tsx
        ├── EventTimeline.tsx
        ├── EventTypeChart.tsx
        ├── ProducerChart.tsx
        ├── RecentAlertsTable.tsx
        └── GraphOverview.tsx
docs/int11d_dashboard_report.md
```

`react-is` được pin cùng phiên bản React đã cài theo yêu cầu tương thích của Recharts. [Hướng dẫn cài đặt Recharts](https://recharts.github.io/en-US/guide/installation/)

## API

`GET /api/v1/dashboard/summary?environment_id=<uuid>&start_ms=<epoch_ms>&end_ms=<epoch_ms>`

API yêu cầu kết nối loopback theo cùng biên truy cập với Source Registry. Environment phải tồn tại và đang hoạt động. Bộ lọc frontend dùng `GET /api/v1/environments` và chỉ hiển thị môi trường đang hoạt động.

Hai mốc thời gian đều tùy chọn và bao gồm đầu mút. Khi chọn ngày trên giao diện, mốc đầu và cuối ngày được tính theo múi giờ trình duyệt. Khi thiếu cả hai mốc, KPI trên SQLite bao gồm các sự kiện chưa có timestamp. Nếu đặt ít nhất một mốc, những sự kiện này nằm ngoài bộ lọc. Timeline luôn dùng `event_time` và loại các bản ghi thiếu timestamp.

| Trường response | Kiểu và ý nghĩa |
| --- | --- |
| `environment_id`, `generated_at` | UUID và timestamp ISO 8601 UTC |
| `time_range` | `start_ms`, `end_ms` có thể null, `missing_event_time` đếm bản ghi thiếu giờ trong tập đang xem |
| `summary` | `normalized_events`, `security_alerts`, `data_sources` và `graph_events`. Graph Events là giao của ID đã lưu trong SQLite theo bộ lọc với Event thực sự có trên target. Data Sources đếm source ID phân biệt |
| `event_timeline[]` | Tối đa 60 bucket, khoảng nửa mở `[bucket_start_ms, bucket_end_ms)`, kèm `total_events` và `security_alerts` |
| `event_types[]`, `producer_distribution[]` | Nhóm theo metadata từ Mapping Registry sau khi đối chiếu đầy đủ mapping reference đã lưu. Reference ngoài catalog được nhóm vào `Unknown` |
| `recent_alerts[]` | Tối đa 10 Detection Finding. Gồm ID, giờ sự kiện, signature, severity, tên nguồn từ Source Registry và IP quan sát được. Giá trị thiếu trả null |
| `graph_overview` | `target_id`, `events`, `entities` và `relationships` của toàn môi trường trên graph target đã xác minh. Có thể null. Các cạnh chỉ đếm role thuộc schema v2.1 giữa Event và Entity cùng môi trường |
| `diagnostics[]` | Mã cho dữ liệu một phần. Số liệu graph là null khi target không khả dụng, không xác định duy nhất hoặc còn đồng bộ chưa xác nhận |

Target graph được xác định từ binding trong SQLite và được kiểm tra theo database ID, catalog v2.1, generation, owner và policy marker trong Neo4j. Endpoint chỉ chạy SQLite `read_only()` và transaction Neo4j `execute_read()`. Mã lỗi HTTP là 403 cho kết nối hoặc môi trường không được phép, 404 cho môi trường không tồn tại, 422 cho tham số không hợp lệ và 503 khi SQLite không đọc được.

## Kiểm chứng

| Hạng mục | Kết quả |
| --- | --- |
| SQLite runtime | **PASS**. 266 normalized events, 9 cảnh báo, 17 nguồn khác nhau. 20 bucket bao phủ đúng từng sự kiện có timestamp. Bộ lọc một mốc thời gian đã đối chiếu với dữ liệu gốc |
| Neo4j runtime | **PASS**. KPI khớp giao tập ID thật. Overview có 266 Event, 66 Entity và 437 Relationship, khớp truy vấn Cypher độc lập |
| Phân nhóm runtime | **PASS**. 8 nhóm sự kiện và 4 producer. Bảng có 9 cảnh báo. API trả danh sách diagnostic rỗng |
| Bảo toàn dữ liệu | **PASS**. SHA-256 file SQLite chính khớp trước và sau đối chiếu. Neo4j chỉ được truy vấn qua transaction đọc |
| Chrome desktop 1440 × 1000 | **PASS**. Kiểm tra KPI và bảng với API thật, ba biểu đồ, danh sách môi trường, bộ lọc một ngày và theme sáng/tối. Dữ liệu runtime có một môi trường hoạt động |
| Chrome với HTTP mock | **PASS**. Refresh, loading, error, empty, partial và dấu gạch ngang cho KPI graph thiếu dữ liệu |
| Backend regression tập trung | **101 PASS**, gồm Dashboard, Health, Source Registry Service và Acquisition Gateway. Kiểm tra cả môi trường khác, truy cập ngoài scope loopback, timestamp lịch sử, dữ liệu rỗng và Neo4j lỗi |
| TypeScript, ESLint, Ruff, Git diff whitespace | **PASS** |
| Production build | **PASS**. Vite cảnh báo chunk chính 1.482,20 kB, 456,34 kB sau gzip |
| Graph Explorer INT.09E | **5/5 PASS**. Mã nguồn, tài sản và test hiện có khớp Git HEAD |

Kiểm thử trình duyệt dùng Vite và FastAPI localhost qua cổng thử nghiệm riêng, cùng SQLite và Neo4j runtime. FastAPI thử nghiệm nạp infrastructure ở chế độ phục vụ route đọc. Khởi động producer trong lifespan không thuộc lượt kiểm thử này. Toàn bộ regression GraphRAG chưa được chạy. Phép đối chiếu SQLite và Neo4j dùng các snapshot đọc riêng, nên kết quả có thể thay đổi giữa hai lần refresh khi pipeline đang tiếp nhận sự kiện mới.

## Khởi chạy trên PowerShell

Mở terminal backend với cấu hình runtime đã có trong môi trường cục bộ.

```powershell
Set-Location D:\soc-graphrag
.\backend\.venv\Scripts\soc-graphrag-api.exe
```

Mở terminal frontend.

```powershell
Set-Location D:\soc-graphrag\frontend
npm ci
npm run dev
```

Mở [Dashboard](http://127.0.0.1:5173/dashboard). Nếu Vite đang chạy ở cổng mặc định, có thể dùng `npm run dev -- --port 5174`. Proxy `/api` tiếp tục dùng cấu hình INT.11C.
