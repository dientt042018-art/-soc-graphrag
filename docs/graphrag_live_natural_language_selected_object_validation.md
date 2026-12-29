# GraphRAG — Live Natural Language & Selected Object Validation

**Kết quả: 6/8 lượt đạt mục tiêu QU, gồm 5 ca có evidence đúng oracle và 1 ca hỏi lại đúng.** N04 và N07 hết output budget trước khi DeepSeek trả operation. Hai ca này chưa xác minh được khả năng đối chiếu scoped identity hoặc thực thi hai nhánh có và không có selection trong cùng câu hỏi.

## Phạm vi và đối chứng

Thí nghiệm gọi route `POST /api/v1/graphrag/query` qua FastAPI TestClient, dùng Workspace runtime, DeepSeek Responses API và Neo4j local thật. Mỗi câu có đúng một request DeepSeek. Tất cả dùng initial-only, reasoning `high`, output budget hiện hành 3.072 và provider timeout hiệu lực 29,922–30 giây. Response synthesis báo `NOT_RUN` ở cả tám ca. Không sửa Backend hoặc Frontend. Fingerprint graph và trusted context khớp trước và sau, với 446 hàng trong phép fingerprint đã dùng ở QUALITY.02D.

HTTP request Workspace chỉ đưa environment, câu hỏi, mode, cloud approval, chế độ initial và selection nếu case yêu cầu. Không gửi trường source, host, scope hay time để lọc câu hỏi. Wire payload DeepSeek dùng instruction, JSON Schema hiện hành và `input` gồm `question`, `selection`, `trusted_time`. Với N05, N06 và N07, mô tả selection do backend xác minh. Đối chứng, operation kỳ vọng, record ID hoặc fingerprint của selection nằm ngoài payload QU. Ledger giữ JSON body thực tế ở `qu.payload`, text output của model ở `qu.raw_output`, operations đã parse, evidence, graph, citations và câu trả lời. Ledger bỏ HTTP headers, nội dung reasoning và archive grants.

Fingerprint instruction `262b11f5e3d8e9537f53be9bc4541a69da9475c83a6054b648d06e4f9194015f`. Fingerprint JSON Schema `00d3922f053fedffdb881a1dd54e2a6e51d65f7e830263c88530eabbbbe8e172`.

## Câu hỏi, QU và evidence

| Ca | Câu hỏi thực tế | Operation và đối chứng |
| --- | --- | --- |
| N01 | Tìm SSH thành công của jhall trên máy chủ mail. | `search(event=ssh_login_accepted, account=jhall, status=1, scope_ref=16)`. `scope_ref=16` là `host:mail`. Ba Event khớp chính xác tập record ID từ oracle. |
| N02 | Liệt kê các lần đăng nhập SSH thành công trên máy chủ thư mail từ 16:39:00 đến 16:41:00 ngày 21/01/2022 theo UTC+07:00. | `search(event=ssh_login_accepted, start_ms=1642757940000, end_ms=1642758060000, source_ref=19, scope_ref=16)`. Giữ host và đổi múi giờ chính xác. Model thêm nguồn OpenSSH của `mail`. Oracle chạy trên cả nguồn được cấp và trả cùng một record, lúc 16:40:06 ICT. Subtype giữ điều kiện đăng nhập thành công. |
| N03 | Tìm các hoạt động Linux Audit có thể liên quan đến những lần đăng nhập SSH thành công của jhall trên máy chủ thư mail. | `search(event=ssh_login_accepted, status=1, account=jhall, source_ref=19, scope_ref=16)` → `correlate(seed=0, rule=ssh_audit)`. Ba SSH seeds và ba cặp EC.03-O, toàn bộ cặp ID khớp oracle. Sáu Event được công bố. |
| N04 | Đối chiếu Alert và truy cập HTTP gắn với các thực thể IP 172.19.131.174. Lần theo quan hệ đồ thị đến từng IP identity theo phạm vi, cho biết Alert và HTTP có gắn với cùng một identity hay không và giữ riêng nguồn ghi nhận. | Không có operation, evidence hoặc physical path. Oracle `SOURCE_IP` tìm thấy 3 Alert edges đến identity scope `sensor:intranet_server` và 72 HTTP edges đến một identity khác trong scope `host:intranet_server`. Cả hai cùng giá trị IP. Hai Search theo giá trị IP không đủ đối chứng. |
| N05 | Tìm Flow tương ứng với cảnh báo này. | `correlate(selected_seed=0, rule=alert_flow)`. Đúng Alert được chọn và đúng một cặp EC.01 theo fixture, outcome `IDENTIFIER_MATCH_MS`. |
| N06 | Tìm hoạt động đăng nhập SSH của thực thể tài khoản này. | `traverse(selected_seed=0, role=observed_account, event=ssh_login_accepted, scope_ref=2)`. Reader dùng quan hệ `HAS_ACCOUNT` từ scoped Account `ait`, scope `host-account-label:inet-dns`. Bảy Event khớp chính xác tập ID của oracle. Workspace công bố bảy Event và Entity, với zero physical edges trong public graph do Traverse có lọc trả Event items. |
| N07 | Tìm Flow tương ứng với cảnh báo này. Độc lập với cảnh báo, liệt kê đăng nhập SSH thành công của jhall trên máy chủ thư mail từ 16:39:00 đến 16:41:00 ngày 21/01/2022 theo UTC+07:00. | Không có operation hay evidence công bố. Reader có 3 lần đọc để xác minh selected Alert trước QU. Đối chứng là một cặp Alert–Flow của N05 và một SSH Event từ oracle độc lập. Chưa quan sát được QU giữ điều kiện hoặc tách hai nhánh. |
| N08 | Cảnh báo này có flow nào? | `clarify` vì thiếu đối tượng tham chiếu. Workspace trả `CLARIFICATION`, zero Neo4j reads và zero evidence. |

## Câu trả lời Workspace thực tế

| Ca | Nội dung đã công bố | Đánh giá phần trả lời |
| --- | --- | --- |
| N01 | Bằng chứng hiển thị gồm 3 bản ghi ssh_login_accepted từ cùng một nguồn [E1][E2][E3]. | Số hiển thị và citations đúng. Câu dẫn thiếu tên tài khoản và host, có trong evidence. |
| N02 | Bằng chứng hiển thị gồm 1 bản ghi ssh_login_accepted từ cùng một nguồn [E1]. | Đúng Event. Thời điểm và cửa sổ nằm trong evidence và criteria. |
| N03 | Bằng chứng hiển thị gồm 3 bản ghi ssh_login_accepted từ cùng một nguồn [E1][E2][E3]. Bằng chứng hiển thị gồm 3 cặp tương quan EC.03-O [E5][E8][E11]. Các cặp EC.03-O là ứng viên liên hệ, chưa xác minh cùng phiên đăng nhập. | Đúng số cặp và giới hạn xác minh phiên. Chi tiết Audit và lý do tương quan ở evidence. |
| N04 | `INCOMPLETE` | Lỗi provider hiện dưới mã kỹ thuật. Không có kết luận về identity hay evidence để đọc. |
| N05 | Bằng chứng hiển thị gồm 1 cặp tương quan EC.01 [E2]. | Citation trỏ đúng canonical pair và Flow. Câu dẫn thiếu thông tin nhận diện Flow. |
| N06 | Bằng chứng hiển thị gồm 7 bản ghi ssh_login_accepted từ cùng một nguồn (ví dụ [E1][E2][E3]). | Số và các Event được trích dẫn đúng. Câu dẫn chưa nói rõ scoped Account hoặc quan hệ `HAS_ACCOUNT`. |
| N07 | `INCOMPLETE` | Lỗi provider chặn cả câu trả lời Alert–Flow lẫn nhánh SSH độc lập vì QU chưa trả danh sách operation. |
| N08 | Câu hỏi tham chiếu “cảnh báo này” nhưng ngữ cảnh đã chọn không chứa một cảnh báo/sự kiện cảnh báo cụ thể nào để xác định liên kết flow. Vui lòng chọn cảnh báo cụ thể (hoặc cung cấp định danh/thời điểm và giá trị quan sát của cảnh báo). | Hỏi lại đúng tham chiếu còn thiếu và cho biết cách bổ sung. |

## Telemetry và chi phí

| Ca | Input | Cached | Output | Reasoning | Output còn lại | DeepSeek ms | Workspace ms | USD ước tính |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| N01 | 2.913 | 0 | 1.150 | 1.119 | 31 | 5.406 | 5.578 | 0,001127 |
| N02 | 2.950 | 2.176 | 1.554 | 1.509 | 45 | 5.547 | 5.703 | 0,001055 |
| N03 | 2.934 | 2.176 | 2.371 | 2.317 | 54 | 8.812 | 9.187 | 0,001543 |
| N04 | 2.977 | 2.176 | 3.072 | 3.072 | 0 | 13.609 | 13.625 | 0,001970 |
| N05 | 2.985 | 2.176 | 214 | 189 | 25 | 1.250 | 1.375 | 0,000256 |
| N06 | 2.953 | 2.176 | 601 | 567 | 34 | 2.735 | 3.266 | 0,000484 |
| N07 | 3.048 | 2.176 | 3.072 | 3.072 | 0 | 10.343 | 10.406 | 0,001981 |
| N08 | 2.908 | 2.176 | 274 | 163 | 111 | 2.703 | 2.750 | 0,000281 |
| **Tổng** | **23.668** | **15.232** | **12.308** | **12.008** | **300** | | | **0,008696** |

Tất cả request diễn ra vào Chủ nhật UTC. Chi phí ước lượng theo giá Flash ngoài giờ cao điểm, dùng cached và uncached input riêng. Reasoning đã nằm trong output, được tính một lần. Chi phí thanh toán tài khoản chưa được đối soát. [Bảng giá DeepSeek](https://api-docs.deepseek.com/quick_start/pricing/)

## Nguyên nhân các ca chưa đạt

DeepSeek trả HTTP 200 cho cả tám lượt. N04 và N07 có `incomplete_details.reason=max_output_tokens`, mỗi lượt dùng trọn 3.072 output tokens cho reasoning và zero text output. Đây là hai lỗi hoàn thành ở QU/provider. Không có operation để đánh giá semantic parsing hay thực thi reader trong hai ca đó. Năm ca có evidence xác minh được. Các câu dẫn deterministic vẫn thường lược scope, thời gian hoặc chi tiết cuối đường dẫn mà evidence và citation đang lưu.

Artifact cục bộ `data/graphrag-context-live.jsonl` giữ toàn bộ tám lượt theo thứ tự cùng oracle read-only và snapshot. `data/graphrag_context_live.py` là harness đo qua Workspace. Ledger bảo vệ mỗi case bằng tối đa một call và từ chối chạy lại khi file kết quả đã tồn tại.
