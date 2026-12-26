# REDESIGN.05 — Minimal GraphRAG Service & Integration

**Quyết định BLOCKED cho thay thế legacy.** Workspace đã có đường thực thi tích hợp trên nhánh experiment/redesign03. Frontend truyền chế độ thử nghiệm từ tham số URL graphrag=initial hoặc graphrag=supplementary vào cùng API /api/v1/graphrag/query. Cả Query và Investigation dùng chung một coordinator và cùng các kiểm tra Workspace, bao gồm cloud approval, source và scope. [API Workspace](../backend/src/soc_graphrag/api/graphrag.py) · [Frontend Workspace](../frontend/src/features/graphrag/api/graphragApi.ts)

## Call flow và trách nhiệm

1. Workspace dựng request và catalog resolve cấp authority. Coordinator tạo R1 reader có deadline và ngân sách đọc.
2. QU B đọc câu hỏi và selection. Một structured output được xác thực theo các field của operation đã chọn rồi ánh xạ trực tiếp sang thao tác R1.
3. Các nhánh được thực thi theo thứ tự. Dependency chỉ tham chiếu nhánh trước, với canonical ID lấy từ kết quả đã truy xuất. Nhánh lỗi giữ trạng thái độc lập và không hủy các nhánh hợp lệ.
4. Response nhận trực tiếp R1 Result và tạo dữ kiện. Serializer Workspace chuyển projection ở ranh giới public API thành timeline, identity, path, aggregate, coverage và citation có thể mở trong UI hiện có. Các thao tác có giới hạn và reason được giữ trong section. Bộ graph dựng hình và stage trace vẫn để trống trong đường thử nghiệm.
5. Synthesis mặc định tắt ở đường tích hợp vì kết quả REDESIGN.04 chưa đủ ổn định. Provider failure vẫn giữ evidence đã có. Bản response prototype giữ đường phân tích tùy chọn cho các phép thử tiếp theo.

Direct Query có một lần gọi model để hiểu câu hỏi và một phép ánh xạ tham số vào R1. Không có bước dựng legacy ObjectiveResult hay plan. Deadline của R1 áp vào giao dịch đọc, Gemini dùng timeout của client hiện có. Đây chưa phải deadline end-to-end có khả năng hủy lời gọi Gemini đang thực hiện. Bộ đếm Neo4j và SQLite chỉ bao phủ các thao tác được bọc trong reader, theo giới hạn REDESIGN.02D. [Coordinator](../backend/src/soc_graphrag/experimental_graphrag/service.py) · [Projection Workspace](../backend/src/soc_graphrag/experimental_graphrag/workspace.py)

## Đối chứng qua API Workspace với Neo4j thật

Provider dùng scripted responses. Các lượt này kiểm chứng execution, bảo toàn evidence và schema public. Chúng không đo khả năng Gemini sinh operation hoặc chất lượng trả lời live.

| Case | Kết quả |
|---|---|
| U30 | Giữ đúng exact count 7 và status filter. Một lần gọi provider giả, không gọi response LLM. |
| U16 | Giữ 41 bản ghi HTTP khi nhánh thứ hai tự tham chiếu và bị từ chối. Overall PARTIAL. |
| U40 | Truy xuất đúng sáu SSH ID bằng hai nhánh theo Account identity. |
| U20-seed A | Search Alert có ba seed, một lần gọi provider cố định, 7 Neo4j reads và 3 ACK reads. |
| U20-seed B | Một follow-up Correlate qua seed đã xác minh, đúng ba canonical pairs, hai lần gọi provider cố định, 34 Neo4j reads và 12 ACK reads. |
| U20-seed lỗi follow-up | Giữ nguyên evidence ban đầu và mã API_FAILURE. |
| Workspace guards | Cloud approval thiếu hoặc ID nguồn ngoài catalog đều bị từ chối với HTTP 403. Mọi citation xuất trong test đều tìm được evidence tương ứng. |

B chỉ thử tối đa một lượt theo sau cho Investigation có Search seed hoàn chỉnh, rule tương thích, còn thời gian và ngân sách, và chưa có Correlate. Một operation bổ sung được phép dùng lại seed index đã xác minh. Search có ràng buộc thời gian riêng không đủ điều kiện cho lượt bổ sung này. A/B dùng cùng R1 và response. Chi phí U20 tăng 27 truy vấn Neo4j được đếm, 9 ACK reads và một lần gọi model giả. Latency tại máy của lượt này là 86 ms và 387 ms. Token bằng 0 trong fixture. Chưa có dữ liệu để giữ B làm mặc định. [Runner local](../scripts/redesign05_local.py) · [Đối chứng Workspace](../data/redesign05-local.json)

## Synthesis và archive

REDESIGN.04 lưu mã INVALID_ANALYSIS và phần observations rỗng cho U19, U20, U38 và U16 live. Raw provider output thất bại không được lưu. Mã này gộp lỗi JSON/shape, observation thiếu citation và citation không có trong sample. U19 có context sampling, nhưng trace không xác định lỗi cụ thể do sampling. Unsupported claim không được chấm tự động bằng validator này. Để phân biệt nguyên nhân cần lưu mã theo từng kiểm tra hoặc bắt đầu một phép replay có log phù hợp. Evidence đầy đủ và fallback vẫn đi qua đường projection.

Graph Explorer dùng EvidenceInspector và kiểm tra digest/size qua EvidenceDataAccess. Experimental Workspace chỉ xuất projection và canonical references. Raw/normalized archive vẫn đi qua đường Graph Explorer có sẵn. Tái sử dụng archive cho core tích hợp cần kiểm quyền truy cập và ràng buộc canonical ID với scope/source/digest trong một contract đã kiểm chứng. [SIMP.06 và REDESIGN.04](./redesign04_minimal_response_generation.md)

## Security và dependency

Đường thử nghiệm dùng GraphQueryService, RuntimeEvidenceReader và EvidenceReader hiện có để giữ target binding, ACK, provenance và giao dịch Neo4j chỉ đọc. Kiểm tra tích hợp ở trên xác minh source selection và cloud approval. Cross-environment, cross-source từng hop, intermediate hoặc destination trái quyền, null scope, cross-host ngoài authority, tampered evidence reference và duplicate stored edge chưa có bộ isolated fixture đầy đủ qua endpoint này. U40 xác minh phân vùng identity của workload hợp lệ.

| Phạm vi | Physical LOC |
|---|---:|
| QU B | 214 |
| R1 package | 347 |
| Response projection và synthesis tùy chọn | 177 |
| Coordinator | 96 |
| Serializer Workspace | 96 |
| Tổng package thử nghiệm | 930 |
| Reused retrieval-specific, GraphQueryService, RuntimeEvidenceReader, EvidenceReader, rules | 1.258 |

API Workspace và frontend còn có phần wiring ngoài package. Shared KG integrity gồm runtime sync, target và ACK repository, projection verification và schema. Shared infrastructure gồm Neo4j driver, SQLite, GeminiClient và config. Test runner nằm ngoài runtime. Các con số trên mô tả file được đo. Chưa có dependency closure theo hàm trên cùng phạm vi trách nhiệm để công bố mức giảm LOC cũ/mới. [Dependency inventory trước integration](../data/redesign02d-observed-dependencies.json)

Ứng viên REDESIGN.06 gồm legacy RetrievalService, RetrievalPlanner, RetrievalExecutor và EvidenceAssembler sau khi bỏ đường gọi Workspace legacy và Investigation. Graph Explorer vẫn dùng EvidenceInspector và EvidenceDataAccess. Shared graph primitives và integrity phải được giữ. Chưa có file legacy nào đủ bằng chứng an toàn để xóa trong milestone này.

## Benchmark live và release gate

Lịch 100 lượt U01–U50 cho hai arm bị automatic approval review chặn trước thực thi. Lý do là phạm vi gửi câu hỏi SOC trong adjudication.json tới Gemini chưa được xác nhận rõ cho payload và quy mô này. Cả U01–U50 ở A và B đều chưa chạy live trong milestone. Stability, held-out, rubric final answer, scorecard và chi phí Gemini thật còn chờ benchmark được cấp quyền. [Runner live](../scripts/redesign05_live.py)

Backend Workspace regression đạt 17/17. Frontend typecheck đạt. Các blocker gồm live acceptance, isolated security fixtures, archive authorization, đồ thị trực quan trong Workspace thử nghiệm và dependency closure cùng phạm vi.
