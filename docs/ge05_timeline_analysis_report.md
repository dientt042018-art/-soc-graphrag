# GE.05 — Timeline Analysis

## 1. Kết quả

**Trong đồ thị.** Trong Explore, Graph View và Timeline View dùng chung Investigation Graph. Phạm vi mặc định lấy Event từ Map hiện tại, không đọc Neo4j. Trên Chrome kiểm tra 5 Event cùng 1 Entity, 5 cạnh vật lý và overlay EC.03-O. Đổi view, kéo brush, bỏ lọc không gọi Explorer API. Tập cạnh, positions, pan và zoom khớp trước/sau. Mở Inspector từ hàng Event và quay lại bằng Hiện trong Graph. Focus chủ động chuyển tâm tới node.

**Theo truy vấn.** Trên API local và replay thật, truy vấn http_request từ 01/01 đến trước 25/02/2022 UTC, bucket 7 ngày, trả 96 Event trong 8 cột. Mở trang hai của bucket có dữ liệu, chọn hai Event có quan hệ với IP trên canvas theo đối chứng ExpandEntity. Canvas từ 5 node / 6 cạnh lên 7 node / 8 cạnh. Thay loại Event trong lúc giữ chậm phản hồi làm kết quả cũ bị vô hiệu hóa.

## 2. Implementation Map và LOC

Đếm dòng vật lý kể cả dòng trống so với working tree trước GE.05. Chỉ tính file thay đổi, không cộng báo cáo và ảnh. Runtime 1.878 → 2.244 (+366), kiểm thử 997 → 1.176 (+179).

| File | Trước | Sau | Trách nhiệm và caller |
|---|---:|---:|---|
| `frontend/src/features/graph-explorer/timeline.ts` | 0 | 27 | Mới. Hàm thuần dedup, phân loại timestamp, tỷ lệ và định dạng cho Timeline. |
| `frontend/src/features/graph-explorer/components/Timeline.tsx` | 0 | 153 | Mới. Làn thời gian, brush, histogram, drill-down và thao tác mở bằng chứng. |
| `frontend/src/features/graph-explorer/GraphExplorerPage.tsx` | 148 | 159 | Giữ GraphCanvas mounted, nối selection, focus, Inspector. |
| `frontend/src/features/graph-explorer/graphExplorer.css` | 141 | 154 | Bố cục, marker và cột. |
| `scripts/ge02_browser.mjs` | 212 | 290 | Chrome toàn luồng, bao gồm các mốc cũ. |
| `frontend/tests/timeline.test.mjs` | 0 | 18 | Mới. Fixture thuần cho khoảng cách, trùng và thiếu thời gian, timezone. |
| `backend/src/soc_graphrag/modules/graphrag/graph_retrieval/graph.py` | 800 | 835 | GraphQueryService.timeline và dùng chung _activity_ids với GE.04. |
| `backend/src/soc_graphrag/api/graph_explorer.py` | 354 | 391 | Timeline request, nguồn, scope, dispatch và envelope Explorer. |
| `backend/tests/test_graphrag_security.py` | 538 | 582 | Hub Docker và kiểm tra thay đổi dữ liệu. |
| `backend/tests/test_int09e_graph_explorer.py` | 247 | 286 | Validation, biên thời gian và hạn mức JSON. |
| `frontend/src/shared/api/explorer.api.ts` | 213 | 242 | Kiểu và kiểm tra ngữ cảnh, filter, trang. |
| `frontend/src/features/graph-explorer/hooks/useGraphExplorer.ts` | 222 | 224 | addTimeline chuyển đúng Event sang luồng add hiện có. |
| `frontend/src/features/graph-explorer/hooks/useTimeline.ts` | 0 | 59 | Mới. Trạng thái riêng cho draft, hủy, request, histogram, trang và lựa chọn. |

Không thêm dependency. Dùng React, CSS và Ant Design Slider. Không thay Cytoscape. Layout Timeline cũ trong toolbar chỉ là cách sắp node theo thứ tự. Phân tích theo khoảng cách thật dùng Timeline View.

## 3. Thời gian

Epoch ms, khoảng [from_ms, to_exclusive_ms). Bucket cố định neo from_ms, cắt cột cuối theo biên trên. Reader dùng end_ms = to_exclusive_ms − 1. Chỉ thay đổi hiển thị khi đổi timezone. Form truy vấn được reset khi đổi múi giờ để tránh dùng lại chuỗi có độ lệch khác. Chọn UTC hoặc timezone trình duyệt. Nhập ISO có giây và Z hoặc độ lệch, ví dụ `2022-01-01T00:00:00Z`. Kiểm lại giờ địa phương sau parse. Không mặc định 24 giờ hiện tại.

Canvas dùng record_time_ms và time_kind, không vẽ duration. Vị trí tỉ lệ tuyến tính theo ms. Miền một thời điểm mở rộng 30 giây mỗi phía. Gom cùng loại và cùng timestamp tại đúng vị trí, nhấp cụm lọc trong 1 ms để chọn từng ID. Các mốc quá gần có thể che nhau ở mật độ cao, toàn bộ ID vẫn có trong danh sách. Tie-break theo record_id chỉ để hiển thị. Event thiếu thời gian có danh sách riêng. Query có time bounds trả unknown_time=NOT_CHECKED.

## 4. Contract và quyền

POST /api/explorer, operation Timeline. Ví dụ truy vấn đã thử

```json
{"operation":"Timeline","source_event_type":"http_request","from_ms":1640995200000,"to_exclusive_ms":1645747200000,"bucket_ms":604800000,"timezone":"UTC","limit":10,"offset":0}
```

Thêm bucket là chỉ số từ 0 để đọc một trang với cùng tham số. Có thể lọc source_id và scope trong registry và replay plan của environment. Backend tự tra class_uid từ SOURCE_TYPES. Một subtype mỗi request. Từ chối danh sách nhiều class, class tự khai, target và environment do client gửi. Không nhận seed hoặc role tùy ý. Hướng theo Entity vẫn ở Activities và Related Entities. timezone là nhãn hiển thị, không tác động điều kiện epoch.

Dùng cùng contract cho histogram và trang vì FindEvents không có neo bucket, biên exclusive và cùng guard cho lát cắt index. Response version graph-visualization-1.0.0 có context, selection, read_ms lúc hoàn tất, anchor_ms, bucket_ms và biên hữu hiệu. EXACT_HISTOGRAM trả counts, total và complete. EVENT_PAGE trả events theo timestamp rồi ID, total của bucket lần đọc mới, next_offset và complete riêng. Backend kiểm hết bucket trước phân trang. EMPTY được phân biệt với BUDGET và UNAVAILABLE. 422 cho input sai, 413 nếu JSON quá 8 MiB sau serialize.

Giữ guard local của Explorer, binding, writer lock, scope, ACK, fingerprint và provenance. _project đọc occurrence nội bộ cho integrity, không trả neighborhood trong histogram hoặc trang. Không dùng authority Explorer để bổ sung Workspace. REQUEST_TRANSACTION chỉ áp dụng một request. Policy hash và generation không làm revision. Áp dụng lại để đọc mới. Không giữ transaction xuyên HTTP.

## 5. Selection và Add

Brush cập nhật tại chỗ. Query chỉ chạy khi Áp dụng, mở bucket hoặc chuyển trang. Đổi điều kiện hủy request và xóa selection preview. Event mới trong query chỉ xem trước, cho phép mở Inspector. Đã có trên graph thì có nút focus. Chỉ Add gọi luồng GE.03 với pin và ResolveEvidence trên S ∪ Δ. Giữ giới hạn 1.000 node / 3.000 liên kết và rollback. Không gắn Entity phụ. Xóa và clear vô hiệu hóa commit muộn.

## 6. Kiểm thử và ảnh

- Python đã pin chạy pytest test_graphrag*.py và test_int09*.py, SOC_TEST_ISOLATED_NEO4J=1. 186 passed trong 260,54 giây. Hai test mới chạy riêng sau đó đạt 2/2, tổng 188 test khác nhau. Cảnh báo Starlette TestClient deprecated. Không chạy toàn bộ pytest ngoài phạm vi.
- Fixture thuần và mock kiểm [0,10), [10,20), sát hai biên, trùng mốc, loại missing, sai request và response quá lớn. Fixture Docker biệt lập kiểm nhiều quan hệ, source/scope, BUDGET, sửa fingerprint và mất ACK. Sau khi xóa một Event trong fixture, histogram trước đó là 2 và trang đọc sau còn 1 dù policy hash giống nhau. Mất ACK trả UNAVAILABLE. Không kiểm riêng mọi kiểu insertion. Không ghi Neo4j vận hành.
- Frontend npm run typecheck và npm run lint đạt. Node --experimental-strip-types --test tests/ge02-state.test.mjs tests/timeline.test.mjs đạt 7/7. Có kiểm trùng ID, rỗng, đơn, cùng timestamp, thiếu thời gian, tỷ lệ phút/giờ và đổi ngày UTC/Asia Ho Chi Minh.
- Chrome chạy scripts/ge02_browser.mjs với hub 78 Event, host_scope intranet_server, Vite 5200 và API thử nghiệm 8016. Đã chạy lại sau tối ưu. Search hai thứ tự, overlay, Related Entities, witness, hủy khi xóa, canvas và query đều đạt. Dùng delay ở harness để kiểm response sai thứ tự. EvidenceWorkspace H02 đóng băng giữ 9 node và 3 cạnh. Không gọi provider. Ảnh local trong data nằm ngoài Git.

![Timeline trong đồ thị](../data/ge05-canvas.png)
![Timeline theo truy vấn](../data/ge05-query.png)

## 7. Hiệu năng và giới hạn

Canvas trong Chrome headless, Vite dev, fixture Event cách nhau một phút, đo mount component đến khi có đủ hàng và qua frame kế. 5 Event mất 79 ms, 1.000 Event mất 504 ms. Trước khi tái sử dụng Intl.DateTimeFormat và thay nút focus từng hàng bằng button HTML, lần đo lần lượt 154 ms và 3.243 ms. Không đo chi phí ingest hoặc tải Cytoscape trong phép này. Không suy ra p95.

Docker Neo4j biệt lập dùng fixture GE.04 gồm 31 hồ sơ sync/ACK (30 SSH, 1 Audit) và 20.000 Event tạo tải ngoài cửa sổ không có ACK. Cửa sổ 2 ms, bucket 1 ms. Cả 30 SSH cùng timestamp, counts [30,0]. Ba trang 10 Event cho đúng 30 ID distinct theo thứ tự, khớp oracle. Truy vấn rộng trả BUDGET.

| Phép đo | Candidate index | Contributor | Occurrence xác minh | DB hits | Thời gian primitive | Byte HTTP |
|---|---:|---:|---:|---:|---:|---:|
| Histogram 2 cột | 31 | 30 | 90 | 3.461 | 318,3 ms | 741 |
| Trang đầu bucket 0 | 31 | 30 | 90 | 3.461 | 193,7 ms | 18.141 |

PROFILE trên _rows ghi NodeIndexSeek 94 hits theo environment/class/time, các bước lọc ID, tải Event, tổng bậc và occurrence qua NodeUniqueIndexSeek lần lượt 247, 1.260, 90, 1.770. Không bao gồm mọi thao tác binding hoặc SQLite. Đo thời gian một lần không PROFILE, byte từ TestClient riêng. Mỗi trang xác minh lại bucket. Giới hạn tối đa 200 cột, 10.000 candidate trước lọc subtype và tổng bậc 10.000, 1.000 Event đóng góp, trang tối đa 50. Giới hạn JSON không chặn mọi chi phí bộ nhớ trung gian. Không tạo index mới.

## 8. Điều kiện GE.06

Đạt hai luồng trên replay. Chưa kiểm tải đồng thời, một triệu Event, 20.000 contributor đều có ACK, mọi múi giờ/DST và mọi trình duyệt. Chưa có snapshot ổn định giữa các request. Giữ ràng buộc này khi chuyển GE.06. Không triển khai persistence, AI, suy diễn nguyên nhân, thay schema hay chuyển process. Cần nạp lại source khi chạy cổng mặc định.
