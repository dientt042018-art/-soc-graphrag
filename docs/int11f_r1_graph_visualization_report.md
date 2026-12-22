# INT.11F-R1 — Nghiệm thu trực quan hóa Knowledge Graph

Overview tại `/graph` tự tải đồ thị Development bằng một yêu cầu `GetSubgraph`. API và canvas hiển thị đủ **332 node** gồm 266 Event và 66 Entity, cùng **437 relationship**. Tập ID của cả ba nhóm khớp truy vấn Neo4j độc lập. Search & Explore tự tải đồ thị con. Kết quả tìm cùng một IP ở các scope khác nhau giữ nguyên các Entity ID riêng.

## File thay đổi

| Vị trí | File |
| --- | --- |
| Explorer API và query service | `backend/src/soc_graphrag/api/graph_explorer.py`, `backend/src/soc_graphrag/modules/evidence_access/graph.py` |
| Frontend Explorer | `frontend/src/features/graph-explorer/GraphExplorerPage.tsx`, `graphExplorer.css`, `graphState.ts`, `hooks/useGraphExplorer.ts`, `components/GraphSearchPanel.tsx` |
| Frontend dùng chung | `frontend/src/shared/api/explorer.api.ts`, `frontend/src/shared/components/graph/GraphCanvas.tsx`, `GraphToolbar.tsx`, `graphStyles.ts`, `graphTypes.ts`, `graphLayouts.ts` |
| Kiểm thử | `backend/tests/test_int09e_graph_explorer.py`, `frontend/tests/int11f-graph-state.test.mjs`, `frontend/tests/int11f-r1-layout.test.mjs` |
| Bàn giao | `docs/int11f_r1_graph_visualization.md`, báo cáo này và `docs/int11f_r1_graph_visualization_verification.json` |

API thêm `GetSubgraph` trả đồ thị hiển thị, tổng số theo phạm vi và cờ đầy đủ. Chốt ngân sách 1.000 node, 3.000 cạnh cho một canvas. Overview dùng COSE, còn Timeline dùng vị trí preset và giờ địa phương. Đồ thị nền vẫn Event-centric.

## Kết quả kiểm chứng

- **Runtime thật**. So khớp từng ID Event, Entity và relationship. Kiểm tra subgraph một seed và tập cạnh đầy đủ. Mở Overview không phát sinh `GetEvent` theo từng hàng. Hạ riêng ngưỡng node xuống 10 và ngưỡng cạnh xuống 8 trong hai phép thử read-only. Cả hai trả 8 node và 6 cạnh, có đủ endpoint và đủ cạnh của từng Event được chọn. Không đổi hash SQLite hoặc digest nội dung Neo4j.
- **Chrome với runtime thật**. Event Search tự tải 9 Alert và 27 cạnh trong một lệnh GetSubgraph. Entity Search cũng tự tải đồ thị con. Timeline sắp đúng thứ tự, xử lý tie và giữ ID khi đổi layout. Đã kiểm tra highlight, dim, bật/tắt nhãn, zoom, pan, kéo node, fit, mở rộng, provenance, tải raw khi yêu cầu, giao diện sáng/tối và chiều rộng 1024, 1366, 1920 px. Dashboard, Events và route standalone tiếp tục phục vụ.
- **Fixture**. Test Timeline có timestamp trùng và thiếu. Test giới hạn chấp nhận đúng 1.000 node và 3.000 cạnh, từ chối vượt từng ngưỡng theo nguyên tắc nguyên tử. Chrome dùng response mô phỏng sát ngưỡng để đo COSE và kiểm tra cảnh báo đồ thị một phần.
- **Regression**. 92 backend test tập trung và 11 frontend test đạt. Ruff, TypeScript, ESLint và production build đạt. Vite còn cảnh báo chunk chính lớn hơn 500 kB.

Các kiểm tra dùng launcher Explorer đã pin và dataset Development tại đường dẫn cấu hình. Main API chạy route đọc trong lượt kiểm thử. Kiểm tra tải ngưỡng cao dùng đồ thị tổng hợp trong trình duyệt, không đại diện cho thông lượng Neo4j hoặc desktop cấu hình thấp. Timeline dùng các slot đồng đều, có thể pan/zoom để xem nhãn khi tập lớn.

## Hiệu năng đo được

| Phép đo | Thời gian |
| --- | ---: |
| `GetSubgraph` Development qua proxy loopback | 413 ms |
| Mở Overview Chrome đến khi COSE hoàn tất, gồm tải route và API | 3.539 ms |
| Entity Search đến khi có 32 node và 69 cạnh trong canvas | 250 ms |
| Fixture Chrome 1.000 node và 3.000 cạnh đến khi layout hoàn tất | 5.632 ms sau khi điều chỉnh COSE, so với 23.320 ms ở thử nghiệm đầu |

Các số trên là thời gian quan sát của từng lượt chạy. Đồ thị sát giới hạn vẫn có thể mất vài giây để sắp xếp. Khi đó dùng bộ lọc để giảm số node và cạnh.

[Ảnh Overview](../data/.int11f-r1-overview.png) · [Ảnh Timeline](../data/.int11f-r1-timeline.png) · [Hướng dẫn và API](int11f_r1_graph_visualization.md) · [JSON kiểm chứng](int11f_r1_graph_visualization_verification.json)
