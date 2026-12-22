# INT.11C — Frontend Foundation & Application Layout

**Kết quả PASS.** Sáu route nghiệp vụ đã được kiểm tra trên Chrome desktop. `/` chuyển đến Dashboard, mỗi route đánh dấu đúng mục điều hướng, và đường dẫn không tồn tại có trang xử lý riêng. Sidebar cố định rộng 240 px hoặc 64 px, header cao 56 px. Theme tối là mặc định. Theme và trạng thái thu gọn được giữ khi tải lại trong cùng trình duyệt.

## Cây thư mục

```text
frontend/
├── .env.example
├── README.md
├── eslint.config.js
├── index.html
├── package.json
├── package-lock.json
├── tsconfig.json
├── vite.config.ts
├── graph-explorer/                 # 6 file INT.09E, gồm Cytoscape vendor và license
├── public/
│   └── assets/.gitkeep
├── src/
│   ├── main.tsx
│   ├── app/
│   │   ├── App.tsx
│   │   ├── providers.tsx
│   │   ├── router.tsx
│   │   ├── routes.ts
│   │   └── theme.ts
│   ├── layouts/
│   │   ├── Header.tsx
│   │   ├── MainLayout.tsx
│   │   └── Sidebar.tsx
│   ├── features/
│   │   ├── dashboard/DashboardPage.tsx
│   │   ├── data-pipeline/DataPipelinePage.tsx
│   │   ├── data-sources/DataSourcesPage.tsx
│   │   ├── events/EventsPage.tsx
│   │   ├── graph-explorer/GraphExplorerPage.tsx
│   │   ├── graphrag/GraphRAGPage.tsx
│   │   └── system-status/SystemStatusPage.tsx
│   ├── shared/
│   │   ├── api/client.ts
│   │   ├── components/ModulePage.tsx
│   │   ├── context/theme.ts
│   │   ├── hooks/useAppTheme.ts
│   │   ├── types/theme.ts
│   │   └── utils/preferences.ts
│   └── styles/
│       ├── global.css
│       └── variables.css
└── tests/
    └── graph-explorer.test.mjs
```

Trang trạng thái đã có được chuyển từ entrypoint sang `/status`. Hai health endpoint hiện hữu được gọi qua Fetch client dùng chung, với hỗ trợ JSON, lỗi HTTP và `AbortSignal`. Cấu hình proxy `/api` được giữ khi đổi tên `vite.config.mts` thành `vite.config.ts`. Stylesheet cũ của trang trạng thái được thay bằng các style trong layout chung. Toàn bộ thư mục Graph Explorer INT.09E và test của nó khớp Git HEAD.

## Phiên bản đã kiểm tra

| Nhóm | Phiên bản từ môi trường hoặc lockfile |
| --- | --- |
| Node.js và npm | Node.js 24.16.0, npm 11.13.0 |
| Ứng dụng | React 19.3.1, React DOM 19.3.1, Ant Design 6.7.4, React Router 7.18.8, Lucide React 1.94.0 |
| Build | TypeScript 5.9.3, Vite 8.4.1, `@vitejs/plugin-react` 6.3.1 |
| Kiểu React | `@types/react` 19.3.3, `@types/react-dom` 19.3.0 |
| Lint | ESLint 10.17.0, `@eslint/js` 10.0.1, `typescript-eslint` 8.76.0 |

`tsconfig.json` bật `skipLibCheck` vì khai báo kiểu `GroupPreviewConfig` của dependency `@rc-component/image` không tương thích với `InternalPreviewConfig`. TypeScript vẫn kiểm tra mã ứng dụng ở chế độ strict.

## Kiểm chứng

| Hạng mục | Kết quả thực tế |
| --- | --- |
| Cài dependency trong `frontend/` | PASS, npm báo 0 lỗ hổng trong lượt cài đặt |
| `npm run dev` | PASS, Vite khởi động trên `127.0.0.1:5173` |
| Chrome headless 159.0.8154.112, viewport 1440 × 900 | PASS, kiểm tra chuyển hướng, 6 route, menu active, nút Back, tải lại trực tiếp, trang không tìm thấy, bảng màu tối, kích thước layout và lưu tùy chọn |
| HTTP client và `/status` | PASS với HTTP mock trên trình duyệt. Sáu trang khung không gọi API. Đã kiểm tra JSON request/response, `AbortError`, readiness 503 và nút kiểm tra lại |
| `npm run typecheck` và `npm run lint` | PASS, mã nguồn frontend không có lỗi kiểm tra kiểu hoặc chẩn đoán ESLint |
| `npm run build` | PASS, tạo `dist/`. Bundle JavaScript 485,00 kB, gzip 160,91 kB |
| `node --test tests/graph-explorer.test.mjs` | 5/5 PASS |
| Git diff của `frontend/graph-explorer/` và test INT.09E | Không có thay đổi |
| Git diff và kiểm tra khoảng trắng cuối dòng trong file mới | PASS |

Các trang nghiệp vụ dừng ở trạng thái chưa tích hợp. Kiểm thử `/status` sử dụng HTTP mock. Kiểm chứng desktop trên Chrome chưa bao gồm bộ trình duyệt khác, backend thật hoặc triển khai `dist/` trên máy chủ sản xuất.

## Khởi chạy bằng PowerShell

```powershell
Set-Location D:\soc-graphrag\frontend
npm ci
npm run dev
```

Mở [Dashboard tại localhost](http://127.0.0.1:5173/). Cách cấu hình URL API, chạy lint và dựng bản phân phối được ghi trong [README frontend](../frontend/README.md).
