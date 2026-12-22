# INT.11D — Tinh chỉnh giao diện Dashboard

**Kết quả PASS.** Event Timeline giữ toàn bộ chiều rộng. Hai biểu đồ phân phối xếp cạnh nhau khi vùng Dashboard rộng từ 850 px và tự xếp dọc khi vùng nội dung hẹp hơn. Vùng vẽ Timeline giảm từ 260 xuống 218 px. Hai biểu đồ phân phối dùng khoảng 208 px với tập hiện tại. Cột Producer rộng tối đa 34 px. Card dùng chung khoảng đệm và chiều cao tiêu đề. Bảng cảnh báo cho phép ngắt dòng trong ô để vừa chiều rộng nội dung.

Nhãn trục và tooltip dùng tên hiển thị đã yêu cầu. Định danh chưa được khai báo giữ nguyên. General Events dùng cyan, Security Alerts dùng màu cảnh báo hiện có và Producer dùng xanh lam. Dark mode dùng nhãn trục `#94A3B8`, đường lưới `#263449` và nền hover `#203249` với opacity 75%. Màu nhãn và nền hover chuyển theo theme sáng. Cột hiển thị ngay khi thay đổi kích thước.

## Kiểm chứng

| Hạng mục | Kết quả |
| --- | --- |
| Chrome desktop | **12/12 PASS** tại 1024 × 768, 1366 × 768 và 1920 × 1080, với hai trạng thái sidebar và hai theme |
| Bố cục | Timeline toàn chiều rộng. Ở 1024 px, hai biểu đồ phân phối xếp dọc khi sidebar mở và cạnh nhau khi sidebar thu gọn. Hai độ phân giải còn lại đều xếp cạnh nhau. Không có cuộn ngang ở trang, vùng biểu đồ hoặc bảng |
| Hiển thị biểu đồ | **PASS** màu nhãn trục, nền hover trong cả hai theme, nhãn thân thiện, tooltip và giới hạn chiều rộng cột |
| Dữ liệu runtime trước và sau | **PASS** so sánh toàn bộ JSON summary từ SQLite và Neo4j, bỏ qua `generated_at`. KPI là 266 normalized events, 9 cảnh báo, 266 graph events và 17 nguồn. Timeline, phân phối, bảng cảnh báo và graph overview khớp |
| Bộ lọc và Refresh | **PASS** mở bộ chọn môi trường, lọc một ngày và gửi lại cùng tham số khi Refresh. Runtime có một môi trường đang hoạt động |
| TypeScript, ESLint và production build | **PASS**. Vite vẫn báo cảnh báo chunk JavaScript lớn hơn 500 kB |

## File đã chỉnh sửa

- `frontend/src/features/dashboard/dashboard.css`
- `frontend/src/features/dashboard/components/EventTimeline.tsx`
- `frontend/src/features/dashboard/components/EventTypeChart.tsx`
- `frontend/src/features/dashboard/components/ProducerChart.tsx`
- `frontend/src/features/dashboard/components/RecentAlertsTable.tsx`

Ảnh chụp Chrome ở 1366 × 768 được lưu ngoài repository. [Trước khi tinh chỉnh](C:/Users/Anthony/.codex/visualizations/2026/12/01/01a232f2-75a3-7440-a6e8-a748af9c78f4/int11d-dashboard-before.png) · [Sau khi tinh chỉnh](C:/Users/Anthony/.codex/visualizations/2026/12/01/01a232f2-75a3-7440-a6e8-a748af9c78f4/int11d-dashboard-after.png) · [Theme sáng và tooltip](C:/Users/Anthony/.codex/visualizations/2026/12/01/01a232f2-75a3-7440-a6e8-a748af9c78f4/int11d-dashboard-light.png)
