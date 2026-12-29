# GE.01 — Graph Explorer Architecture & Capability Audit

**Đề xuất mở rộng trang /graph thành workspace điều tra trên Cytoscape hiện có.** Việc cần làm đầu tiên là tách kết quả tìm kiếm tạm thời khỏi tập bằng chứng do người điều tra giữ lại. Sau đó nối các thao tác chọn node, xem Event trung gian và timeline vào cùng tập tham chiếu. Chỉ lưu trạng thái điều tra trong SQLite. Neo4j tiếp tục cung cấp projection của bằng chứng.

Phạm vi khảo sát là working tree trên `experiment/quality02b`, HEAD `fdb6994`. Các file đang làm việc có thay đổi ngoài HEAD, nên hash này chỉ định mốc Git. Đã đọc source, catalog SQLite ở mode=ro, metadata index Neo4j, PROFILE trên MATCH, các trang và aggregate qua reader thật. Không chạy ingestion, rebuild, migration, LLM hay browser. Nhận xét UI dựa trên source. Các phần đề xuất bên dưới chưa triển khai.

## 1. Kiến trúc đang chạy theo source

```mermaid
flowchart TD
  Layout[React Router / MainLayout] --> GE["/graph · GraphExplorerPage"]
  Layout --> AI["/graphrag · GraphRAGPage"]
  GE --> Hook[useGraphExplorer / graphState]
  Hook --> Canvas[GraphCanvas · Cytoscape]
  Hook --> Proxy["Vite /api/explorer"]
  Proxy --> Local["Explorer FastAPI riêng · mặc định 8010"]
  Local --> Q[GraphQueryService]
  Local --> Bundle[EvidenceRetrievalService / EvidenceInspector]
  Bundle --> Q
  AI --> W["FastAPI chính · /api/v1/graphrag/query"]
  W --> C[ContextCatalog / GraphRAGRuntime]
  C --> QU[QU / coordinator]
  QU --> R[Retrieval theo Authority]
  R --> Q
  R --> P[Projection / Workspace serializer]
  P --> EW[ResponsePanel / EvidenceWorkspace]
  EW --> Canvas
  EW --> G[Workspace archive grant]
  G --> Bundle
  Q --> RR[RuntimeEvidenceReader]
  RR --> KG[(Neo4j · Event → Entity)]
  RR --> DB[(SQLite · registry / sync ACK / archive)]
  Bundle --> DB
```

**Hai API có ranh giới quyền khác nhau.** `backend/src/soc_graphrag/main.py:78` mount GraphRAG. Explorer được tạo riêng bởi `scripts/run-graph-explorer.py` với database, target, policy và replay plan đã pin. `frontend/vite.config.ts:5` proxy đúng context, overview và query tới loopback. Có cả UI tĩnh /explorer/ do API riêng mount. Trang React /graph là nơi nên phát triển. Khi thêm route, cần định tuyến tương ứng ở dev và môi trường đóng gói. Không mặc định API chính đang phục vụ /api/explorer.

### Frontend và thành phần tái sử dụng

Đường dẫn tương đối dưới `frontend/src/`.

| File / chức năng | Hành vi quan sát và cách dùng lại |
|---|---|
| `app/router.tsx`, `app/routes.ts`, `layouts/MainLayout.tsx` | Hai route lazy trong cùng shell. Giữ /graph, dùng investigation ID trong route hoặc query string để mở lại. |
| `features/graph-explorer/GraphExplorerPage.tsx:24`, `components/AggregatedOverview.tsx`, `OverviewGroupPanel.tsx` | Overview theo nhóm loại, Explore theo bản ghi. Node nhóm chỉ để drill-down. Canvas ánh xạ source=record_id, target=entity_id, label=type. |
| `features/graph-explorer/hooks/useGraphExplorer.ts:83` | find, addEvent, addEntity, expand, correlate, remove, clear, changeView và AbortController. find có thể replace graph, changeView gọi clear. Duy trì graph điều tra riêng khỏi preview và trạng thái tìm kiếm. |
| `components/GraphSearchPanel.tsx`, `GraphSearchResults.tsx`, `GraphDetailsPanel.tsx` trong feature trên | Tìm Event/Entity, limit 25, điều hướng offset, chi tiết và correlation. Thêm hành động chọn nhiều, lọc role và mở witness theo nhóm. |
| `features/graph-explorer/graphState.ts:13` | addEvidence sao chép Map rồi kiểm tra endpoint, xung đột rel_id và trần 1.000 node/3.000 cạnh. removeNode dọn cạnh kề. Tận dụng merge nguyên tử, thêm kiểm tra pin trước khi ghi đè node cùng ID. |
| `shared/components/graph/GraphCanvas.tsx:177`, `graphTypes.ts`, `graphStyles.ts`, `GraphToolbar.tsx`, `GraphLegend.tsx` | Cytoscape.js, CoSE/preset, zoom, fit và cập nhật theo revision. Tap chọn một node hoặc cạnh, boxSelectionEnabled=false. Cần selection theo tập, giữ focus độc lập, đọc/khôi phục vị trí và viewport sau drag. |
| `shared/components/graph/graphLayouts.ts:7` | timelinePositions sắp theo time rồi ID, khoảng cách cố định 124, lane riêng cho thiếu giờ. timelineLabel dùng locale trình duyệt. Khoảng cách trên canvas chưa đo thời lượng. |
| `shared/api/explorer.api.ts`, `shared/components/evidence/EvidenceInspector.tsx`, `EventSubgraph.tsx` | explore/getSubgraph kiểm version, environment, target và một số ràng buộc seed. Tái dùng mở chi tiết, archive, subgraph. |
| `features/graphrag/components/ResponsePanel.tsx`, `EvidenceList.tsx`, `EvidenceWorkspace.tsx` | Map citation code sang reference, chọn evidence, dựng canvas và mở Inspector có pin/grant. Thêm Add Evidence dùng reference đã resolve. |
| `features/graphrag/hooks/useGraphRAG.ts:64`, `api/graphragApi.ts`, `types/graphragTypes.ts` | runQuestion gửi câu hỏi, mode, environment, source_ids rỗng và cloud approval. Chưa truyền selected_objects. Phải hiển thị selection và xác nhận phạm vi gửi cloud trước khi dùng cầu nối. |

### Backend, provenance và sáu operation

Đường dẫn tương đối dưới `backend/src/soc_graphrag/`. `api/graph_explorer.py:46` định nghĩa request phân biệt bằng operation, cấm field lạ. FindEvents, FindEntities, GetEvent, GetSubgraph, ExpandEntity, CorrelateEvent và InspectEvidence đi qua POST /api/explorer. GET /context và /overview nằm dưới cùng prefix. Giới hạn trang 1–50, mặc định 20. Observed IP/account cần source hoặc scope. GetSubgraph tối đa 50 record_ids và 50 entity_ids, cấm ID trùng trong mỗi danh sách.

| GraphRAG | Primitive trong modules/graphrag/graph_retrieval | Explorer hiện có |
|---|---|---|
| Search | graph.py find_events, _selection, EventFilter | FindEvents, lọc trước khi phân trang. Nhãn quan sát chưa chứng minh identity. |
| Entities | reader.py EntitySearch và reader kế thừa find_entities | FindEntities hỗ trợ type, value, scope. QU dùng bốn kiểu, schema Explorer còn nhận URL. |
| Traverse | graph.py expand_entity, reader.py _path | ExpandEntity lấy Event distinct theo seed và role. GetEvent cho occurrence. Filtered Traverse giữ seed và vai trò, kết quả là Event. Cạnh lưu theo Event → Entity. |
| Correlate | knowledge_graph/retrieval_v21.py correlate và reader.py | CorrelateEvent có EC.01, EC.02, EC.03-O. EC.03, EC.04, EC.05 có trạng thái thiếu điều kiện dù schema nhận tên. Cặp canonical có hướng seed/match, rule và outcome. |
| Aggregate | graph.py:369 aggregate_events, QU aggregate_upstream | Có group theo entity_id và role bên dưới. ExplorerRequest chưa expose aggregate. QU chỉ expose một phần và distinct tập upstream. |
| Inspect | reader.py Inspect, evidence.py EvidenceRetrievalService, inspector.py EvidenceInspector, storage.py EvidenceDataAccess | GetEvent và InspectEvidence cho record_id. Đọc Entity qua seed và ExpandEntity. Chưa có hydrate hàng loạt theo đúng tập ID. |

`modules/knowledge_graph/runtime_retrieval_v21.py:18` kiểm binding target, database và SQLite owner, chặn sync chưa xác định, giữ target lock lúc đọc. `graph.py:553` xác minh ACK trong graph_projection_state, policy, compatibility, fingerprint toàn neighborhood, chiều và occurrence. `evidence.py` giới hạn bundle 8 MiB, `storage.py` giới hạn 32 raw references. Inspector giữ trách nhiệm xác minh raw/normalized. SQLite còn lưu registry, normalized_events, normalized_event_raw_refs, raw_records, graph_sync_jobs và items. Trong 15 bảng quan sát chưa có bảng investigation.

Explorer local dùng GraphQueryService theo environment, projection version và scope status, gồm cả MISSING_SCOPE. `modules/graphrag/graph_retrieval/reader.py:119` bổ sung allowlist nguồn, scope và trusted time, mặc định 128 calls, 4.000 lượt đọc có instrumentation và 30 giây. Các counter chỉ đếm đường đọc được bọc. API Explorer riêng dùng query_lock tuần tự và không tự nhận các budget này. Không dùng graph local rộng hơn để hoàn tất một citation đã bị giới hạn. Mỗi lần hydrate, group, mở witness hoặc export phải giao quyền hiện tại với phạm vi được phép của nguồn tham chiếu. Kiểm tra cả node trung gian, đích và contributor trước khi đếm.

## 2. Capability matrix

Supported đánh giá đường dùng hiện hành trong giới hạn đã nêu. Partial có primitive khả dụng nhưng thiếu một phần luồng. Missing cần chức năng mới trên đường Explorer.

| Nghiệp vụ | Trạng thái | Căn cứ và phần thiếu |
|---|---|---|
| Search & Add từng Event hoặc Entity | Supported | FindEvents/FindEntities và addEvent/addEntity. Search khác có thể thay graph hiện tại. |
| Tìm cạnh giữa các node đã chọn | Partial | GetSubgraph có seed nhưng lọc Event nối với bất kỳ Entity đã chọn rồi lấy cả neighborhood. Chưa có phép chỉ lấy cạnh giữa endpoints đã chọn hoặc common witness cho tất cả seed. |
| Explore Event | Supported | GetEvent, chi tiết, cạnh đã kiểm và Inspector. |
| Event Correlation | Supported | Có đối chiếu theo ba rule hoạt động. Thiếu giữ cặp theo investigation, cần trình bày riêng candidate và match. |
| Explore Entity Activities | Supported | ExpandEntity có role, time, page và seed. Đồng bộ page với phần graph đang thêm còn thiếu. |
| Tổng hợp Entity liên quan qua Event | Partial | aggregate_events với entity_id và group_role đã chạy được. Cần API/UI, bỏ self, phân biệt role, scope và Event distinct. |
| Event làm chứng cho từng nhóm Entity | Partial | expand_entity và _extended_selection có điều kiện Entity. Cần truy vấn giao đúng hai canonical ID và hai vai trò cùng bộ lọc, phân trang ổn định. |
| Timeline Analysis | Partial | Layout theo thứ tự có sẵn. Thiếu histogram theo thời lượng, brush, bucket drill-down, timezone và coverage của tập truy vấn. |
| Ask AI với selected context | Partial | `api/graphrag.py`, models.SelectedObject và service.run đã nhận tối đa 8 reference, xác minh trước QU. Chưa có kết nối UI. |
| Add Evidence từ GraphRAG | Missing | EvidenceWorkspace hiển thị được, chưa chuyển tập tham chiếu có kiểm quyền vào investigation. |
| Save, reopen, layout và notes | Missing | State React trong bộ nhớ. Chưa có API, revision, migration hoặc resolve pin khi mở lại. |

**Điểm cần sửa ở luồng UI.** Sau ExpandEntity, hook gọi thêm GetSubgraph với entity_ids và filters, không chuyển role, offset hay tập record_id của trang. Vì thế một trang danh sách có thể kéo cả neighborhood vào canvas. FindEvents trang đầu cũng dùng filters cho subgraph, các trang sau bỏ qua cập nhật graph. Nên để search trả preview, chỉ hydrate đúng tập người dùng yêu cầu. Tách ba loại coverage của trang, canvas và aggregate.

## 3. Kết quả kiểm tra chỉ đọc và scalability

Snapshot runtime local có 266 Event, 266 Event có record_time_ms, 266 bản ghi projection state theo target, 66 Entity có liên kết và 437 cạnh Event → Entity trong điều kiện reader. Năm degree cao nhất theo Event distinct là 78, 29, 26, 26, 18, đều là IPAddress. Độ lớn này đủ kiểm tra ngữ nghĩa trang và kế hoạch thực thi. Khả năng chịu tải ở hàng triệu Event chưa được đo.

SHOW INDEXES cho 19 index kg21 ONLINE. `resources/graph_schema/v2.1.cypher` có khóa duy nhất cho record_id, entity_id và rel_id theo 13 loại cạnh. Bốn range index theo environment cùng class/time, sensor/flow, Authentication host/time và Entity type/value. Không có index sắp theo time của riêng adjacency từng Entity.

Dùng `GraphQueryService._selection(EventFilter(), seed, None, extended=True)` nối EVENT_RETURN, EVENT_ORDER và `SKIP $skip LIMIT $take`, take=26 cho trang 25 cộng một hàng lookahead. PROFILE chỉ đo câu MATCH lấy trang, chưa bao gồm toàn bộ bước ACK, lock, serialization và frontend.

| Kiểm tra | Operator và số hàng thực đo | Ý nghĩa |
|---|---|---|
| Search trống | NodeByLabelScan 266 hàng, 267 DB hits ở scan. Filter 266, Top 26 | Trang nhỏ vẫn quét hết Event theo label với bộ lọc này. Chưa suy rộng plan cho mọi bộ lọc. |
| Expand IP offset 0 | NodeUniqueIndexSeek 1 hàng, 2 DB hits. Expand(All) 78 hàng, 80 hits. Distinct 78, Top 26 | Tìm seed nhanh, xử lý lân cận phụ thuộc degree. |
| Expand IP offset 50 | Cùng seek và expand 78, Top giữ 76 trước Skip còn 26 | Tăng offset làm tăng số hàng giữ để sắp xếp. |
| Reader expand_entity | Trang 25/25/25/3, next_offset 25/50/75/null, 78 ID riêng | Khớp COUNT 78 complete, 3 nhóm source_event_type. |
| visualization của chính seed | 78 Event, 81 node, 87 cạnh, complete=true | Nhiều hơn 25 Event mà UI yêu cầu trong một lần expand. |
| group_by=entity_id, include_entity_seeds=true | SOURCE_IP 1 nhóm/78 Event, chính seed. DESTINATION_IP 0 nhóm. OBSERVED_ON 1 nhóm/3 Event. HAS_ACCOUNT 1 nhóm/6 Event. | Count cấp truy vấn vẫn là 78 ở cả bốn phép. Dùng count theo nhóm cho drill-down và loại chính seed khi hỏi Entity khác. |

### Rủi ro cần quản lý

- `overview()` đếm tổng theo loại trên toàn tập. `visualization()` chạy OPTIONAL MATCH và COUNT DISTINCT trước LIMIT. Trần 1.000/3.000 và 8 MiB giới hạn phần trả về, chưa chặn công việc phía database. Tránh tự động chạy lại khi kéo timeline hoặc chuyển trang.
- `aggregate_events` đọc theo batch, mặc định tối đa 1.000 Event, trần 10.000 và 100.000 đóng góp/seed theo kiểm tra trong code. group_limit áp dụng sau khi gom nhóm. Vượt budget trả lỗi rõ hoặc observed coverage nếu thực sự có tập đã xác minh. Không phát exact count từ một mẫu. Correlation và detail có trần 1.000 candidate/occurrence tương ứng.
- Các trang sắp theo coalesce(record_time_ms, max_int), record_id. Lock bảo vệ từng lần đọc. Giữa các trang cần kiểm tra revision của snapshot. Cursor theo thời gian và ID giúp tránh offset sâu, vẫn có thể phải duyệt toàn adjacency. Đo lại PROFILE trên dữ liệu lớn trước khi đề xuất index hoặc cấu trúc lưu mới.
- Không tạo tích Descartes giữa mọi cặp Entity. Bắt đầu bằng seed, lọc Event được phép, gom theo scoped entity_id và vai trò. Tổng nhóm có thể vượt số Event vì một Event có nhiều endpoint. Xử lý riêng đóng góp theo record_id và occurrence theo rel_id.

## 4. Thiết kế đề xuất

### Frontend

Giữ Overview và Explore. Bổ sung investigation đang mở trong cùng trang, kết quả tìm kiếm ở panel trái, canvas trung tâm, chi tiết và witness bên phải, timeline bên dưới. Dùng selection theo tập ID cùng một focus cho Inspector. Chọn nhiều bằng Ctrl/Shift, hỗ trợ bàn phím và danh sách tương đương. Giữ local state cho hover, loading và preview. Lưu layout người dùng sau khi thả node, không lưu từng frame. Thay đổi filter chỉ ảnh hưởng preview trừ khi người dùng áp dụng vào graph.

Timeline có hai phạm vi rõ ràng, các Event đang có trên canvas hoặc tất cả Event khớp truy vấn được phép. Phạm vi thứ nhất tính tại client theo record_id duy nhất. Phạm vi thứ hai cần aggregate có budget bên server. Histogram bucket theo UTC, giao diện chọn múi giờ hiển thị. Brush khoảng [from,to) đồng bộ danh sách và highlight node. Đối với bộ lọc reader end_ms inclusive, dùng to−1 ms cho khoảng hợp lệ. Tách thiếu thời gian, giữ time_kind, không suy ra precision từ chuỗi. Không tự truy vấn lại mỗi lần mousemove.

### Backend và persistence

Giữ modular monolith. Đặt router investigation trong FastAPI chính để chia sẻ bootstrap, trusted catalog và Workspace. Tách lưu trạng thái vào module nghiệp vụ investigation nhỏ và repository SQLite sử dụng migration hiện hành. Reader và canonical rules dùng chung qua package Python. Giữ API local hiện tại trong thời gian chuyển caller. Không thêm bản sao KG, client Cypher, process hoặc LLM cho thao tác đồ thị.

| Bảng đề xuất | Trường chính và ràng buộc |
|---|---|
| investigation | id, title, target_id, environment_id, owner hoặc local workspace, revision, created_at, updated_at, viewport, layout_mode, timezone. Một graph gắn một target và environment. |
| investigation_node | investigation_id, kind, canonical_id, projection_pin cho Event, x, y, pinned, origin, added_at. Khóa ghép theo investigation, kind, ID. |
| investigation_link | investigation_id, kind, from_ref, to_ref, rel_id cho physical hoặc rule, version, outcome cho canonical. Khóa duy nhất theo occurrence hoặc cặp có hướng và phiên bản rule. Hai đầu phải ở cùng investigation. |
| investigation_note | id, investigation_id, subject_kind, subject_ref tùy chọn, text, revision, timestamps. Ghi chú do analyst tạo, hiển thị riêng với evidence. |
| investigation_origin | Tham chiếu item, nguồn nhập và giới hạn nguồn/scope/thời gian đã xác minh khi nhập. Chỉ dùng để thu hẹp phạm vi lúc đọc lại. Citation E1 chỉ có ý nghĩa cùng response tương ứng. |

Ghi một thay đổi graph, layout và revision trong cùng transaction SQLite. Dùng optimistic concurrency, khóa ngoại, chống thêm trùng và rollback toàn bộ batch khi xung đột. Xóa node khỏi investigation chỉ gỡ tham chiếu và các link liên quan. Không lưu raw log, bản sao Event, access token hoặc archive grant. Ghi chú có thể chứa dữ liệu nhạy cảm, cần giới hạn quyền xem và xử lý khi quyền đối tượng thay đổi. Workspace grant hiện hiệu lực 900 giây và khóa gắn tiến trình. Mở lại phải xác minh lại bằng chứng trước khi cấp quyền archive mới.

**Độ ổn định ID dựa trên công thức trong source.**

- `modules/normalized_storage/service.py:187` tạo UUIDv5 từ environment, source, processing_run_id và processing_unit_id. `modules/knowledge_graph/mapping_v21.py:235` dùng event_id làm record_id. Sync/rebuild cùng normalized record giữ ID theo công thức. Ingest lại đổi run/unit có thể đổi ID dù nội dung giống. So fingerprint để phát hiện projection thay đổi dưới cùng ID.
- `modules/knowledge_graph/schema_v21.py:128` băm version, environment, type, identity semantics, scope, kind và value. Cùng nhãn khác scope có ID riêng. Đổi scope provenance, chuẩn hóa hoặc version có thể đổi ID.
- `relationship_id:171` dùng version, record_id, role, field_path và target Entity ID. Đổi vị trí field hay mapping có thể đổi rel_id. Canonical pair là kết quả rule, cần xác minh lại hai Event và rule version. Không dùng internal Neo4j ID, nhãn hoặc tọa độ để nối lại.
- Khi load, phân biệt resolved, stale và unavailable. Trả unavailable chung cho thiếu quyền hoặc không tìm thấy để tránh lộ sự tồn tại. Chỉ hiển thị stale nếu hiện vẫn được phép biết đối tượng. Không tự ghép gần đúng. Chưa chạy rebuild hay re-ingest để đo tỷ lệ giữ ID do phạm vi chỉ đọc.

### API contract dự kiến

Các endpoint dưới đây là đề xuất, chưa đăng ký route. Trả coverage từng nhánh gồm complete, reason, returned, next_cursor, exact_count và observed_count nullable. Backend tự gắn authority, snapshot và budget. Cursor phải liên kết filter, role, seed, quyền và snapshot. Kiểm tra lại quyền mỗi lần dùng.

| API | Request và response |
|---|---|
| POST /api/v1/investigations, GET /api/v1/investigations/{id} | Tạo bằng title và environment hợp lệ. Khi mở trả revision, layout, refs và trạng thái resolve theo batch. |
| PATCH /api/v1/investigations/{id} | If-Match revision, add/remove refs, positions, notes và viewport. Trả revision mới hoặc 409 khi xung đột. Giữ mutation id để tránh ghi trùng khi gửi lại. |
| POST /api/v1/investigations/{id}/resolve | Event refs, Entity refs và link refs. Hydrate đúng tập, kiểm ACK, scope, pin, endpoint, giới hạn byte. Tái dùng khi Add Evidence. |
| POST /api/v1/investigations/{id}/relationships | mode=induced chỉ lấy cạnh vật lý giữa node đã chọn. mode=shared_events lấy Event trung gian nối các Entity theo yêu cầu, roles, time và cursor. Trả witness ID và cạnh có thật. Seed rỗng phải bị từ chối. |
| POST /api/v1/investigations/{id}/related-entities | seed_id, seed_role, related_role, filters, limit, cursor. Trả scoped Entity, distinct Event count, coverage. Drill-down qua shared_events với cặp ID và đúng hai role, cùng filters và snapshot. |
| POST /api/v1/investigations/{id}/timeline | Phạm vi, refs hoặc filters, from_ms, to_exclusive_ms, bucket_ms. Trả bucket, unknown_time, coverage và khóa drill-down. Giới hạn số bucket và số Event quét. |
| POST /api/v1/graphrag/query hiện có | Ask AI truyền question, mode, environment_id, cloud_approved và selected_objects. Event dùng kind=event, id, projection_fingerprint. Entity dùng kind=entity và id. Không tự cắt selection quá 8. |

Add Evidence lấy graph.nodes từ hai mảng graph.events và graph.entities, cạnh từ graph.relationships, cặp từ evidence có kind correlations. Resolve reference theo stage, kind và key trong cùng response. Kiểm lại canonical pair ở server trước khi thêm, từ chối endpoint thiếu quyền. Filtered traversal chỉ cho biết Event thu được từ seed theo role. Muốn hiển thị cạnh cần resolve occurrence thật. Với evidence aggregate chỉ lưu ghi chú hoặc tham chiếu truy vấn có provenance, không tạo Event giả.

## 5. Lộ trình và tiêu chí chấp nhận

| Bước | Phạm vi | Gate kiểm thử |
|---|---|---|
| GE.02 | Tách preview và canvas điều tra, multi-select, Search & Add, Explore Event/Entity | Đổi tab và trang không mất graph. Chỉ thêm item được chọn. Kiểm dedup, pin xung đột, endpoint thiếu, abort, trần 1.000/3.000 và rollback. |
| GE.03 | Resolve theo tập, induced edges, shared Events, canonical overlay | Cặp cùng nhãn khác scope không gộp. Đúng chiều Event → Entity, vai trò và occurrence. Loại unauthorized intermediate/destination, null scope, seed rỗng, cross-environment. EC.03-O vẫn là candidate. |
| GE.04 | Related Entity aggregation và witness drill-down | Đối chiếu COUNT DISTINCT theo record_id với union các trang trên snapshot cố định. Tái hiện seed 78, loại self, 3 OBSERVED_ON và 6 HAS_ACCOUNT. Test nhiều vai trò, duplicate edge và vượt budget. |
| GE.05 | Timeline đồng bộ canvas và tập query | Kiểm boundary, time tie, thiếu time, timezone, page trùng và brush. Tổng bucket cộng unknown khớp tập đủ. Partial luôn có lý do. |
| GE.06 | SQLite investigation, layout, notes và reopen | Round-trip, restart, hai editor sửa đồng thời, transaction lỗi giữa batch, đổi policy/target, stale pin, revoke source, archive grant hết hạn và re-ingest đổi ID. |
| GE.07 | Ask AI, Add Evidence và nghiệm thu tích hợp | Kiểm qua hai API, selection 0/1/8/9, hai nhánh độc lập, cloud guard, citation giả, source bị thu hồi và replay grant. Đo p50/p95, DB hits, bộ nhớ và thời gian render với hub lớn trên fixture riêng trước khi cam kết SLA. |

Ưu tiên nghiệm thu GE.02 bằng tiêu chí dễ quan sát nhất trên dữ liệu hiện có. Khi mở Entity 78 Event, người dùng thấy 25 hàng đầu, có thể thêm đúng số Event đã chọn và duyệt các trang tiếp theo mà graph điều tra không bị thay thế. Đây là điều kiện nền cho timeline, lưu investigation và nhập evidence từ chatbot.
