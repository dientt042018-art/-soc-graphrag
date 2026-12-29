# Direct Answer — Chiều quan hệ và độ chính xác thời gian

U15 đạt hai tiêu chí sửa lỗi về chiều quan hệ và diễn giải timestamp. Chất lượng trình bày còn hạn chế. Chỉ chạy một lượt DeepSeek Response Generation trên U15 đóng băng. Không gọi QU, reader hay retry.

## Payload và kiểm thử

Trước đây coverage chứa `direction=in` và Event mang `relationship.seed`. Đây là chiều duyệt từ Entity để tìm Event. Reader lưu cạnh từ Event đến Entity. Direct Answer trước đó đã vẽ mũi tên ngược và suy ra độ phân giải của nguồn từ chuỗi thời gian.

Sau sửa, cùng Event E5 có `filtered_traversal.seed_entity` thuộc scope sensor và `event_role=SOURCE_IP`. E13 tham chiếu seed thuộc scope host. Payload bỏ `direction`, giữ stage, step, điều kiện, số hàng và seed theo từng output. Chỉ physical path đã xác minh có links, mỗi link mô tả `from_event`, `role` và `to_entity`. Restricted endpoint không có alias Entity. Timestamp giữ offset đã cung cấp. Projection không có metadata độ phân giải đã xác minh, nên payload không cung cấp precision.

| Frozen fixture | Kết quả cục bộ |
| --- | --- |
| U15 | Hai scope tách biệt, đúng seed và vai trò từng Event trong sample, không tạo edge. 14 citation, từ 11.734 lên 11.826 bytes. |
| H02 | Ba path có đầu Event và Entity khớp node trong path, đúng vai trò. |
| Restricted | Ba endpoint chỉ mang `scope_eligible=false`. Kiểm thử che secret đạt. |
| U43 | Tổng chính xác 72, trang 50, next_offset 50, sample 31 Event và 1 aggregate. |

Tám kiểm tra scripted trên U15/U43 xác nhận publication, fallback do citation sai, answer rỗng và timeout. So sánh serializer giữ nguyên graph, evidence, citation map, coverage, sections và structured results. Đã kiểm tra bỏ qua generation khi evidence rỗng. Không chạy lại bộ benchmark hay toàn bộ pytest.

## Adjudication live U15

Model viết “các truy vấn bắt đầu từ thực thể IP rồi trả về sự kiện” và “quan hệ quan sát được là từ sự kiện tới thực thể”. Đúng chiều cạnh. E1/E3 xác nhận hai scoped identities. E5–E7 là Alert của Suricata, E13 trở đi là các request Apache. Số 3 Alert và 41 HTTP là số hàng theo coverage trong cửa sổ U15. Các truy vấn DESTINATION_IP có zero rows theo coverage. Citation Event riêng lẻ không tự chứng minh kết quả rỗng ở nhánh khác.

Các mốc 03:57:01.688–03:57:01.934 khớp sau quy đổi UTC. Model bỏ nhãn UTC trong câu trả lời nên người đọc có thể nhầm với giờ hiển thị +07:00. Model giữ giới hạn về độ phân giải, phân biệt trùng giá trị với đồng nhất danh tính, không suy diễn nhân quả hoặc phiên chung. Cụm “cùng nhãn host” thiếu chính xác vì một nhãn thuộc sensor. Câu trả lời vẫn dài, lặp lại phạm vi và dùng thuật ngữ nội bộ `scope_eligible`.

DeepSeek Flash high, timeout 90 giây, budget 8.192. Input 4.143, cached 0, output 3.554 gồm 2.428 reasoning. Latency 15,219 giây. Ước tính 0,002754 USD theo giá cuối tuần, tính reasoning một lần. [Bảng giá DeepSeek](https://api-docs.deepseek.com/quick_start/pricing/)

Đề xuất bật Direct Answer bằng `analyze=True` trong các phiên thử nghiệm có quyền gửi evidence, dùng high, 8.192 output tokens mỗi lượt, 90 giây mỗi provider call và 120 giây chung cho request. Reader bắt đầu tính giờ trước QU. Thời gian còn lại sau QU, xác minh selection và retrieval giới hạn timeout thực tế của generation. Hai lượt không được bảo đảm 90 giây riêng trong deadline 120 giây. Mặc định 3.072 tokens thấp hơn output quan sát ở U15. Giữ deterministic fallback. Chưa đo latency hay tỷ lệ hoàn thành end-to-end với cấu hình đề xuất.

Runtime chỉ sửa `generation.py`, 411 → 416 physical LOC (+5 net). Harness kiểm tra frozen được giới hạn live ở U15. Bản ghi cũ trong `data/graphrag-direct-answer-live.jsonl` và mới trong `data/direct-semantics-live.jsonl` có payload tại `wire.payload`, raw text tại `wire.raw_output` và câu trả lời công bố tại `after`. So sánh hai trường `after` của U15 để đối chiếu trước và sau.
