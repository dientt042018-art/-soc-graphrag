# GE.06 — Investigation Graph Persistence & CRUD

## Kết quả và host API

Explorer local sở hữu CRUD. Launcher đã nhận target_id, replay plan, database ID và policy pin do người vận hành cấu hình. Router dùng trực tiếp GraphQueryService với lock và guard loopback hiện có. FastAPI chính tiếp tục phục vụ Workspace. Phạm vi giao diện đã kiểm là /graph React qua proxy loopback của Vite. Bản static Explorer và Vite preview hiện chưa định tuyến CRUD.

Thử nghiệm dùng API 8017, frontend 5201 và SQLite riêng. Reader chỉ đọc Neo4j replay. Chrome mở lại 7 node, 8 cạnh vật lý, một overlay EC.03-O, ghi chú, vị trí, viewport, timezone và khoảng Timeline. API đã được khởi động lại trên cùng SQLite. Hai editor từ cùng revision cho một lần ghi và một phản hồi 409. Editor xung đột giữ bản nháp.

## Implementation Map

Dòng vật lý trong các file đã chạm, so với working tree đầu GE.06. Runtime 2.427 → 3.313 (+886). Kiểm thử 2.667 → 2.996 (+329). Báo cáo và ảnh nằm ngoài phép đếm.

| File | Trước | Sau | Thay đổi và caller |
|---|---:|---:|---|
| `backend/src/soc_graphrag/infrastructure/migrations/0011_investigation_graph.sql` | 0 | 19 | Migration SQLite và khóa ngoại receipt |
| `backend/src/soc_graphrag/modules/investigation_graph/models.py` | 0 | 89 | Validation tài liệu, view, refs và delta |
| `backend/src/soc_graphrag/modules/graphrag/graph_retrieval/graph.py` | 835 | 878 | Hydrate qua verifier hiện tại, kết quả theo ref |
| `backend/src/soc_graphrag/modules/investigation_graph/repository.py` | 0 | 104 | SQLite repository, revision và receipt |
| `backend/src/soc_graphrag/modules/investigation_graph/service.py` | 0 | 181 | Ghép delta, xác minh, lọc kết quả resolve |
| `backend/src/soc_graphrag/api/investigation_graph.py` | 0 | 55 | HTTP CRUD và dịch lỗi |
| `backend/src/soc_graphrag/api/graph_explorer.py` | 391 | 399 | Gắn router vào host local |
| `scripts/run-graph-explorer.py` | 60 | 67 | Migration và dựng repository từ tham số đã pin |
| `frontend/vite.config.ts` | 72 | 72 | Proxy Vite loopback |
| `frontend/src/shared/components/graph/graphTypes.ts` | 9 | 11 | Kiểu vị trí/viewport |
| `frontend/src/shared/components/graph/GraphCanvas.tsx` | 342 | 365 | Capture và phục hồi Cytoscape |
| `frontend/src/features/graph-explorer/hooks/useGraphExplorer.ts` | 224 | 237 | Thay graph và hủy preview của phiên trước |
| `frontend/src/features/graph-explorer/components/Timeline.tsx` | 153 | 155 | Timezone và brush đi cùng view |
| `frontend/src/features/graph-explorer/investigation.api.ts` | 0 | 17 | Client CRUD |
| `frontend/src/features/graph-explorer/hooks/useInvestigation.ts` | 0 | 206 | Vòng đời, dirty state và URL |
| `frontend/src/features/graph-explorer/components/InvestigationPanel.tsx` | 0 | 89 | CRUD, ghi chú và hộp thoại rời bản nháp |
| `frontend/src/features/graph-explorer/GraphExplorerPage.tsx` | 159 | 184 | Điều phối canvas và Timeline |
| `frontend/src/features/graph-explorer/graphExplorer.css` | 154 | 157 | CSS panel |
| `frontend/src/shared/components/graph/GraphToolbar.tsx` | 28 | 28 | Đổi nhãn bố cục cũ |
| `backend/tests/test_investigation_graph.py` | 0 | 135 | API fixture, rollback, conflict và phép đo giới hạn |
| `scripts/ge02_browser.mjs` | 290 | 346 | Chrome GE.02–06 |
| `backend/tests/test_graphrag_security.py` | 582 | 622 | Neo4j fixture round-trip |
| `backend/tests/test_int09a_data_access.py` | 282 | 282 | Cập nhật phiên bản catalog |
| `backend/tests/test_payload_decoder.py` | 563 | 563 | Cập nhật phiên bản catalog |
| `backend/tests/test_raw_persistence.py` | 608 | 608 | Cập nhật phiên bản catalog |
| `backend/tests/test_source_persistence.py` | 342 | 343 | Cập nhật bảng và catalog |
| `scripts/ge06_reopen_browser.mjs` | 0 | 97 | Chrome sau restart và xóa bản sao |

## SQLite, API và transaction

Migration 0011 thêm investigation_graph và investigation_mutation. Tài liệu JSON trong một hàng chứa các map node, link và note theo ID, view và metadata. Workspace local định danh owner. Mọi SQL lọc theo owner, environment và target đã cấu hình. Dịch vụ kiểm hai endpoint thuộc cùng bản lưu, chống trùng ID và dọn link/note khi người dùng gỡ node. Khóa ngoại SQL dùng cho receipt. Xóa bản lưu kéo theo receipt của đúng graph.

Tài liệu lưu kind, canonical ID, fingerprint của Event, tọa độ, rel_id với các đầu mút, rule và version, ghi chú, pan, zoom, layout, view, timezone và khoảng brush. Payload evidence, raw log, archive grant và histogram nằm ngoài tài liệu. Ghi chú render bằng text, tối đa 100 mục và 4.000 ký tự mỗi mục. Giới hạn title 120, tài liệu UTF-8 1 MiB, request 2 MiB, 1.000 node và 3.000 link. Tọa độ có miền hữu hạn.

Prefix /api/explorer/investigations.

| Method và suffix | Contract |
|---|---|
| GET /?offset= | Tối đa 50 metadata, thứ tự updated_ms giảm dần rồi ID |
| POST / | Create với UUID từ client và title, cùng UUID có thể thử lại |
| GET /{id} | Metadata và revision |
| GET /{id}/resolve | View, vị trí và bằng chứng đã xác minh, ghi chú được phép và trạng thái tham chiếu |
| PATCH /{id} | Delta có expected_revision, mutation_id, node/link bổ sung, ghi chú và danh sách xóa |
| POST /{id}/delete | Xóa bản lưu khi revision khớp |

PATCH kiểm evidence mới trước write transaction, rồi đối chiếu revision trong BEGIN IMMEDIATE. Ghi header, JSON, revision và receipt cùng transaction. Receipt giữ 100 revision mới nhất cho mỗi graph. Thử lại đúng mutation và payload trả revision đã commit. Dùng lại mutation ID với payload khác hoặc revision cũ trả 409. Xác minh Neo4j và SQLite dùng hai transaction riêng. Khi save lỗi, UI giữ bản nháp. Đổi tên và bố cục dùng các node đã thuộc bản lưu và không đọc lại KG.

## Resolve và mở một phần

Service hydrate một lần qua RuntimeEvidenceReader._read và _project. ACK, fingerprint, policy/compatibility, canonical ID, scope và target binding vẫn áp dụng. Pin khác sau khi xác minh projection hiện tại cho trạng thái stale. Không khả dụng gộp thiếu và ngoài quyền. Thiếu runtime hoặc vượt ngân sách đi vào unchecked. Link vật lý chỉ hiện sau khi rel_id và hai đầu mút khớp bản lưu. Overlay kiểm đúng pair đã lưu, pin của cả hai Event, version và coverage từ canonical reader. Giới hạn 12 truy vấn canonical khác nhau theo seed/rule mỗi lần. Link chưa xác minh chỉ hiện số lượng. Evidence lớn hơn 8 MiB trả metadata, ghi chú đồ thị và trạng thái chưa kiểm.

UI cho phép gỡ tham chiếu chưa resolve bằng thao tác rõ ràng. PATCH bảo toàn các ID vắng trong canvas nếu người dùng chưa yêu cầu gỡ. Ghi chú node chưa resolve vẫn nằm trong bản lưu. Layout, ghi chú đồ thị và metadata vẫn dùng được khi KG tạm dừng. Inspector local đọc lại archive hiện hành bằng canonical ID và đối chiếu pin. Browser sau restart đã kiểm raw ordinal 0 và traceability VERIFIED. Grant Workspace có cơ chế riêng.

ID trong query URL mở lại đúng bản. Chuyển bản lưu hủy Search cũ, reset preview và dựng lại Timeline. Viewport đã lưu được áp dụng trong bước khởi tạo canvas để tránh bố cục tự động ghi đè. Hộp thoại đổi graph có Lưu và chuyển, Bỏ thay đổi, Ở lại. Browser cảnh báo tải lại khi dirty.

## Kiểm thử

- Suite kết hợp GraphRAG, INT09, migration và CRUD với fixture SQLite và Neo4j biệt lập cho 350 test đạt và 3 assertion catalog cũ chưa cập nhật lúc collection. Cả ba sau đó được sửa và đã qua phép chạy lại nhóm migration, INT09a, raw và decoder gồm 183 test đạt. Hai tập test có giao nhau.
- Các bài CRUD mới kiểm nâng từ 0010, retry sau mất phản hồi, duplicate, xung đột, rollback khi ghi receipt thất bại, 1.000 refs, lưu bố cục khi mở một phần và xóa đúng phạm vi. Fixture Neo4j từ chối pin giả, giữ pin/rel_id khi mở lại và giữ reference sau khi xóa Event trong fixture rồi đổi metadata. CRUD vẫn hoạt động với reader không khả dụng.
- TypeScript, ESLint và 7 frontend test đạt. Chrome GE.02–05 đạt, gồm Search, Related Entities, overlay, Timeline và add. EvidenceWorkspace H02 đóng băng đạt 9 node / 3 cạnh.
- Chrome GE.06 kiểm New, Save, reload, note, vị trí, pan/zoom, chuyển view và xung đột hai editor. Sau restart API, Chrome đối chiếu ResolveEvidence, mở Inspector local, lưu và phục hồi timezone/khoảng brush, mở bản sao khi Search cũ đang bị giữ chậm rồi xóa bản sao. Bản gốc giữ nguyên Event và overlay. Bằng chứng trong preview chưa Add không trở thành tham chiếu.
- Ghi fixture chỉ dùng SQLite riêng và Neo4j Docker biệt lập. Neo4j replay vận hành dùng read-only.

![Đồ thị điều tra sau reload](../data/ge06-open.png)
![Timeline của đồ thị đã lưu](../data/ge06-timeline.png)

## Số đo

Mỗi dòng là một HTTP request. Không dùng lần đo đơn lẻ làm p95.

| Phép đo | Trường hợp | ms | Byte request / response |
|---|---|---:|---:|
| List metadata | local, nhiều bản lưu thử nghiệm | 18 | 0 / 462 |
| Get metadata | 7 node, bản sao | 16 | 0 / 146 |
| PATCH layout và tên | 7 node, metadata/layout-only | 33 | 1.364 / 14 |
| PATCH refs và cạnh vật lý | 7 node / 8 cạnh, một ResolveEvidence | 143 | 3.140 / 14 |
| GET resolve | 7 node / 8 cạnh / một overlay, một hydrate + một canonical read | 211–399 | 0 / ~15.100 |
| List metadata | fixture 1.000 refs, mock reader | 17,9 | 0 / 103 |
| Get metadata | fixture 1.000 refs | 19,8 | 0 / 128 |
| PATCH layout | fixture 1.000 refs | 83,6 | 119.883 / 14 |
| PATCH bổ sung | fixture 1.000 refs, mock reader | 73,4 | 119.865 / 14 |
| Resolve trạng thái unchecked | fixture 1.000 refs, mock reader | 36,9 | 0 / 95.491 |

Hydrate node dùng một lần đọc batch và trần 10.000 occurrence GE.03. Tối đa 12 canonical calls riêng có ngân sách của reader. Chưa đo Neo4j với 1.000 Event có ACK, cạnh tại trần 3.000 hay tải đồng thời nhiều người dùng.

## Điều kiện GE.07

Bản local replay đã kiểm Save, reopen sau restart, conflict và partial load. Cần giữ ranh giới authority khi nối Workspace. CRUD trong Vite preview hoặc bản static cần tích hợp host tương ứng trước khi công bố hỗ trợ. Chưa có bài chạy riêng cho re-ingest nhiều lần hoặc phiên bản rule thay đổi trên dữ liệu thật. Bản SQLite và ảnh kiểm thử nằm trong data, ngoài Git.
