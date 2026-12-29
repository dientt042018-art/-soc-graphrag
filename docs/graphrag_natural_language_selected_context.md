# GraphRAG — Câu hỏi tự nhiên và đối tượng đồ thị được chọn

## Nguyên nhân và thay đổi

Workspace đã xác lập graph target, environment, nguồn, scope và thời gian qua catalog. QU đã có kiểu Event, observed account, observed IP, trạng thái, thời gian tuyệt đối và dependency giữa các operation. Reader đã hỗ trợ bộ lọc nguồn và scope trong `EventFilter`, giao các bộ lọc với authority và xác minh đối tượng trong `Inspect`. Phần thiếu là biểu diễn nguồn và scope theo từng operation, cùng đường truyền đối tượng được chọn từ Workspace vào QU.

Cả hai hình thức hỏi đi qua cùng Workspace API, catalog, QU, dispatcher, reader và Response Generation. Trusted Context tiếp tục là giới hạn do backend kiểm tra. Query Context là điều kiện của từng operation. Selected Graph Context là tập tham chiếu được xác minh trước QU và chỉ ảnh hưởng operation nào dùng tham chiếu đó.

## Contract trước và sau

| Thành phần | Trước | Sau |
| --- | --- | --- |
| `POST /api/v1/graphrag/query` | Câu hỏi và trường trusted context hiện hành | Tùy chọn `selected_objects`, tối đa 8 Event/Entity. Event cần `id` và `projection_fingerprint`. Entity cần `id` của scoped identity. Payload không nhận thuộc tính do client khai báo. |
| Ngữ cảnh QU | Nguồn, scope và thời gian trusted | Nhãn nguồn, nhãn loại và tên host/sensor, liên kết nguồn–scope bằng ordinal, cùng mô tả tối thiểu của đối tượng đã xác minh. ID đồ thị và fingerprint không nằm trong mô tả selection gửi QU. |
| Điều kiện operation | `event`, observed `account`/`ip`, `status`, `start_ms` và `end_ms` tùy operation | `source_ref` / `scope_ref` là chỉ số trong danh sách được cấp cho Search, Aggregate độc lập và Traverse có lọc từ Entity. Chỉ số không hợp lệ và thời gian vượt biên bị chặn trước đọc truy xuất. |
| Seed | `seed` là ordinal của operation trước, `endpoint` chọn đầu mút khi cần | Traverse, Correlate và Inspect nhận `selected_seed` trỏ vào selection. Schema và dispatcher loại tổ hợp `selected_seed` với `seed` hoặc `endpoint`. Quy tắc kiểu seed, distinct aggregate và endpoint upstream được giữ. |

Backend resolve selection trong authority hiện tại bằng `Inspect`. Với Event, fingerprint client phải khớp projection được xác minh. Với Entity, ID phải resolve đến scoped identity có witness hợp lệ và scope được cấp. Object không tồn tại, ngoài quyền hoặc fingerprint cũ trả `SELECTED_OBJECT_UNAVAILABLE`, không chuyển sang truy vấn rộng và không gọi QU. Giới hạn ngân sách hoặc lỗi reader trong bước resolve được chuyển thành trạng thái tương ứng. Đọc để xác minh selection dùng chung ngân sách reader. Việc xác minh không sinh evidence công bố nếu operation của QU chưa yêu cầu đối tượng đó.

## Kiểm chứng qua Workspace API

Dùng cùng fingerprint snapshot của QUALITY.02D, SQLite provenance và Neo4j local. TestClient gọi route Workspace thật, thay riêng provider bằng scripted output. Các ca âm về ngôn ngữ chốt việc API xử lý `clarify` hoặc từ chối operation đúng cách. Chúng chưa đo khả năng LLM tự phát hiện mơ hồ.

| Ca | Operation | Kết quả |
| --- | --- | --- |
| SSH của tài khoản trên máy chủ thư | Search với observed account, trạng thái, `scope_ref` | 3 Event |
| SSH tại thời điểm UTC nêu trong câu hỏi | Search với hai biên tuyệt đối | 1 Event, khớp record đối chứng |
| Linux Audit liên quan | Search → Correlate `ssh_audit` | 3 candidate pairs, 6 Event |
| Giá trị IP quan sát qua hai nguồn | Hai Search với `source_ref` độc lập | 53 Event hiển thị, đúng hai nguồn, `PARTIAL/PAGE_COVERAGE` |
| Alert được chọn → Flow | Correlate `alert_flow` với selected Event | 1 canonical pair |
| SSH được chọn → Linux Audit | Correlate `ssh_audit` với selected Event | 1 candidate pair |
| IP Entity được chọn | Traverse `source_ip` có Event filter | 5 Flow, 1 scoped Entity |
| Account Entity được chọn | Traverse `observed_account` có Event filter | 7 SSH Event có scope khớp identity, 1 scoped Entity |
| Chọn Alert và SSH | Correlate Alert; Inspect SSH | 3 Event thuộc hai nhánh |
| Đối chiếu hai Event SSH–Audit được chọn | Correlate SSH; Inspect Audit | Hai Event công bố trùng với hai đầu mút đối chứng |
| Selection cùng một câu hỏi độc lập | Inspect Alert; Search SSH | Alert và đúng tập 3 SSH Event của ca không chọn |
| Thiếu selection, không nhận diện nguồn, thời gian mơ hồ | Clarify | 3/3 `CLARIFICATION`, không đọc graph |
| Event ngoài scope và fingerprint cũ | Chặn trong resolve | 2/2 `BLOCKED`, không gọi QU, không công bố evidence |
| Source ref, scope ref hoặc thời gian ngoài authority | Từ chối operation | 3/3 `BLOCKED`, không đọc graph |

19/19 ca kiểm chứng API đạt. 91 pytest đạt qua Workspace, operations, coordinator, DeepSeek contract cục bộ, Graph Explorer và security Neo4j cô lập. Có một cảnh báo deprecation từ Starlette TestClient. Lượt gọi DeepSeek và provider khác bằng 0. Artifact cục bộ `data/graphrag-context-acceptance.json` lưu request, payload QU đã qua redaction, operation sequences, sections, answer, evidence, graph, citations và telemetry. Archive grants được bỏ khỏi artifact. Chạy lại bằng `backend/.venv-deepseek/Scripts/python.exe scripts/graphrag_context_acceptance.py` khi có snapshot và fixtures QUALITY.02D.

## Physical LOC và phạm vi còn lại

| Runtime file hoặc package | Trước | Sau | Net |
| --- | ---: | ---: | ---: |
| `api/graphrag.py` | 199 | 201 | +2 |
| `modules/graphrag/models.py` | 99 | 115 | +16 |
| `modules/graphrag/service.py` | 106 | 137 | +31 |
| `modules/graphrag/query_understanding/` gồm cả exports | 313 | 350 | +37 |
| **Tổng phạm vi sửa** | **717** | **803** | **+86** |

Harness kiểm chứng và báo cáo nằm ngoài số LOC runtime. Không sửa frontend, KG schema, reader, Response Generation hoặc synthesis. Synthesis vẫn tắt mặc định.

Selector mới biểu đạt một nguồn và một scope trên mỗi operation có bộ lọc Event. Ràng buộc nguồn/scope riêng cho đầu mút canonical match hoặc lọc scope trực tiếp trong EntitySearch chưa được expose. Instruction yêu cầu báo giới hạn khi điều kiện không biểu đạt được. Việc nhận diện tên và chủ động hỏi lại hiện phụ thuộc QU, còn backend kiểm tra các tham chiếu đã được biểu đạt. Mức độ model hiểu tiếng Việt, khả năng tương thích của schema mới với provider live và tỷ lệ model bỏ sót điều kiện chưa được đo. Frontend chưa gửi `selected_objects` trong phạm vi thay đổi này.
