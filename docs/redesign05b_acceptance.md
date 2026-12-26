# REDESIGN.05B — Integrated GraphRAG Acceptance & Migration Readiness

**Quyết định BLOCKED.** Đường Workspace thử nghiệm đã có đồ thị evidence, trace theo nhánh và mã lỗi synthesis. Benchmark Gemini, kiểm chứng authority trên fixture cô lập, archive authorization và dependency closure theo hàm vẫn là điều kiện migration.

## Phạm vi gửi dữ liệu cần cấp quyền

| Lượt gọi | Payload thực tế | Độ nhạy và giới hạn |
|---|---|---|
| Initial Query Understanding | Câu hỏi sau che mẫu secret, nhãn environment, nhãn nguồn, loại và nhãn scope, hai mốc hiệu lực epoch ms, system instruction và schema B | Câu hỏi SOC có thể chứa IP, username, hostname, đường dẫn hoặc mô tả điều tra. Che mẫu secret là biện pháp thu hẹp dữ liệu, chưa xác nhận mọi câu đã được rà DLP. Không gửi credential từ cấu hình vào prompt. |
| Supplementary decision | Toàn bộ input QU ban đầu, danh sách operation trước đã che mẫu secret, trạng thái nhánh, tối đa 50 canonical Event ID mỗi nhánh, chỉ số seed được phép | Có thể lộ ID bản ghi và bộ lọc liên quan đến điều tra. Payload hiện chưa chứa record body, raw packet, raw/normalized archive hay credential. Tối đa một lượt bổ sung cho mỗi request B đủ điều kiện. |
| Optional response synthesis | Câu hỏi sau che mẫu secret, trạng thái và tham số retrieval, mẫu dữ kiện có citation dưới budget mặc định 12.000 byte | Mẫu có thể gồm Event props đã được R1 công bố, Account identity/scope, path, correlation, aggregate và provenance digest. Hai arm Workspace để synthesis tắt, nên benchmark dự kiến có 0 lượt synthesis và 0 mẫu evidence gửi qua đường này. |

Lịch chính có 50 câu × 2 arm, tức 100 initial calls. Trần lý thuyết thêm 50 lượt quyết định supplementary, còn số thực tế phụ thuộc dữ kiện và điều kiện eligibility. Approval review trước đây đã từ chối khởi chạy 100 lượt do chưa xác nhận payload SOC và quy mô gửi tới Gemini. REDESIGN.05B yêu cầu xác nhận quyền trước khi chạy. Chưa có xác nhận riêng trong phiên này. Tất cả U01–U50 ở cả hai arm vẫn chưa chạy live. Không có denominator live hoặc adjudication để công bố answer accuracy, Useful Answer Rate, tokens hay latency Gemini thật.

## Workspace và ablation nội bộ

Serializer xây graph từ Event và Entity đã qua R1, cùng physical edge lấy trực tiếp từ projection xác minh. Correlation giữ ở bảng evidence. Stage trace thể hiện thứ tự thực thi, trạng thái từng nhánh, operation và limitation. Citation dùng canonical Event, Entity và edge ID ở public boundary khi có. Event witness xuất cùng identity. Frontend hiện có dùng graph và trace đó. Archive action trong experimental result được khóa cho tới khi authority được chuyển vào đường inspection.

Kiểm tra qua endpoint với Neo4j thật và provider cố định xác minh đồ thị U23 gồm đúng ba cạnh HAS_ACCOUNT, một Account và hai stage. U40 giữ sáu SSH Event ID theo Account identity. U16 giữ nhánh hợp lệ khi dependency tự tham chiếu. U30 giữ exact count 7. U20 A chỉ có seed Alert. U20 B thêm đúng ba cặp EC.01 qua một quyết định bổ sung. Khi quyết định B gặp lỗi, A evidence vẫn được giữ. Đây là ablation execution có kiểm soát, chưa đo lợi ích câu trả lời live. A vẫn là mặc định. [Kết quả local](../data/redesign05-local.json)

## Synthesis, deadline và archive

Đã dùng frozen U05 để xác minh năm mã riêng cho JSON lỗi, shape sai, thiếu citation, citation ngoài context và hết context budget. Mỗi lỗi giữ nguyên bảng và citation. Context budget hết trước model call. Trace cũ REDESIGN.04 thiếu raw output nên không thể gán lại mã mới cho từng attempt lịch sử. Bộ kiểm pointer chưa xác minh ngữ nghĩa claim. Cần đánh giá trực tiếp giá trị phân tích và claim support trước khi bật synthesis trong Workspace. [Đối chứng synthesis](../data/redesign05b-synthesis.json)

Reader dùng deadline 30 giây kể từ khi tạo sau resolve. Lời gọi Gemini thật nhận timeout nhỏ hơn giữa cấu hình model và thời gian còn lại của reader. Neo4j nhận timeout giao dịch còn lại và dừng khi hết read budget. Deadline này chưa bao trọn Workspace runtime startup, catalog resolve và public serialization. Chưa có phép đo cancellation end-to-end. Neo4j và SQLite counters vẫn là số đọc đã instrument, chưa gồm marker identity, binding, pending checks và các PRAGMA setup.

Graph Explorer dùng EvidenceInspector._inspect, EvidenceRetrievalService._inspect và EvidenceDataAccess.read_normalized/read_raw. Đường này đọc canonical ID, đối chiếu digest, pin payload và áp byte limit. Experimental Workspace giữ graph refs và projection. Để mở archive từ citation cần ràng buộc request archive với event/source/scope/time của kết quả Workspace và xác minh quyền, pin và kích thước tại server. Graph Explorer dùng endpoint hiện hành riêng.

## Security và migration

| Gate | Evidence hiện có |
|---|---|
| Không cloud approval, nguồn ngoài catalog | Kiểm thử tích hợp trả 403 |
| Cross-host identity | U23 và U40 có Node/Edge và Event ID thực, với hai identity không bị gộp trong U40 |
| Cross-environment, cross-source traversal, intermediate/destination trái quyền, null scope, duplicate stored edges | Chưa chạy fixture cô lập qua experimental endpoint |
| Tampered evidence reference | Synthesis pointer giả đã bị từ chối. Archive tamper với canonical reference qua experimental Workspace còn mở |
| Shared integrity | R1 đọc qua RuntimeEvidenceReader và xác minh SQLite ACK, binding và fingerprint. Cạnh hiển thị lấy từ snapshot đã xác minh |

Không có security PASS toàn bộ. Cần snapshot fixture biệt lập có đủ shape bị cấm và phép đối chiếu output qua endpoint, rồi mới chấm.

| Thành phần | Caller hiện tại | Đề xuất sau migration |
|---|---|---|
| graph_retrieval/service.py, planner.py, executor.py | Legacy GraphRAGService, Investigation service và objective builder | Thay đường Workspace cũ và Investigation trước khi xét xóa |
| validator.py, assembler.py | Legacy plan/executor và EvidenceAssembler từ executor | Giữ các kiểm tra integrity còn dùng. Xác minh graph Explorer và export callers trước khi xóa |
| inspector.py, retrieval.py, storage.py | Graph Explorer và legacy runtime evidence | Giữ archive behavior và verified storage |
| graphrag/query_models.py | Legacy Query Understanding, planner, Workspace context và request models | Tách hoặc giữ kiểu public/trusted dùng chung, rồi xét bỏ Objective internals |
| investigation/service.py | Legacy GraphRAGService | Thay caller legacy trước khi xét xóa |
| response_generation/service.py, models.py | Legacy GraphRAGService và Workspace serialization | Thay caller và giữ public frontend behavior trước khi xét xóa |

Đo physical LOC trong package mới tách theo QU 212, R1 360, Response 190, coordinator 99, serializer 114, tổng 975. Thư viện retrieval tái sử dụng 1.258 dòng cấp file gồm graph.py 649, RuntimeEvidenceReader 121, EvidenceReader 280 và canonical rules 208. GraphQueryService đã nằm trong số 9.190 dòng của bốn module legacy. Các file reader/rule ngoài module này dùng chung. Cộng cùng 609 dòng ngoài module vào phạm vi legacy tạo subtotal 9.799, còn subtotal package thử nghiệm cộng bốn file là 2.233. Đây là subtotal cấp file và chỉ dùng để định vị chi phí. Chưa đủ cho kết luận giảm LOC vì chưa phân bổ shared integrity, SDK/SQLite, archive, Workspace API và behavior chưa đạt parity theo hàm. Không có legacy LOC đã xóa hay file đủ điều kiện xóa hiện tại. [Inventory trước tích hợp](../data/redesign02d-observed-dependencies.json)

Kết quả kiểm thử cuối gồm 35 test Workspace và Evidence Inspector đạt, kiểm tra API nội bộ với Neo4j thật và provider cố định đạt, năm đối chứng synthesis đạt, frontend typecheck và ESLint trong feature GraphRAG đạt.

## Bổ sung theo yêu cầu hoàn thành các gate

Workspace citation hiện cấp quyền archive ký tại server, có hạn 15 phút và mất hiệu lực khi process khởi động lại. Quyền gắn canonical Event ID, source, payload digest, projection fingerprint, target, environment, scope và thời gian. Endpoint dùng kiểm tra local-origin của Workspace và dùng lại EvidenceInspector. Server kiểm tra pointer và authority trước khi đọc archive, tiếp tục đối chiếu ACK và lineage. Graph Explorer giữ đường đọc hiện có. Endpoint Experimental ẩn các edge và entity phụ trong archive bundle để tránh mở rộng graph selection. Các grant được loại khỏi file benchmark.

[Migration manifest và caller cần chuyển](./redesign05b_migration_manifest.md) · [Kiểm thử archive qua endpoint](../scripts/redesign05_local.py) · [Kết quả archive, chỉ gồm mã HTTP](../data/redesign05b-archive-checks.json)

- Engineering readiness tiến thêm một bước với signed archive grants, kiểm tra tại server và đối chứng budget/deadline đã hết tại endpoint. Đây là read deadline và timeout transport đã có, chưa chứng minh cancellation giữa chừng cho toàn lifecycle.
- Quality readiness vẫn chờ quyền gửi benchmark QU và quyền độc lập cho synthesis evidence. Không gửi payload nào ra ngoài trong đợt bổ sung này.
- Production readiness vẫn BLOCKED vì chưa dựng và chạy đủ isolated managed Neo4j fixtures cho authority toàn đường, chưa hoàn tất LOC theo trách nhiệm tương đương và chưa có live acceptance. Các phép kiểm archive và deadline trên snapshot hiện có không thay cho các gate đó.
