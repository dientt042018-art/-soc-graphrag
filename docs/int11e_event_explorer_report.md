# INT.11E — Event Explorer & Evidence Inspector

Trang `/events` tìm kiếm các Event đã lập graph trong môi trường được pin khi khởi chạy Explorer. Bộ lọc mặc định xem mọi thời điểm. Truy vấn IP hoặc tài khoản quan sát yêu cầu source hoặc verified scope. Bảng dùng thuộc tính sẵn có trong từng trang và mở Drawer Evidence Inspector khi người dùng chọn Event.

## Contract và phạm vi truy cập

| Endpoint hoặc operation | Contract đã sử dụng |
| --- | --- |
| `GET /api/explorer/context` | Kiểm tra reader và target trước khi trả `environment_id`, `environment_name`, `target_id`, danh sách `sources` trong môi trường, `scopes` từ replay plan và `event_types` từ schema |
| `POST /api/explorer` · `FindEvents` | Gửi `filters`, `limit` 10/25/50 và `offset`. UI dùng `metadata.next_offset` của Backend để đi tiếp, giữ lịch sử offset để quay lại và không suy đoán tổng số kết quả |
| `GetEvent` | Gửi `record_id`. Dùng `data.events`, `data.entities`, `data.relationships` và `provenance` cho chi tiết |
| `InspectEvidence` | Gửi `record_id` để lấy `normalized.payload_json`, trạng thái validation, references và traceability. Chỉ gửi `raw_ordinal` sau thao tác tải raw của người dùng. Raw Base64 phải khớp reference được chọn và được hiển thị dưới dạng văn bản nếu UTF-8 hợp lệ |

Các operation tiếp tục trả Evidence Bundle `evidence-bundle-1.0.0`. UI phân biệt `FOUND`, `EMPTY`, `PARTIAL`, `UNAVAILABLE` và `ERROR`. Chỉ kết quả `InspectEvidence` có traceability tương ứng mới hiển thị `VERIFIED`. Đường truy vết đã xác minh có phạm vi một Event và các archive reference của Event. Định danh quan sát được giữ cùng scope và ngữ nghĩa Backend trả về.

Proxy Vite dành riêng cho `/api/explorer` và `/api/explorer/context`, kiểm tra peer loopback, Host, Origin và Fetch Metadata trước khi chuyển tiếp tới loopback Explorer. Các kiểm tra tương ứng trong FastAPI vẫn hoạt động. Main API tiếp tục nhận các route `/api` khác, gồm Dashboard. Proxy Explorer chỉ bật cho Vite dev server.

## File bàn giao

- `backend/src/soc_graphrag/api/graph_explorer.py` và `backend/tests/test_int09e_graph_explorer.py`
- `frontend/vite.config.ts`, `frontend/src/shared/api/client.ts` và `frontend/src/shared/api/explorer.api.ts`
- `frontend/src/features/events/` gồm `EventsPage.tsx`, `events.api.ts`, `events.types.ts`, `events.css`, `components/EventFilters.tsx` và `components/EventTable.tsx`
- `frontend/src/shared/components/evidence/` gồm `EvidenceInspector.tsx`, `EventOverview.tsx`, `EntityRelationshipPanel.tsx`, `NormalizedEventPanel.tsx`, `RawLogPanel.tsx`, `ProvenancePanel.tsx` và `evidence.css`

## Kiểm chứng

| Hạng mục | Kết quả |
| --- | --- |
| Explorer launcher và dữ liệu runtime | Context trả 1 môi trường, 20 nguồn trong Source Registry, 24 verified scope và 8 loại sự kiện. API kiểm chứng cả 8 loại, inclusive time range và IP/tài khoản quan sát theo source và scope |
| Evidence runtime | Digest của raw bytes giải mã khớp reference. Request không có ordinal trả metadata và normalized JSON. Ordinal không tồn tại trả `UNAVAILABLE`. Scope sai và truy vấn IP thiếu scope/source bị từ chối |
| Chrome desktop | PASS. Kiểm tra offset trang, đổi kích thước trang, bộ lọc nguồn/loại/ngày/IP/tài khoản/scope, Drawer SSH/HTTP/DNS, bảng Entity và Relationship, sao chép đúng JSON chuẩn hóa, tải raw theo yêu cầu, provenance `VERIFIED`, chế độ tối/sáng và sidebar mở/thu gọn |
| Trạng thái lỗi | Kết quả rỗng kiểm tra với query thật. Lỗi HTTP 503 được mô phỏng trên trình duyệt và hiển thị riêng. Proxy từ chối Origin không hợp lệ và Fetch Metadata cross-site |
| Raw log mở rộng | Chrome với HTTP mock xác nhận chọn ordinal 1 chưa gửi request raw. Nút tải gửi đúng ordinal và dữ liệu nhị phân không đi vào khung văn bản |
| Tương thích | Dashboard summary và static Graph Explorer INT.09E tiếp tục phục vụ. Digest nội dung Neo4j và SHA-256 file SQLite khớp trước/sau |
| Regression tập trung | **67 backend test PASS**, gồm INT.09C/D/E và Dashboard. **5/5 test JavaScript INT.09E PASS** |
| Kiểm tra mã và build | TypeScript, ESLint, Ruff, `git diff --check` và production build PASS. Vite vẫn cảnh báo chunk JavaScript lớn hơn 500 kB |

Kiểm tra chạy với Explorer launcher thật. Main API thử nghiệm phục vụ route đọc qua Uvicorn mà không khởi động producer. Đường truy xuất production, CORS khác origin, trình duyệt ngoài Chrome và Dataset có raw nhị phân hoặc nhiều reference trên một Event không thuộc lượt kiểm tra live. Số scope/nguồn là số đo của runtime hiện tại. Số nguồn đăng ký có thể lớn hơn số nguồn có Event đã lập graph.

## Khởi chạy Windows PowerShell

Terminal Main API từ repository.

```powershell
Set-Location D:\soc-graphrag
.\backend\.venv\Scripts\soc-graphrag-api.exe
```

Terminal Explorer API với target đã được kiểm chứng của workspace. Dùng bộ pin do quản trị viên xác nhận nếu chạy target khác.

```powershell
Set-Location D:\soc-graphrag
& .\backend\.venv\Scripts\python.exe -B scripts/run-graph-explorer.py `
  --port 8010 `
  --expect-database data/metadata/soc-graphrag.sqlite3 `
  --database-id D3476FF96A48F1AA899E368362DEEEBFAB68D9564D41DF714E5EB9924034ADC1 `
  --target-id 60a50675-09bb-453e-9d62-1025f7c16aff `
  --policy-sha256 e44339243b16d178f3dea9f6ebf74d3183cb6e1d99000870599e263a19f528c4 `
  --replay-plan resources/source_registry/development-ds02-scopes.json `
  --replay-dataset D:/SOC-Datasets/russellmitchell_development
```

Terminal frontend. Nếu đổi `--port` của Explorer, đặt `SOC_EXPLORER_PORT` tương ứng khi khởi động Vite.

```powershell
Set-Location D:\soc-graphrag\frontend
npm.cmd ci
npm.cmd run dev
```

Mở [Event Explorer](http://127.0.0.1:5173/events). Nếu cổng 5173 đang bận, chạy `npm.cmd run dev -- --port 5174` và mở [Event Explorer trên cổng 5174](http://127.0.0.1:5174/events).
