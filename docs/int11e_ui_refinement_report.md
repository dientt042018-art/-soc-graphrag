# INT.11E — Tinh chỉnh Event Explorer và Evidence Inspector

Event Table dùng hàng gọn hơn, dành thêm chiều rộng cho Summary và hiển thị tối đa hai dòng. Rê chuột hoặc đưa focus bàn phím vào Summary để đọc đầy đủ. Bộ lọc ngày rộng hơn. Nhãn nguồn thời gian và scope dễ đọc hơn, còn mã scope gốc có thể xem khi rê chuột.

Evidence Inspector dùng nền của ứng dụng và năm tab. Overview ưu tiên thuộc tính nghiệp vụ và nguồn dữ liệu. Entities hiển thị từng thực thể cùng ngữ nghĩa quan sát và từng cạnh thực tế. ID, scope, digest và các trường kỹ thuật dài được đưa vào các phần có thể mở. Provenance hiển thị riêng trạng thái traceability, validation và scope từ Evidence Bundle.

Tab JSON định dạng trực tiếp các token, giữ biểu diễn số và escape của chuỗi. Payload trên 100.000 ký tự được hiển thị nguyên văn để giới hạn chi phí render. Nút sao chép gửi chuỗi Backend gốc vào clipboard. Tab Raw Log vẫn tải theo ordinal khi người dùng yêu cầu. Khung văn bản có thể bật/tắt xuống dòng và sao chép. Clipboard văn bản Windows có thể chuyển LF thành CRLF. Nội dung raw hiển thị giữ nguyên dòng nhận từ Backend.

## File thay đổi

- `frontend/src/features/events/EventsPage.tsx`, `events.css`, `components/EventFilters.tsx` và `components/EventTable.tsx`
- `frontend/src/shared/components/evidence/` gồm `EvidenceInspector.tsx`, `EventOverview.tsx`, `EntityRelationshipPanel.tsx`, `NormalizedEventPanel.tsx`, `RawLogPanel.tsx`, `ProvenancePanel.tsx` và `evidence.css`

TypeScript, ESLint, `git diff --check` và production build đều đạt. Vite vẫn báo cảnh báo chunk lớn hơn 500 kB.

## Kết quả kiểm chứng

| Hạng mục | Kết quả |
| --- | --- |
| Chrome desktop | Lượt cuối **12/12 PASS** tại 1024 × 768, 1366 × 768 và 1920 × 1080, với sidebar mở/thu gọn và hai theme. Kiểm tra nền Drawer, đủ năm tab và chiều rộng tài liệu lẫn vùng nội dung Drawer |
| Event Explorer | PASS với dữ liệu thật. Đo màu placeholder, kiểm tra hàng đầu cao không quá 62 px trên viewport 1366 px, chuyển từ trang 1 sang trang 2 và quay lại đúng tập ID, lọc SSH bằng giá trị API gốc |
| Inspector | PASS với SSH thật. Mở chi tiết Entity, kiểm tra cạnh và provenance gốc, đóng bằng Escape và trả focus về nút đã mở |
| Clipboard và raw | PASS. Sao chép JSON đúng chuỗi Backend, tải đúng ordinal, kiểm tra chế độ xuống dòng và sao chép raw. Kiểm tra thêm số nguyên lớn, số thập phân nhiều chữ số và escape bằng HTTP mock |
| Tương thích và dữ liệu | Dashboard summary qua Main API và Explorer INT.09E tiếp tục phục vụ. SHA-256 file SQLite và digest nội dung Neo4j khớp trước/sau |

Một lượt đo trước ghi nhận cuộn ngang khi chuyển cấu hình desktop. Lượt đo cuối ghi nhận chiều rộng ở từng tổ hợp và không tái hiện hiện tượng này.

## Ảnh giao diện

Ảnh Chrome desktop được lưu ngoài repository.

- Bảng Events [trước](C:/Users/Anthony/.codex/visualizations/2026/12/01/01a232f2-75a3-7440-a6e8-a748af9c78f4/int11e-events-before.png) và [sau](C:/Users/Anthony/.codex/visualizations/2026/12/01/01a232f2-75a3-7440-a6e8-a748af9c78f4/int11e-events-after.png)
- Inspector [trước](C:/Users/Anthony/.codex/visualizations/2026/12/01/01a232f2-75a3-7440-a6e8-a748af9c78f4/int11e-inspector-before.png) và các tab sau tinh chỉnh [Overview](C:/Users/Anthony/.codex/visualizations/2026/12/01/01a232f2-75a3-7440-a6e8-a748af9c78f4/int11e-overview-after.png) · [Entities](C:/Users/Anthony/.codex/visualizations/2026/12/01/01a232f2-75a3-7440-a6e8-a748af9c78f4/int11e-entities-after.png) · [JSON](C:/Users/Anthony/.codex/visualizations/2026/12/01/01a232f2-75a3-7440-a6e8-a748af9c78f4/int11e-json-after.png) · [Raw Log](C:/Users/Anthony/.codex/visualizations/2026/12/01/01a232f2-75a3-7440-a6e8-a748af9c78f4/int11e-raw-after.png) · [Provenance](C:/Users/Anthony/.codex/visualizations/2026/12/01/01a232f2-75a3-7440-a6e8-a748af9c78f4/int11e-provenance-after.png)
