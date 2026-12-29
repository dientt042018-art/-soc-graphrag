# GraphRAG — Direct Evidence-Grounded Response Generation

Direct Answer đã thay thế contract synthesis cũ trong nhánh thử nghiệm. Live frozen-evidence cho kết quả đúng ở N03, N07 và U43. U15 phân biệt đúng hai scoped IP identities nhưng mô tả ngược chiều cạnh `SOURCE_IP`. Cả bốn output đều qua validation cấu trúc. Workspace giữ deterministic làm mặc định vì lỗi ngữ nghĩa ở U15. Đường gọi nội bộ hiện hành `analyze=True` chạy Direct Answer và dùng deterministic fallback khi cần.

## Thay đổi implementation

| Thành phần | Trước | Sau |
| --- | --- | --- |
| `generation.py` | Projection, deterministic answer và synthesis bổ sung dạng claim có `kind` | Giữ projection, citation mapping và deterministic fallback. `answer_payload` cấp câu hỏi, selection đã xác minh, điều kiện hữu hiệu, evidence theo stage/step và coverage. `direct_answer` trả các đoạn trả lời trực tiếp. |
| Validation | Kiểm cấu trúc, citation và các regex loại phát biểu, số lượng, coverage | `validate_answer` kiểm cấu trúc, độ dài, câu trả lời rỗng và citation có trong sample. Bỏ claim-kind và regex ngữ nghĩa. Giữ redaction, mã lỗi provider và một lượt gọi. |
| `service.py` | Coordinator truyền evidence và deadline vào optional synthesis | Cùng coordinator truyền thêm selection đã resolve và tên nguồn đã cấp quyền. Tái sử dụng client và deadline. Không gọi Response LLM khi không có citation từ retrieval đã xác minh. |
| `workspace.py` | Ghép deterministic answer với các claim bổ sung | Publish trực tiếp answer hợp lệ hoặc deterministic fallback. Evidence, graph, citations, aggregate và coverage vẫn serialize độc lập. |

Contract wire là `{"paragraphs":[{"text":"…","citations":["E1"]}]}`. Tối đa 6 đoạn, mỗi đoạn tối đa 900 ký tự và 8 citation. Backend gắn citation ở cuối đoạn. Payload tối đa 12.000 UTF-8 bytes và ưu tiên cặp canonical, đường dẫn và aggregate so với các Event độc lập. Sample giữ endpoints của mỗi đường dẫn và cặp đã gửi. Counter `retrieved_rows` mô tả số hàng retrieval theo từng output. Cờ `sampled` cho biết payload model đã rút gọn. Endpoint ngoài scope chỉ gửi `{"scope_eligible":false}` và không có alias nhận dạng. Instruction và JSON Schema nguyên văn nằm ở bản ghi đầu của artifact live và trong source. [Instruction và schema trong runtime](/D:/soc-graphrag/backend/src/soc_graphrag/modules/graphrag/response_generation/generation.py:11)

## Live frozen-evidence và adjudication

Bốn lượt DeepSeek Flash, reasoning high, output budget 8.192, timeout 90 giây cho phép đo riêng Response Generation. Mỗi ca có một call, không retry. QU và Graph Retrieval không chạy lại. Harness kiểm tra parity của Workspace response qua cùng serializer. Snapshot, evidence, graph, citations, coverage và structured results khớp fixture. Chế độ thử nghiệm live riêng dùng timeout 90 giây, còn luồng tích hợp dùng thời gian còn lại từ reader và cấu hình provider hiện hành.

| Ca | Deterministic trước | Direct Answer và đối chiếu |
| --- | --- | --- |
| N03 | 3 SSH Event, 3 cặp EC.03-O và giới hạn xác minh phiên. | **Đạt.** Trả theo `jhall` trên `mail`, ghi đúng 3 `USER_ACCT` và các độ lệch thời gian 162, 183 và 724 ms từ endpoints. Citation từng cặp hỗ trợ rule, thời gian và outcome `OBSERVATION_CANDIDATE`. Câu trả lời giữ giới hạn cùng phiên, xâm nhập và tác nhân. |
| N07 | 1 cặp EC.01 và 1 kết quả SSH. | **Đạt.** Tách Alert–Flow khỏi nhánh SSH, giải thích `IDENTIFIER_MATCH_MS` theo rationale đã xác minh. Citation E4 hỗ trợ SSH của `jhall` trên `mail` lúc 16:40:06 UTC+07:00. Cùng giá trị IP không được dùng để gộp hai nhánh. |
| U15 | 2 danh tính theo scope, 3 Alert và 41 HTTP Event. | **Chưa đạt.** Giữ đúng scope `sensor:intranet_server` và `host:intranet_server`, tách nguồn Suricata và Apache, phân biệt shared value với shared identity. Đoạn đầu viết `(IPAddress, scope) —SOURCE_IP→ sự kiện`. Reader xác minh cạnh `Event → Entity`, còn `direction=in` là hướng duyệt khi bắt đầu tại Entity. Các citation hỗ trợ sự tồn tại của liên kết nhưng không hỗ trợ mũi tên trong câu trả lời. Phần tổng hợp thời gian cũng diễn đạt độ phân giải của nguồn web mạnh hơn những timestamp có trong sample. |
| U43 | Exact count 72, danh sách giới hạn ở trang 50. | **Đạt về dữ kiện và coverage.** Trả tổng chính xác 72 từ E51, trang 50 có `next_offset=50` và sample 31. Kiểm lại được 26 GET và 5 POST, đều HTTP 200 trong sample. Các nhóm thời gian khớp citation. Phần liệt kê dài và nhắc lại mã E trong prose dù citation đã có ở cuối đoạn. |

Payload của U15 giữ `direction=in`, vai trò `SOURCE_IP` và seed Entity. Với output Traverse có lọc, đó là thông tin mô tả chiều duyệt. Lỗi quan sát được xảy ra khi model chuyển thông tin này thành chiều cạnh trong lời giải thích. Validation hiện chỉ xác minh cấu trúc và citation nên công bố đoạn sai trong phép thử. Không chỉnh instruction hoặc chạy lại sau adjudication. Panel nhỏ chưa đo hiệu quả từ đầu đến cuối hoặc mức độ tổng quát hóa.

## Regression và physical LOC

- 92 pytest qua Workspace, operations, coordinator, provider contract, Graph Explorer và isolated Neo4j security/archive. Một cảnh báo Starlette TestClient deprecation.
- 16 kiểm tra scripted trên bốn fixture live gồm direct publication, citation sai, answer rỗng và timeout. Evidence, graph, citation map, coverage và structured results giữ nguyên trong cả success và fallback.
- Preflight chỉ đọc kiểm tra Event authority và thời gian, chặn technical ID và trường archive, giữ đủ ba đường dẫn vật lý trong control H02, kiểm tra ba restricted endpoints chỉ có cờ `scope_eligible=false`, xác minh redaction và skip generation khi evidence rỗng.

| Runtime file | Trước | Sau | Net |
| --- | ---: | ---: | ---: |
| `response_generation/generation.py` | 408 | 411 | +3 |
| `service.py` | 137 | 139 | +2 |
| `workspace.py` | 136 | 133 | −3 |
| **Tổng** | **681** | **683** | **+2** |

Số đo dòng vật lý gồm dòng trống và comment. Test, harness và tài liệu nằm ngoài phạm vi runtime. Các script nghiên cứu QUALITY.03C/D dùng contract cũ thuộc checkpoint lịch sử. Harness của milestone này dùng contract hiện hành.

## Telemetry

| Ca | Input | Cached input | Output | Reasoning | Provider latency | USD ước tính |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| N03 | 2.469 | 0 | 1.162 | 638 | 5,609 s | 0,001068 |
| N07 | 1.343 | 256 | 2.309 | 1.781 | 9,406 s | 0,001549 |
| U15 | 4.015 | 256 | 4.131 | 3.089 | 15,266 s | 0,003043 |
| U43 | 4.290 | 256 | 4.144 | 3.440 | 15,438 s | 0,003092 |
| **Tổng** | **12.117** | **768** | **11.746** | **8.948** | | **0,008752** |

Giá Flash ngoài giờ cao điểm cuối tuần. Output đã gồm reasoning, được tính một lần. Đây là chi phí ước tính từ telemetry, chưa đối soát hóa đơn. [Bảng giá DeepSeek](https://api-docs.deepseek.com/quick_start/pricing/)

`data/graphrag-direct-answer-live.jsonl` lưu actual wire payload, raw text output đã qua redaction, câu trả lời đầy đủ trước và sau, coverage và telemetry. `data/graphrag-direct-answer-preflight.json` lưu instruction, schema, fingerprint và kiểm tra frozen evidence.
