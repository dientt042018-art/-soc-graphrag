# INT.11H — Data Sources Management

Trang **Data Sources** tại `/sources` dùng Source Registry hiện có. Người dùng có thể chọn Environment, tìm và lọc nguồn, xem chi tiết và binding, đăng ký với Client đang Active, đổi tên hoặc vô hiệu hóa nguồn.

## API

| Endpoint | Contract |
| --- | --- |
| `GET /api/v1/environments` | Danh sách Environment, giữ contract hiện có. |
| `GET /api/v1/environments/{environment_id}/sources` | Danh sách Source trong Environment, giữ contract hiện có. |
| `GET /api/v1/environments/{environment_id}/clients` | Danh sách Client trong Environment. Form chỉ cho chọn Client Active. |
| `GET /api/v1/sources/{source_id}` | Source summary, không chứa cấu hình nội bộ. |
| `POST /api/v1/environments/{environment_id}/sources` | Nhận `name`, `client_id`, `external_source_id` và hai hint tùy chọn `source_type_hint`, `producer_hint`. Trả Source summary với HTTP 201 sau khi tạo Source và Binding trong cùng giao dịch. |
| `PATCH /api/v1/sources/{source_id}` | Chỉ nhận `name`. Trả Source summary đã cập nhật. Câu SQL chỉ cập nhật tên và thời điểm thay đổi. |
| `POST /api/v1/sources/{source_id}/disable` | Nhận JSON `{}`, trả Source summary ở trạng thái Disabled. Lặp lại thao tác giữ nguyên trạng thái và thời điểm đã vô hiệu hóa. |
| `GET /api/v1/sources/{source_id}/bindings` | Trả `binding_id`, `environment_id`, `source_id`, `client_id`, `external_source_id`, `status`, `created_at`, `updated_at`. |

API ghi yêu cầu kết nối loopback, Host loopback hợp lệ, Origin khớp khi có header, fetch-site cùng origin và JSON. Client không tồn tại trả 404. Client thuộc Environment khác hoặc dữ liệu sai trả 422. Client/Environment Disabled hoặc External Source ID trùng trong cùng Client trả 409. Lỗi lưu trữ trả 503. Lỗi validation không lặp lại dữ liệu request. Đây là biên dành cho ứng dụng localhost.

Tên là metadata duy nhất chỉnh sửa được. Các hint dùng khi đăng ký chỉ mô tả nguồn, gồm các producer đã có trong cấu hình Development. Đăng ký không cấp approval hoặc verified scope. Vô hiệu hóa làm Acquisition từ chối log mới và giữ binding, archive, normalized event và dữ liệu graph đã có.

## File thay đổi

```text
backend/
  src/soc_graphrag/api/source_registry.py
  src/soc_graphrag/modules/source_registry/repository.py
  tests/test_int11h_data_sources.py
frontend/
  vite.config.ts
  src/features/data-sources/
    DataSourcesPage.tsx
    data-sources.api.ts
    data-sources.types.ts
    data-sources.css
    components/
      SourceTable.tsx
      SourceFilters.tsx
      SourceForm.tsx
      SourceDetails.tsx
docs/
  int11h_data_sources_report.md
```

- Source Registry API bổ sung đăng ký, đổi tên, vô hiệu hóa và lấy binding. Repository bổ sung cập nhật tên và liệt kê binding theo Source. Các giao dịch và phương thức tạo/vô hiệu hóa được tái sử dụng.
- Frontend thay trang placeholder tại route hiện có bằng các thành phần danh sách, bộ lọc, form và drawer. Vite giữ Host gốc của các route Source Registry để kiểm tra Origin tại API.
- Thêm các file frontend còn thiếu, test API và báo cáo. Không thêm dependency hoặc migration.

## Kiểm thử

| Kiểm tra | Kết quả |
| --- | --- |
| Backend INT.11H và hồi quy Source Registry, Acquisition, INT.11G | 125 PASS. SQLite tạm kiểm rollback khi trùng binding, từ chối Client sai/Disabled, bảo toàn bytes cấu hình và từ chối ingestion sau khi disable. |
| Bảo toàn lịch sử | Kiểm tra raw rows, normalized rows và projection state trong SQLite fixture, cùng node/cạnh trên graph double. Không truy cập Neo4j chính. |
| Chrome với Vite Preview và API thật | PASS với SQLite riêng. Đã chọn Environment, tìm và lọc, đăng ký với Client Active, xem binding, đổi tên, hủy và xác nhận vô hiệu hóa. Đã kiểm tra loading, empty, lỗi 503 và làm mới để phục hồi. |
| Bố cục | Chrome kiểm ở 1024×768, 1366×768 và 1920×1080, với sidebar mở/thu gọn và Dark/Light. Không phát hiện tràn ngang. |
| Frontend | 11 unit test PASS. TypeScript, ESLint và production build đạt. Vite giữ cảnh báo về bundle chính trên 500 kB. |

SQLite dùng trong lượt browser đạt `PRAGMA integrity_check`. Nguồn tạo trong lượt kiểm thử kết thúc ở trạng thái Disabled và binding vẫn Active. Dữ liệu trong ảnh thuộc fixture cô lập.

[Ảnh Dark](../data/.int11h-dark.png) · [Ảnh Light](../data/.int11h-light.png) · [Ảnh chi tiết và binding](../data/.int11h-details.png)

## Khởi chạy trên PowerShell

Chạy hai lệnh sau ở hai terminal với môi trường Development hiện có.

```powershell
Set-Location D:\soc-graphrag
.\backend\.venv\Scripts\soc-graphrag-api.exe
```

```powershell
Set-Location D:\soc-graphrag\frontend
npm.cmd run dev
```

Mở [Data Sources](http://127.0.0.1:5173/sources). Chọn Environment có Client Active để đăng ký. Kiểm thử ghi dùng SQLite cô lập. Nguồn Development đang phục vụ demo giữ nguyên.

## Giới hạn

INT.11H quản lý Source và hiển thị binding hiện có. Kích hoạt lại, xóa vĩnh viễn, quản trị Environment/Client/Credential và theo dõi ingestion theo thời gian thực nằm ngoài phạm vi. Việc bảo toàn graph được kiểm tra bằng fixture. Không chạy Neo4j, Kafka hoặc Gemini trong lượt browser.
