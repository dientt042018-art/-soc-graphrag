# GE.03 — Induced Relationships & Evidence Resolution

## 1. Kết luận và phạm vi

Đã kiểm chứng trên Chrome với Explorer API local và snapshot replay GE.01. Thêm Event trước hoặc Entity trước đều tạo cùng một rel_id. Thêm cả hai cùng batch qua API cũng trả đúng quan hệ. Canvas giữ nguyên tập ID đã chọn, kể cả khi thêm overlay vào hai Event đã có. EC.03-O chỉ là ứng viên quan sát. Không ghi KG, không thêm operation cho LLM, không gọi provider.

Phiên kiểm thử dùng Vite 5197 và Explorer 8013 để không thay process 8010 đang chạy. Khi dùng lại cổng mặc định phải khởi động lại Explorer với source mới. Không đổi cách bootstrap chính thức, router hoặc cấu hình lưu trên đĩa.

## 2. Implementation Map và physical LOC

Đếm dòng vật lý kể cả dòng trống trên working tree ngay trước GE.03 và sau sửa. Không dùng HEAD làm baseline vì có thay đổi từ các mốc trước. Không tính báo cáo và ảnh.

| File | Trước | Sau | Thay đổi và caller |
|---|---:|---:|---|
| `backend/src/soc_graphrag/modules/graphrag/graph_retrieval/graph.py` | 649 | 748 | GraphQueryService._project dùng chung cho visualization và _resolve. Bổ sung resolve_evidence, shared_events |
| `backend/src/soc_graphrag/api/graph_explorer.py` | 273 | 326 | Validation, dispatch và giới hạn JSON trên Explorer loopback |
| `frontend/src/shared/api/explorer.api.ts` | 132 | 175 | Kiểu và kiểm tra phản hồi của resolveEvidence |
| `frontend/src/features/graph-explorer/graphState.ts` | 56 | 70 | Overlay, khóa có hướng, kiểm tra endpoint, ngân sách và removeNode |
| `frontend/src/features/graph-explorer/hooks/useGraphExplorer.ts` | 151 | 178 | find, add, cancel và revision cho 4 luồng |
| `frontend/src/features/graph-explorer/components/GraphSearchResults.tsx` | 75 | 77 | Preview phân biệt đã có node với đã có overlay |
| `frontend/src/features/graph-explorer/components/GraphDetailsPanel.tsx` | 115 | 128 | Chi tiết overlay và hai Event |
| `frontend/src/features/graph-explorer/GraphExplorerPage.tsx` | 140 | 144 | Ánh xạ hai tập cạnh sang GraphCanvas, số lượng và legend |
| `frontend/src/shared/components/graph/graphTypes.ts` | 9 | 9 | Thuộc tính overlay tùy chọn |
| `frontend/src/shared/components/graph/graphStyles.ts` | 76 | 79 | Nét đứt, mũi tên và nhãn rule trên Cytoscape |
| `scripts/ge02_browser.mjs` | 117 | 179 | Mở rộng Chrome acceptance GE.02 |
| `frontend/tests/ge02-state.test.mjs` | 39 | 73 | Regression batch, occurrence và overlay |
| `backend/tests/test_graphrag_security.py` | 361 | 420 | Hai bài tích hợp trên Neo4j tạm |
| `backend/tests/test_int09e_graph_explorer.py` | 217 | 223 | Validation request từ chối trước khi cấp reader |

Runtime 10 file từ **1.676 lên 1.934 dòng (+258)**. Bốn file kiểm thử từ 734 lên 895 (+161). Không thêm module. GraphCanvas đã truyền edge data và trả selection theo ID. Legend của trang Explore nằm trong GraphExplorerPage nên không cần sửa GraphLegend của Workspace.

## 3. API thực tế

POST /api/explorer, JSON strict, không nhận authority từ client. Các request cũ gồm GetSubgraph vẫn giữ contract. Hai request mới dùng discriminated union.

- **ResolveEvidence** nhận records là danh sách {record_id: UUID v5, pin?: digest SHA-256} và entity_ids là danh sách digest. Có thể bỏ một danh sách. Tổng 1–1.000, không lặp. Canvas luôn gửi pin cho Event.
- **SharedEvents** nhận left, right là hai Entity ID khác nhau, left_role, right_role theo RELATIONSHIP_TARGETS và filters theo Filters hiện tại, gồm source_event_type, start_ms, end_ms. limit 1–50 mặc định 20, offset 0–10.000. Chỉ có primitive và API preview trong GE.03.
- Response có version graph-visualization-1.0.0, operation, context gồm environment_id và target_id, policy_sha256, snapshot REQUEST_TRANSACTION, events, entities, relationships, complete, coverage, reason và next_offset. Mỗi Event giữ record_id, fingerprint, nguồn và lineage. Mỗi occurrence giữ rel_id, role, field_path và hai endpoint. Không trả archive hoặc raw_reference_pins.
- Resolve thành công trả INDUCED / RESOLVED. STALE chỉ xuất hiện sau khi xác minh projection hiện hành và pin không khớp. UNAVAILABLE cho seed không hợp lệ trong runtime, scope hoặc binding bị chặn. BUDGET cho vượt hạn mức đọc. Các lỗi đó trả NONE, complete=false và ba danh sách rỗng. 422 cho request sai, 413 nếu JSON vượt 8 MiB, 500 đã lọc chi tiết cho lỗi bất ngờ.
- Shared trả DISTINCT_EVENT_PAGE, offset và MORE / LAST_PAGE / FOUND / EMPTY. complete chỉ đúng nếu trang từ offset 0 chứa toàn bộ. Trang cuối ở offset dương không đại diện cho toàn bộ tập. Hai seed được trả kể cả khi giao rỗng. Stable order theo record_time_ms rồi record_id, thiếu thời gian xếp sau. Snapshot chỉ trong một transaction. Policy hash không phải revision của dữ liệu. Giữ target ổn định qua các trang.
- **CorrelateEvent** giữ contract cũ. Khi bấm thêm, gọi lại với seed và rule, kiểm tra FOUND, complete, coverage, membership của từng match và pin cả hai phía. Sau đó ResolveEvidence xác minh tập cuối. Không có API ghi overlay hoặc nhận kết luận do client tự khai.

## 4. Xác minh và phạm vi quyền

Explorer giữ loopback, Host/Origin, Sec-Fetch-Site và query_lock. GraphQueryService kế thừa RuntimeEvidenceReader._read, lấy writer lock, kiểm binding target/SQLite, chặn sync chưa kết thúc, dùng ACK read-only và transaction Neo4j. Scope Entity được kiểm qua replay plan, provenance token và environment. Đây là quyền đọc local của target replay. Đường Workspace GraphRAG có authority hẹp theo request, không đổi reader.py, không dùng primitive local để thay guard đó.

Resolve kiểm tra lại toàn **S ∪ Δ**, không chỉ Δ. Đổi lại số lần đọc tăng theo canvas, nhưng mỗi lần thêm phát hiện được pin cũ và cùng batch có đủ hai đầu mút. _project dùng lại xác minh ACK, compatibility, policy, fingerprint tái tạo từ toàn bộ occurrence, hướng Event → Entity, schema, scope và tính duy nhất rel_id. Chỉ sau đó giữ cạnh có Entity trong tập đã resolve. Không cắt neighborhood trước kiểm tra fingerprint. Không nối Entity–Entity hoặc Event–Event vật lý.

Shared kiểm tra hai seed, loại và role. Truy vấn hai tập Event distinct theo _selection với cùng filters, lấy giao theo record_id trước khi phân trang. Xác minh lại trang bằng _resolve, giữ mọi occurrence của hai role và kiểm tra mỗi Event có đủ hai witness. Không tự thêm witness vào canvas.

## 5. Canvas và overlay

Search, GetEvent, ExpandEntity và CorrelateEvent dùng chung add. Preview được phép thiếu, không commit response chưa xác minh. Trong lúc add, khóa thao tác thêm tiếp theo. AbortController và revision loại phản hồi sau clear/remove. Request sau khi commit dùng graph mới. Chỉ setGraph sau khi kiểm tra IDs, môi trường, pin, endpoint, quan hệ của seed và giới hạn. Lỗi giữ graph trước đó.

Overlay được lưu riêng theo correlation:rule:seed:match, giữ rule_version, outcome, reason, rule_fields và coverage. Xem trường đối chiếu và mở từng Event từ panel. Nét đứt có nhãn rule, có legend riêng. Chỉ thêm cặp người dùng chọn. Xóa node dọn cả hai loại cạnh. Tổng cạnh vật lý cộng overlay tối đa 3.000. Quy tắc xác minh và resolve là hai request khác nhau, pin được đối chiếu, không có snapshot khóa xuyên HTTP. Overlay cũ không được tự tính lại với mọi lần tìm kiếm.

## 6. Thử nghiệm

- Chrome headless, API thật, Neo4j vận hành chỉ đọc. IPAddress bậc 78, trang đầu 25, thêm 3 rồi trang sau thêm 2. Resolve gửi lần lượt 0, 3, 5 record cùng một Entity. Sau tìm kiếm khác còn đúng 6 node và 5 cạnh. Không gọi GetSubgraph. Phản hồi bị trì hoãn trong harness không thay kết quả mới. Xóa trong khi chờ resolve không làm sống lại node.
- Hai lần Search độc lập theo hai thứ tự có cùng tập hai ID và một rel_id. Khi đã có hai Event, thêm overlay giữ 6 node, 5 cạnh vật lý và thêm đúng một overlay. Kiểm style dashed và gọi tap Cytoscape để xem chi tiết, dùng chuột thật cho chọn nhiều và xóa. Xóa hai Event còn 4 node / 3 cạnh. Thêm lại match còn thiếu thành 5 node / 4 cạnh vật lý / 1 overlay.
- API thật kiểm tra IP cùng value ở bốn scope trả bốn ID, năm Event chỉ nối đến đúng một trong bốn. Shared SOURCE_IP và HAS_ACCOUNT có sáu Event, từng trang một không trùng, đảo hai seed và role cho cùng danh sách theo thứ tự. Lọc SSH tại đúng millisecond trả một Event, khoảng trước dữ liệu trả EMPTY.
- Mỗi rule trên một seed thật trả một cặp. EC.01 và EC.02 cho IDENTIFIER_MATCH_MS, EC.03-O cho OBSERVATION_CANDIDATE, physical_edge=false. Chỉ EC.03-O được kiểm thử UI xuyên suốt.
- Frontend npm run typecheck và npm run lint đạt. Node --experimental-strip-types --test tests/ge02-state.test.mjs đạt 5/5, gồm occurrence song song giả lập, trùng ID, scope, rollback, pin, thiếu endpoint, dọn overlay, giới hạn gộp. EvidenceWorkspace trên Chrome với H02 đóng băng hiển thị đúng 9 node và 3 cạnh.
- Backend Python đã pin, pytest test_graphrag*.py và test_int09*.py với SOC_TEST_ISOLATED_NEO4J=1 đạt **169 passed**, không skip, một cảnh báo Starlette TestClient. Kết hợp fixture/mock và Neo4j Docker 5.26.34 dùng riêng, bao gồm cross-environment, sai target, scope bị sửa, pin cũ, hạ ngân sách để kiểm tra BUDGET, seed rỗng, giới hạn batch, sai role và nhiều trang. Các thao tác ghi chỉ trên fixture.
- Tái hiện Chrome từ root với node scripts/ge02_browser.mjs <IP-hub> "<nhãn scope>" 5197, cần Chrome và playwright-core local như GE.02. Ảnh nằm trong data được Git bỏ qua.

![Trang 2](../data/ge03-page2.png)
![Đổi tìm kiếm](../data/ge03-search.png)
![Overlay và căn cứ](../data/ge03-correlation.png)
![Tìm hai node độc lập](../data/ge03-independent.png)

## 7. PROFILE và giới hạn

Chạy PROFILE trên các truy vấn _rows của primitive ở Neo4j replay local. Đếm dbHits cộng toàn cây operator cho mỗi câu Cypher, không tính kiểm tra binding ngoài _rows, SQLite hay HTTP. Đo ba lần đọc bình thường sau PROFILE bằng perf_counter quanh phương thức GraphQueryService, bao gồm lock, ACK và xác minh trong Python. Năm Event trong đo hiệu năng lấy theo thứ tự record_id của hub, không nhất thiết cùng thứ tự trang UI.

| Đường đọc | Kết quả | DB hits từng query | Tổng hits | Thời gian ms |
|---|---|---|---:|---|
| Resolve IP + 5 Event | 5 cạnh | 232 + 14 + 15 + 128 | 389 | 37,7 / 32,3 / 39,3 |
| Resolve IP + 78 Event | 78 cạnh | 3592 + 14 + 234 + 1881 | 5721 | 88,7 / 80,2 / 108,9 |
| Shared IP/Account, limit 25 | 6 Event, 12 cạnh | 14 + 3 + 630 + 13 + 3 + 77 + 297 + 27 + 18 + 297 | 1379 | 131,0 / 57,5 / 61,6 |

Resolve dùng NodeUniqueIndexSeek, Filter, Projection, EagerAggregation cho tổng bậc và Expand(All) cho occurrence. Shared dùng seek từng seed, kiểm tra bậc rồi Expand(All) và Filter ở từng phía, sau đó cùng đường Resolve cho trang. Không thấy CartesianProduct. Shared từ chối khi bậc một seed vượt 10.000, Resolve từ chối khi tổng bậc Event vượt 10.000 trước khi tải chi tiết cạnh. Đây là hạn mức số occurrence, không phải trần DB hits. Shared vẫn đọc và sắp xếp danh sách ứng viên của cả hai phía trên mỗi trang. Giới hạn 8 MiB áp dụng sau serialize, không giới hạn bộ nhớ trung gian.

Chưa chạy stress hàng triệu Event, đo render thật ở 1.000/3.000, benchmark đồng thời nhiều người dùng hoặc kiểm tra mọi rule trên trình duyệt. Không suy rộng độ trễ trên 266 Event ra graph lớn.

## 8. Điều kiện GE.04

Đủ cơ sở dùng SharedEvents làm preview witness trong phạm vi replay đã kiểm tra. Trước khi triển khai tổng hợp liên quan phải giữ giao đúng role và scope, bảo toàn rel_id, công bố partial thay vì suy ra toàn bộ từ một trang và đo chi phí trên phân bố bậc lớn hơn. Không tự thêm witness. Chưa triển khai aggregation nâng cao, persistence, timeline mới hay AI panel.
