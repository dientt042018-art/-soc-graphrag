# INT.11F-R1 — Trực quan hóa Knowledge Graph

## Sử dụng

- **Overview** tự đọc đồ thị nghiệp vụ của environment và target được pin trong launcher, rồi hiển thị số node và cạnh đã tải trên tổng trong phạm vi. Có thể thu hẹp theo nguồn, loại Event, ngày và verified scope. Layout mặc định là Entity-centric.
- **Search & Explore** giữ hai chế độ tìm Event và Entity. Tìm theo Event lấy đồ thị con theo bộ lọc. Tìm theo Entity lấy đồ thị con liên quan đến các Entity trên trang kết quả hiện tại. Nhấn kết quả để chọn và đưa node đã tải vào giữa khung nhìn. Layout mặc định là Timeline.
- Chuyển layout, bật/tắt nhãn, zoom, pan, kéo node, fit và mở rộng vẫn dùng chung canvas. Nhấn nền để bỏ chọn và khôi phục hiển thị. Inspector mở từ Event và giữ cách tải raw theo từng ordinal theo yêu cầu.

## API và giới hạn

`POST /api/explorer` nhận `operation: "GetSubgraph"` cùng `filters` tùy chọn theo Explorer, tối đa 50 `record_ids` và tối đa 50 `entity_ids`. Không truyền ID hay bộ lọc để xem Overview của target hiện tại. Các seed Entity được kiểm tra trong runtime scope. Khi truyền seed Entity, đồ thị con gồm các Event liên quan và cạnh thực tế của các Event đó.

Response `graph-visualization-1.0.0` gồm `context`, `events`, `entities`, `relationships`, `total` và `complete`. Một transaction đọc Neo4j lấy số lượng, các Event lựa chọn và lô cạnh. Runtime dùng lại khóa target, ownership/catalog verification, scope check, ACK SQLite theo lô và hợp đồng fingerprint hiện hữu để kiểm tra Event được trả về. Response chứa epoch milliseconds và thuộc tính dùng trong giao diện. Raw bytes, normalized JSON, raw reference pins và observations JSON đầy đủ được tải qua Inspector khi cần.

Giới hạn hiển thị 1.000 node và 3.000 cạnh. Nếu vượt giới hạn, API trả một phần có đầy đủ endpoint của mọi cạnh, kèm tổng số trong phạm vi. Backend giữ trọn tập cạnh của từng Event được nhận. Giao diện thông báo kết quả một phần và cho phép thu hẹp bộ lọc. Response vượt ngân sách 8 MiB bị từ chối với HTTP 413. Khi mở rộng một canvas đang đầy, giao diện từ chối lần thêm vượt giới hạn và giữ nguyên tập đang xem.

## Layout

Entity-centric dùng COSE với lực đẩy, khoảng cách giữa thành phần liên thông và kích thước Entity tăng theo bậc kết nối có trần. Event nhỏ hơn Entity. Hiển thị nhãn theo mức zoom và lựa chọn, cùng tùy chọn tắt toàn bộ nhãn. Mở rộng Entity trong layout này đặt node mới quanh node đã hiển thị, giữ vị trí và viewport hiện tại.

Timeline dùng preset. Event có thời gian xếp từ trái sang phải theo epoch milliseconds, dùng ID để phân biệt timestamp trùng. Một hàng riêng chứa Event không có thời gian. Mỗi Entity ID có một node và vị trí dựa trên các Event kề. Giờ dưới nhãn dùng múi giờ trình duyệt. Khoảng cách x giữa các Event cùng hàng là đồng đều, nên không biểu diễn độ dài thời gian. Khi tập kết quả rộng hơn khung hình, có thể kéo ngang hoặc dùng Fit graph để xem toàn bộ.

## Khởi chạy

Dùng [launcher INT.09E](int09e_graph_explorer.md#khởi-chạy) với SQLite, Neo4j và dataset Development hiện đã pin. Giữ proxy loopback của INT.11E. Sau đó mở terminal frontend.

```powershell
Set-Location D:\soc-graphrag\frontend
npm.cmd ci
npm.cmd run dev
```

Mở [Graph Explorer](http://127.0.0.1:5173/graph). Khi đổi cổng Explorer API, đặt `$env:SOC_EXPLORER_PORT` trước khi chạy Vite. Các lệnh kiểm tra frontend nằm trong [hướng dẫn INT.11F](int11f_graph_explorer.md#chạy-trên-windows-powershell).
