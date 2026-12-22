# INT.11F — Graph Explorer

Trang [Graph Explorer](http://127.0.0.1:5173/graph) dùng route `/graph` của App Shell. Ứng dụng tải context khi mở trang và chờ thao tác tìm kiếm. Môi trường được xác định bởi launcher Explorer đang chạy. Chế độ Event hỗ trợ nguồn, loại sự kiện, khoảng ngày địa phương và verified scope. Chế độ Entity hỗ trợ loại thực thể, giá trị chính xác và verified scope.

## Luồng dữ liệu

| Thao tác | API |
| --- | --- |
| Lấy môi trường, nguồn và scope | `GET /api/explorer/context` |
| Tìm Event hoặc Entity | `POST /api/explorer` với `FindEvents` hoặc `FindEntities`, dùng `next_offset` để tiếp tục |
| Thêm Event đang chọn | `GetEvent` lấy Event, Entity và các cạnh thực tế |
| Mở rộng Entity | `ExpandEntity` trả danh sách Event liên quan. Chọn từng Event để gọi `GetEvent` |
| Kiểm tra tương quan | `CorrelateEvent` trả kết quả trong phần chi tiết. Kết quả không đi vào canvas |
| Mở Evidence Inspector | Dùng component INT.11E, có `InspectEvidence`. Chỉ gửi `raw_ordinal` khi người dùng nhấn tải log |

Client kiểm tra phiên bản Evidence Bundle, environment, target và sự nhất quán của kết quả theo operation. Đồ thị lưu trong bộ nhớ của trang và đối chiếu `record_id`, `entity_id` và `rel_id`. Mỗi lần thêm đồ thị con phải có đủ endpoint và nằm trong giới hạn 100 node, 200 cạnh. Nhiều Entity có cùng nhãn vẫn xuất hiện riêng theo ID. Xóa node chỉ xóa node đó và cạnh liên quan khỏi vùng hiển thị.

`GraphCanvas` nhận node, cạnh, lựa chọn, theme và các điều khiển viewport. Canvas không gọi API. Route tải Cytoscape.js 3.33.1 khi người dùng vào Graph Explorer. [Cytoscape.js](https://github.com/cytoscape/cytoscape.js)

## Chạy trên Windows PowerShell

Khởi động Main API từ repository để dùng Dashboard trên cùng App Shell.

```powershell
Set-Location D:\soc-graphrag
.\backend\.venv\Scripts\soc-graphrag-api.exe
```

Trong terminal riêng, chạy Explorer API với các pin của target đã được xác minh. Lệnh đầy đủ cho target Development hiện có nằm trong [hướng dẫn launcher INT.09E](int09e_graph_explorer.md#khởi-chạy).

```powershell
Set-Location D:\soc-graphrag\frontend
npm.cmd ci
npm.cmd run dev
```

Mở [Graph Explorer](http://127.0.0.1:5173/graph). Khi Explorer API chạy ở cổng khác 8010, đặt `$env:SOC_EXPLORER_PORT` bằng cổng đã chọn trước khi khởi động Vite. Cấu hình tiếp tục sử dụng proxy loopback INT.11E.

```powershell
npm.cmd run typecheck
npm.cmd run lint
node --test tests/*.test.mjs
npm.cmd run build
```
