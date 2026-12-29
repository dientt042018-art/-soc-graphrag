# QUALITY.03C — Minimal Grounded LLM Synthesis

Workspace giữ câu trả lời deterministic của QUALITY.03B và có thể nối phần phân tích đã qua validation khi caller Python truyền `analyze=True`. API hiện hành vẫn dùng mặc định tắt. Khi synthesis báo lỗi, toàn bộ câu trả lời deterministic, coverage và citation vẫn giữ nguyên. Không có lượt gọi DeepSeek hoặc provider khác trong milestone này.

## Implementation trước và sau

| Phần | Trước | Sau |
| --- | --- | --- |
| Kích hoạt | Helper tùy chọn nhận projection, Workspace dùng deterministic | Workspace có tham số opt-in nội bộ, cùng client và phần thời gian còn lại của reader. Public API chưa expose cờ mới |
| Payload | Snippet projection gần nguyên bản, coverage rút gọn | Facts theo kiểu Event, scoped Entity, physical path, canonical pair hoặc Aggregate. Giữ liên kết endpoint, provenance bằng citation, branch/seed coverage và cờ sampling |
| Output | Mảng string chứa citation | Mảng object có kind observation, correlation hoặc assessment, text và mã citation riêng. Code gắn citation vào câu đã chấp nhận |
| Validation | Kiểm tra shape và mã citation trong sample | Kiểm shape, citation, loại bằng chứng tương thích và các phát biểu số liệu hoặc overclaim có thể nhận dạng. Lỗi ở một mục loại toàn bộ synthesis |

Instruction thực tế và toàn bộ JSON Schema nằm ở hai trường `instruction` và `schema` của [artifact kiểm chứng](../data/quality03c-frozen-synthesis.json). Schema giới hạn tối đa 6 mục, mỗi mục chứa text tối đa 500 ký tự và 1–8 mã citation. Source của instruction, schema, sampler và validator ở [generation.py](../backend/src/soc_graphrag/modules/graphrag/response_generation/generation.py).

## Payload và provenance

- Question đi qua redactor hiện có. Event chỉ giữ thuộc tính quan sát cần cho phân tích, gồm loại, thời điểm, trạng thái, endpoint IP, account label và một số thuộc tính HTTP/Audit. Nguồn, scope và identity dùng alias nhất quán trong request để đối chiếu. Citation vẫn mở được evidence đầy đủ tại Workspace.
- Mỗi physical path là một snippet nguyên khối có role, Event endpoints và Entity. Filtered Traverse giữ role và Entity seed cùng Event thu được. Canonical pair giữ cả seed và match, rule/version, outcome và lý do khớp. Entity endpoint chỉ có witness occurrence nhưng thiếu quyền identity scope được đánh dấu `scope_eligible=false` và không có identity value.
- Exact/observed count, exists, groups và upstream stage là dữ liệu code đã xác minh. Coverage ghi branch status, limitation code, output completeness, per-seed status, pagination và group truncation. Sampling mặc định giới hạn 12.000 byte và ưu tiên các đơn vị linked evidence trước Event rời. Khi không còn snippet vừa ngân sách, giữ deterministic answer mà không gọi model.
- Payload dùng citation codes và alias thay cho record ID, entity ID, source ID và projection fingerprint. Nó không chứa archive grant, archive contents, credentials từ cấu hình hoặc raw event payload. Việc lọc chuỗi câu hỏi vẫn dựa trên redactor hiện có.

## Thử nghiệm frozen evidence

Chạy **18 scripted trials**. Harness đọc projection đã lưu, không truy xuất lại graph để thử synthesis. Năm lượt có nội dung hợp lệ bổ sung phần giải thích có citation. Mười ba lượt lỗi giữ nguyên câu trả lời deterministic. Tất cả giữ evidence, graph, stage trace, retrieval coverage và citation references.

Regression đạt **91 test**, gồm Workspace, đường opt-in của coordinator, SDK mock, Graph Explorer và isolated Neo4j security. Cả 11 frozen deterministic responses từ QUALITY.03B cũng chạy lại thành công.

| Fixture hoặc phép thử | Kết quả |
| --- | --- |
| U15 cross-source | Valid assessment đối chiếu alert và HTTP qua hai alias nguồn. Output nêu cần thêm dấu vết kết nối trước khi gắn cùng hoạt động. Sample đánh dấu đã cắt bớt |
| H01 canonical correlation | Ba pair snippets giữ đủ hai endpoint, rule/outcome và rationale. Scripted correlation giải thích ứng viên SSH–Audit và nhu cầu xác minh phiên |
| H02 physical path | Path giữ link SOURCE_IP và scoped Entity. Năm Flow facts qua filtered Traverse giữ link về chính Entity đó. Scripted observation phân biệt quan hệ vật lý |
| Pagination 50/72 | Deterministic giữ exact total và trang hiển thị. Synthesis chỉ diễn đạt giới hạn trang |
| Restricted identity / partial upstream | Physical occurrence còn được dẫn chứng, identity value ngoài scope được loại khỏi payload. Observed count và giới hạn scope giữ trong phần deterministic |
| Sai exact count hoặc observed count | `ANALYSIS_NUMERIC_CLAIM` cho số viết bằng chữ số và mẫu số lượng viết bằng chữ |
| Thiếu citation, mã lạ hoặc bằng chứng ngoài sample | `ANALYSIS_MISSING_CITATION` hoặc `ANALYSIS_UNKNOWN_CITATION` |
| Physical path giả canonical, assessment chỉ dựa trên aggregate | `ANALYSIS_EVIDENCE_KIND` |
| Khẳng định cùng phiên, cùng identity hoặc coverage đầy đủ khi partial/sampled | `ANALYSIS_OVERCLAIM` với các mẫu đã thử |
| Provider error hoặc context không đủ chỗ | `API_FAILURE` hoặc `CONTEXT_LIMIT`. Context limit không gọi provider |

Artifact lưu **actual payload, scripted JSON output, baseline, câu trả lời sau synthesis và trạng thái fallback** cho từng lượt. Một phép thử riêng ghi nhận claim về quyền sở hữu nguồn có citation hợp lệ và vẫn lọt qua validator dù evidence không hỗ trợ. Claim thử đó được lưu làm ví dụ giới hạn, không được đưa vào các đáp án hợp lệ.

## Giới hạn xác minh và đề xuất live experiment

Validator nhận dạng lỗi có cấu trúc và một số mẫu diễn đạt rõ ràng bằng tiếng Anh hoặc tiếng Việt. Nó không chứng minh quan hệ entailment giữa citation và text. Số viết theo cách lạ, claim sai không chứa số, hoặc suy diễn ngầm vẫn có thể lọt qua. Các mẫu từ chối có thể chặn một câu đúng khi câu đó chứa cụm từ nhạy với mẫu. Fallback bảo toàn facts trước các lỗi nhận dạng được. Chất lượng phần phân tích vẫn cần adjudication trước khi đưa vào mặc định.

Một live experiment nhỏ có thể dùng **tối đa 5 synthesis calls** trên đúng năm frozen fixtures ở trên, một lượt mỗi fixture. Dùng câu trả lời deterministic hiện có làm đối chứng và đánh giá paired ở cấp claim. Chấm giá trị phân tích, semantic citation support, độ chính xác của điều kiện/giới hạn, overclaim, fallback, token và latency. Giữ exact/observed count trong deterministic answer. Chỉ chạy sau khi phạm vi payload synthesis được cấp quyền riêng.

## Runtime LOC

| File | Trước | Sau |
| --- | ---: | ---: |
| response_generation/generation.py | 287 | 400 |
| graphrag/service.py | 102 | 106 |
| graphrag/workspace.py | 128 | 136 |
| Tổng | 517 | 642 |

Net **+125 LOC** trên ba file runtime. QU, retrieval operations, Knowledge Graph, authority và deterministic rendering giữ nguyên. Tái lập offline với `backend/.venv-deepseek/Scripts/python.exe scripts/quality03c_frozen_synthesis.py`.
