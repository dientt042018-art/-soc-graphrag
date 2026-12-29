# GE.02 — Investigation Canvas & Controlled Exploration

## Kết quả

Trên Chrome headless, frontend Vite ở 127.0.0.1:5196 và Explorer API thật ở cổng 8010, canvas chỉ nhận năm Event đã chọn trong hai lượt. Đối chiếu tập ID trong Cytoscape với seed và hai danh sách record_id gửi đi cho kết quả bằng nhau. Kiểm tra Neo4j chỉ đọc trên môi trường replay ghi nhận 266 Event và IPAddress có bậc lớn nhất là 78 Event phân biệt. Giá trị IP này xuất hiện ở bốn scope. Bài thử chọn host_scope của intranet_server.

| Thao tác | Node | Cạnh vật lý | Kiểm tra |
|---|---:|---:|---|
| Thêm IPAddress, xem 25 Event đầu | 1 | 0 | ExpandEntity offset 0 |
| Xác nhận 3 Event | 4 | 3 | GetSubgraph với 3 record_id |
| Xem 25 Event tiếp theo | 4 | 3 | Offset 25, không mở rộng canvas |
| Xác nhận 2 Event | 6 | 5 | GetSubgraph với 2 record_id |
| Tìm IP khác, hủy yêu cầu rồi tìm tiếp | 6 | 5 | Trả chậm phản hồi cũ, kết quả mới vẫn rỗng |
| Xem Entities rồi EC.03-O | 6 | 5 | User Account đã có, khóa lựa chọn trùng |
| Ctrl + nhấp chọn hai Event và xóa | 4 | 3 | Hai cạnh đi kèm được gỡ |
| Thêm lại Event tương quan | 5 | 3 | Không tạo cạnh từ cặp ứng viên |

Ảnh chụp local nằm trong data, được Git bỏ qua vì chứa dữ liệu vận hành.

![Trang hai sau khi thêm](../data/ge02-page2.png)
![Sau tìm kiếm khác](../data/ge02-search.png)
![Ứng viên EC.03-O](../data/ge02-correlation.png)

## Trước và sau

Trước đây kết quả truy xuất có thể thay đồ thị và ExpandEntity dẫn đến tải cả neighborhood. Nay Overview giữ chức năng riêng. Trong Explore, tìm kiếm và khai thác chỉ tạo preview. Người dùng đánh dấu theo trang và xác nhận thêm. Đổi trang hoặc đổi panel bỏ lựa chọn tạm. Canvas tồn tại trong bộ nhớ khi trang đang mở.

| State | Quyền cập nhật |
|---|---|
| graph | Map theo record_id, entity_id và rel_id. Chỉ commit sau kiểm tra toàn batch, xóa lựa chọn hoặc làm trống |
| search | FindEvents / FindEntities, bộ lọc và offset của lần tìm |
| exploration | GetEvent, CorrelateEvent hoặc ExpandEntity theo seed, loại Event, role và thời gian địa phương. Giữ truy vấn để phân trang |
| selectedIds / selected | Tập node, đối tượng đang xem chi tiết hoặc cạnh. Ctrl, Shift hoặc Meta để chọn thêm |
| inspector | Event mở trong EvidenceInspector, độc lập với preview |

AbortController hủy yêu cầu trước và kiểm tra signal sau await. Xóa node hoặc làm trống hủy cả lượt xác minh đang chờ. Khi thêm hoạt động, GetSubgraph chỉ nhận danh sách Event đã chọn. Backend vẫn có thể trả Entity khác đi kèm các Event này. Frontend bỏ các node phụ và lọc cạnh theo seed, record_id và role. Thiếu liên kết, khác fingerprint, response không đầy đủ hoặc vượt hạn mức đều chặn commit. GetEvent chỉ đưa Entity được chọn và cạnh tới Event gốc vào graph. CorrelateEvent chỉ đưa Event đã chọn vào graph. EC.03-O là ứng viên quan sát trong tập được xét, chưa xác minh cùng phiên.

Không sửa backend, schema, rule hoặc đường xác minh ACK, scope, fingerprint và provenance. Tái sử dụng GraphSearchPanel, GraphToolbar, EvidenceInspector, Cytoscape GraphCanvas, explore và getSubgraph. GraphCanvas tránh đặt trùng vị trí giữa các batch khi thêm vào bố cục Explore mặc định, giữ điều khiển kéo, zoom, pan và fit.

## File GE.02

Trong frontend/src/features/graph-explorer/

- GraphExplorerPage.tsx và graphExplorer.css — panel kết quả, chọn nhiều và thao tác canvas.
- hooks/useGraphExplorer.ts — quản lý năm trạng thái, request và xác nhận thêm.
- components/GraphSearchResults.tsx và components/GraphDetailsPanel.tsx — chọn theo trang, scope, coverage, quan hệ, tương quan và bộ lọc.
- graphState.ts — kiểm tra xung đột ID, pin và merge nguyên tử.

Các file khác

- frontend/src/shared/api/explorer.api.ts — kiểu role tùy chọn của ExpandEntity.
- frontend/src/shared/components/graph/GraphCanvas.tsx — chọn nhiều tùy chọn và vị trí node bổ sung.
- frontend/tests/ge02-state.test.mjs và scripts/ge02_browser.mjs — regression và kiểm tra Chrome.
- docs/ge02_investigation_canvas_report.md — báo cáo này.

## Kiểm thử và giới hạn

- Backend Python đã pin, pytest trên test_graphrag_workspace, test_graphrag_operations, test_graphrag_coordinator và test_int09e_graph_explorer đạt 65/65. Một cảnh báo deprecation Starlette TestClient. Đây là regression local với fixture, không dùng làm kết quả đánh giá LLM.
- Frontend npm run typecheck và npm run lint đạt. Từ frontend chạy node --experimental-strip-types --test tests/ge02-state.test.mjs đạt 3/3 với dữ liệu tổng hợp. Kiểm tra ID trùng, cùng giá trị khác scope, xung đột pin và identity, cạnh thiếu endpoint hoặc đổi đầu mút, rollback, đúng 1.000 node và 3.000 cạnh, từ chối vượt từng giới hạn. Chưa đo hiệu năng trình duyệt ở mức trần.
- Từ repo root chạy node scripts/ge02_browser.mjs <IP-hub> "<nhãn scope>" 5196 với Chrome và playwright-core local trong data/.int09e-browser. Dùng snapshot GE.01, thứ tự Event của snapshot và API thật. Chỉ điều khiển độ trễ để thử hủy. Trong lần đầu, vị trí của hai batch bị chồng làm Ctrl + nhấp chọn sai. Đã sửa và chạy lại toàn luồng đạt.
- Kiểm tra riêng EvidenceWorkspace trong Chrome bằng H02 đóng băng từ quality04-workspace-acceptance.json. Tab đồ thị có đúng 9 node, 3 cạnh. Đây là kiểm tra component dùng chung. Không chạy lại truy vấn AI hoặc kiểm thử mọi tổ hợp lọc, mọi rule và trình duyệt khác.

## Điều kiện sang GE.03

Đã đạt điều kiện kiểm soát tập node trên snapshot thử nghiệm. Chưa tự tìm cạnh giữa các node được thêm độc lập qua Search. Không lưu sau unmount hoặc tải lại. GE.03 cần giới hạn cả hai đầu mút theo tập ID hiện có, xác minh lại pin và authority, báo coverage khi thiếu cạnh, giữ rollback và chạy lại bài 78 Event. Không được lấy neighborhood làm tập node mới.
