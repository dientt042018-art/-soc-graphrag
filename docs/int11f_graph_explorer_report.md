# INT.11F — Nghiệm thu Graph Explorer

Graph Explorer tại `/graph` hỗ trợ tìm Event và Entity, xem đồ thị có hướng, mở rộng từng Entity, xem chi tiết từng node hoặc cạnh, dùng Evidence Inspector INT.11E và kiểm tra tương quan theo yêu cầu. Canvas có zoom, pan, kéo node, fit, sắp xếp lại, xóa node và làm trống. Các kết quả tìm kiếm được phân trang và chỉ vào đồ thị sau thao tác chọn.

## Phạm vi thay đổi

| Vị trí | Thay đổi |
| --- | --- |
| `frontend/src/features/graph-explorer/` | Cập nhật `GraphExplorerPage.tsx`. Thêm `graphExplorer.css`, `graphState.ts`, `hooks/useGraphExplorer.ts`, `components/GraphSearchPanel.tsx`, `components/GraphSearchResults.tsx` và `components/GraphDetailsPanel.tsx` |
| `frontend/src/shared/components/graph/` | Thêm `GraphCanvas.tsx`, `GraphToolbar.tsx`, `GraphLegend.tsx`, `graphStyles.ts` và `graphTypes.ts` |
| `frontend/src/shared/api/explorer.api.ts` | Bổ sung type các operation và sử dụng HTTP client, context check và proxy hiện có |
| `frontend/src/app/router.tsx` | Tải riêng code Graph Explorer khi vào route |
| `frontend/package.json`, `frontend/package-lock.json` | Pin Cytoscape.js 3.33.1 |
| `frontend/tests/int11f-graph-state.test.mjs` | Bốn test cho state đồ thị đang xem |
| `docs/` | Hướng dẫn sử dụng, báo cáo này và JSON kiểm chứng |

Các route backend dùng lại gồm `GET /api/explorer/context` và `POST /api/explorer`. Evidence Inspector và Graph Explorer standalone INT.09E dùng mã hiện hữu. Scope và target được kiểm tra bởi runtime pin hiện tại.

## Kiểm thử

| Hạng mục | Kết quả |
| --- | --- |
| Explorer trên SQLite và Neo4j thật | PASS. So khớp chính xác tập ID node/cạnh từ `GetEvent`. Tìm cùng một giá trị IP thuộc các scope khác nhau giữ Entity ID riêng. Chrome kiểm tra bộ lọc nguồn, loại Event, ngày và scope kết hợp |
| Mở rộng, lặp lại, xóa và làm trống | PASS. `ExpandEntity` trả Event liên quan, không đưa cạnh vào canvas. Chọn một Event gọi `GetEvent` một lần. Chọn lại không tạo trùng. Xóa node loại cạnh liên quan |
| Tương tác canvas | PASS. Mũi tên và nhãn cạnh, chọn cạnh và xem các endpoint, chọn node, zoom, pan, kéo node, fit và sắp xếp |
| Evidence Inspector và tương quan | PASS. EC.01 trả match trên Event Alert đã chọn, canvas giữ nguyên số lượng và ID. EC.03 hiển thị `BLOCKED` theo runtime. Inspector hiển thị provenance và chỉ gửi ordinal khi nhấn tải raw. SHA-256 của raw bytes khớp reference |
| Responsive | 12/12 tổ hợp cuối cùng đạt ở 1024 × 768, 1366 × 768 và 1920 × 1080, hai theme và hai trạng thái sidebar. Kiểm tra bổ sung với panel chi tiết mở ở cả ba kích thước |
| Giới hạn hiển thị | Unit test chấp nhận đúng 100 node và 200 cạnh, từ chối vượt từng giới hạn mà không thay đổi đồ thị |
| API không khả dụng | HTTP mock 503 hiển thị lỗi context, không tạo graph giả. Nút thử lại phục hồi với API thật |
| Kiểm thử tương thích | Dashboard hiển thị overview, Events hiển thị đúng trang đầu, standalone INT.09E phục vụ. SHA-256 file SQLite và digest toàn bộ node/cạnh Neo4j khớp trước/sau |
| Toolchain | TypeScript, ESLint, production build và 9/9 test JavaScript PASS, gồm 5 ca standalone INT.09E |

Kiểm tra trình duyệt chạy bằng Chrome headless, Vite và launcher Explorer đã pin. Main API thử nghiệm phục vụ các route đọc mà không chạy lifespan producer. Giới hạn đồ thị được kiểm tra bằng fixture JavaScript. Dataset thật được để tại đường dẫn đã cấu hình của launcher.

Một lần thu nhỏ cửa sổ ngay sau khi đổi theme ghi nhận tooltip từ Header App Shell còn ở tọa độ cũ trong lúc đóng. Sau khi tooltip đóng, ma trận kích thước khớp chiều rộng trang. App Shell được giữ nguyên. Vite vẫn cảnh báo chunk chính của ứng dụng lớn hơn 500 kB. Chunk riêng của Graph Explorer là 485,68 kB.

[Ảnh giao diện kiểm chứng](../data/.int11f-graph-explorer.png) · [Hướng dẫn Windows PowerShell](int11f_graph_explorer.md) · [JSON kiểm chứng](int11f_graph_explorer_verification.json)
