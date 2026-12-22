# SOC GraphRAG Frontend

Frontend dùng React, TypeScript, Vite và Ant Design. `src/app/` quản lý routing, provider và theme. `src/layouts/` chứa bố cục chung, `src/features/` chứa từng màn hình, còn `src/shared/` chứa HTTP client và các thành phần tái sử dụng.

## Khởi chạy trên Windows PowerShell

```powershell
Set-Location D:\soc-graphrag\frontend
node --version
npm --version
npm ci
npm run dev
```

Mở [SOC GraphRAG tại localhost](http://127.0.0.1:5173/). Vite mặc định lắng nghe `127.0.0.1:5173`. Nếu cổng này bận, có thể dùng `npm run dev -- --port 5174`.

```powershell
npm run typecheck
npm run lint
npm run build
node --test tests/graph-explorer.test.mjs
```

## Điều hướng

| Route | Màn hình |
| --- | --- |
| `/dashboard` | Dashboard, đích chuyển hướng của `/` |
| `/events` | Events |
| `/graph` | Graph Explorer của ứng dụng React |
| `/graphrag` | GraphRAG |
| `/sources` | Data Sources |
| `/pipeline` | Data Pipeline |
| `/status` | Trạng thái Backend API, SQLite và Neo4j |

Sáu màn hình nghiệp vụ hiển thị trạng thái chưa tích hợp. Khi đường dẫn React không khớp, ứng dụng hiển thị trang không tìm thấy. FastAPI tiếp tục phục vụ bản Graph Explorer INT.09E tại `/explorer` từ `frontend/graph-explorer/`.

## Kết nối backend

HTTP client mặc định sử dụng đường dẫn cùng origin. Trong môi trường phát triển, Vite chuyển tiếp `/api` tới backend hiện có, mặc định tại `127.0.0.1:8000`. Nếu backend dùng một URL khác, đặt `VITE_API_BASE_URL` theo `.env.example` rồi khởi động lại Vite. Giá trị `VITE_*` được đưa vào mã chạy phía trình duyệt và chỉ dành cho cấu hình công khai.

Khi phục vụ `dist/`, cấu hình máy chủ trả `index.html` cho các route của React. Nếu dùng chung origin với backend, chuyển tiếp `/api` và `/explorer` trước quy tắc trả `index.html`.
