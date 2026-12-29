# GE.07 — AI Investigation Panel & GraphRAG Evidence Integration

## 1. Kết quả

Chrome chạy trên React dist, hai API local và Neo4j Docker biệt lập. Người dùng chọn Event trên canvas, mở Ask AI, gửi câu hỏi, mở citation, xác nhận nhập và lưu. Sang trang GraphRAG giữ lượt hỏi và context đang có. Lượt sau từ trang GraphRAG chọn một Event khác rồi chuyển về bản nháp để xác nhận. Save giữ hai origin Workspace. Dừng và dựng lại hai Uvicorn server trong cùng process fixture, đồng thời xoay khóa archive, vẫn mở lại đúng hai tham chiếu, không phát sinh lượt hỏi mới.

API riêng còn kiểm nhập physical path với hai endpoint, rel_id và pin. Lưu một phần path bị từ chối. Trường hợp canonical pair được kiểm ở cấp contract, chưa nghiệm thu một pair Workspace nhập xuyên trình duyệt. Cặp cần đúng rule, version, outcome, pin, và coverage canonical đầy đủ. EC.03-O giữ OBSERVATION_CANDIDATE.

## 2. Implementation Map

Đếm dòng vật lý trong file chạm tới, so với working tree đầu GE.07. Runtime 2225 → 2903 (+678). Kiểm thử 2553 → 2853 (+300). File mới có 0 dòng trước. Báo cáo và ảnh nằm ngoài phép đếm.

| File | Trước | Sau | Trách nhiệm và caller |
|---|---:|---:|---|
| `backend/src/soc_graphrag/infrastructure/migrations/0012_workspace_evidence.sql` | 0 | 13 | Mới. Manifest Workspace và staging receipt SQLite |
| `backend/src/soc_graphrag/modules/graphrag/evidence_exchange.py` | 0 | 171 | Mới. Membership có kiểu, xác minh origin trong scope và deadline |
| `backend/src/soc_graphrag/modules/graphrag/workspace.py` | 133 | 133 | Chiếu authority hữu hiệu và khóa path theo citation của lượt |
| `backend/src/soc_graphrag/api/graphrag.py` | 201 | 215 | Expected target trước provider và ghi manifest sau query |
| `backend/src/soc_graphrag/modules/investigation_graph/models.py` | 89 | 100 | Schema import và delta Save |
| `backend/src/soc_graphrag/modules/investigation_graph/repository.py` | 104 | 127 | Lưu staging receipt theo graph |
| `backend/src/soc_graphrag/api/investigation_graph.py` | 55 | 60 | POST import trên Explorer local |
| `backend/src/soc_graphrag/modules/investigation_graph/service.py` | 181 | 316 | Xác minh khi preview, Save và Open, giữ lineage |
| `frontend/src/features/graphrag/types/graphragTypes.ts` | 66 | 71 | Kiểu selection, authority và khóa nhập |
| `frontend/src/features/graphrag/api/graphragApi.ts` | 13 | 13 | Client Workspace dùng chung |
| `frontend/src/features/graphrag/hooks/useGraphRAG.ts` | 99 | 103 | Gửi câu hỏi, phê duyệt trong phiên và lịch sử tối đa 20 lượt |
| `frontend/src/features/graph-explorer/investigation.api.ts` | 17 | 20 | Kiểu evidence batch |
| `frontend/src/features/graph-explorer/hooks/useInvestigation.ts` | 206 | 221 | Quản lý receipt trong draft, thêm vào PATCH có revision |
| `frontend/src/features/graph-explorer/hooks/useGraphExplorer.ts` | 237 | 253 | Merge nguyên tử, hạn chế đường đọc local với origin Workspace |
| `frontend/src/features/graphrag/components/ImportEvidence.tsx` | 0 | 15 | Mới. Chọn rõ một mục evidence đã publish |
| `frontend/src/features/graphrag/components/EvidenceWorkspace.tsx` | 87 | 92 | Dùng chung actions và Inspector theo grant của lượt |
| `frontend/src/features/graphrag/GraphRAGPage.tsx` | 72 | 79 | Dùng session đã mở và handoff bản nháp |
| `frontend/src/features/graph-explorer/components/InvestigationAI.tsx` | 0 | 70 | Mới. Panel Ask AI, chips và phạm vi |
| `frontend/src/features/graph-explorer/components/EvidenceImport.tsx` | 0 | 58 | Mới. Preview count, Add/Xác nhận vào draft |
| `frontend/src/app/router.tsx` | 43 | 67 | Giữ cả hai view trong phiên và truyền handoff trong bộ nhớ |
| `frontend/src/features/graph-explorer/GraphExplorerPage.tsx` | 184 | 234 | Hợp nhất panel, target và canvas |
| `frontend/src/features/graph-explorer/graphAI.css` | 0 | 7 | CSS AI panel |
| `frontend/vite.config.ts` | 72 | 73 | Proxy loopback cho cả dev và dist preview |
| `backend/tests/test_int09a_data_access.py` | 282 | 282 | Cập nhật expectation catalog |
| `backend/tests/test_payload_decoder.py` | 563 | 563 | Cập nhật expectation catalog |
| `backend/tests/test_raw_persistence.py` | 608 | 608 | Cập nhật expectation catalog |
| `backend/tests/test_source_persistence.py` | 343 | 343 | Cập nhật expectation catalog và bảng mới |
| `backend/tests/test_investigation_graph.py` | 135 | 135 | Kiểm migration từ catalog GE.05 |
| `backend/tests/test_graphrag_security.py` | 622 | 765 | Fixture API, Neo4j và Chrome trên bản build |
| `backend/src/soc_graphrag/modules/graphrag/graph_retrieval/reader.py` | 366 | 374 | Transaction timeout và tùy chọn không retry cho bridge |
| `scripts/ge07_browser.mjs` | 0 | 106 | Mới. Browser hai chiều và restart |
| `backend/tests/test_evidence_exchange.py` | 0 | 51 | Mới. Kiểm membership, loại dữ liệu và giới hạn selection |
| `frontend/src/features/graphrag/components/TurnContext.tsx` | 0 | 18 | Mới. Hiển thị context từng lượt ở cả hai giao diện |

## 3. Pipeline, selection và conversation

Cả hai giao diện gọi POST /api/v1/graphrag/query bằng cùng client. Body giữ mode, source_ids, scope, time và thêm expected_target_id để phát hiện target đổi trước provider. Selected objects có tối đa 8 phần tử. Event có canonical record_id và projection_fingerprint. Entity mang canonical scoped ID. Inspector của coordinator kiểm từng seed trước QU. UI yêu cầu bỏ bớt chip khi vượt 8. Canvas, ghi chú và archive không đi kèm chỉ vì mở panel. Source, scope và thời gian điều tra được chọn riêng, không kế thừa bộ lọc preview. Người dùng chủ động phê duyệt Cloud trong phiên và bấm Gửi. Browser fixture thấy 0 request query trước Gửi.

Session SPA giữ tối đa 20 lượt. Mỗi lượt giữ câu hỏi, selection, authority hữu hiệu, response ID và citation theo response. Workspace xử lý từng câu độc lập. Open in GraphRAG dùng cùng bộ nhớ SPA, không truyền JSON hoặc grant trong URL. Draft Explorer giữ nguyên khi chuyển giữa hai trang. Hủy dừng chờ cập nhật UI. Không đo việc provider có ngừng xử lý khi trình duyệt abort. Lỗi hoặc lượt hết hạn vẫn hiển thị câu trả lời đã có.

## 4. Bridge và authority

Migration 0012 thêm workspace_evidence_manifest và investigation_import. Workspace ghi manifest do pipeline sở hữu vào cùng SQLite được runtime binding xác minh. Explorer gọi verifier trong package Python. Không có HTTP vòng giữa hai process. Manifest không lưu câu trả lời hay raw data. Mỗi response UUID có keys gồm stage, kind và key. Path sử dụng mã citation riêng để tránh hai đường chung occurrence đầu tiên đè nhau. Manifest tồn tại 15 phút để chọn evidence mới.

POST /api/explorer/investigations/{id}/import nhận response_id và một danh sách evidence có kiểu, tối đa 8. UI hiện chọn từng mục trong EvidenceWorkspace. Request trả batch để xem trước, cùng mã staging receipt gắn đúng graph. Đường preview ghi receipt tạm, không sửa tài liệu điều tra hay tăng revision. Add chỉ merge vào draft. PATCH của GE.06 chịu trách nhiệm Save, revision, transaction và retry. Target, environment, generation và owner binding kiểm lại từ server. Host local giữ guard hiện có.

Verifier kiểm catalog nguồn còn active, scope gốc còn cấp, giới hạn thời gian và fingerprint. Entity cần occurrence được quyền đọc. Path giữ đủ đầu mút và đúng rel_id, role. Endpoint redacted hoặc scope_eligible=false bị loại trước tạo manifest. Canonical pair dựa vào scoped Correlate, kiểm output đầy đủ, rule, version, outcome và pin cả hai phía. Aggregate hiển thị như thống kê trong lượt hỏi. Bản nhập chỉ mang physical edge đã chứng minh từ evidence đã chọn. Đường ResolveEvidence local của canvas loại các ID Workspace khỏi lần đọc local khi thêm node khác.

## 5. Origin qua Save và Open

Save nhận mã staging do server cấp, giải lại manifest đã chọn và so sánh đủ node/link trước commit. Không nhận authority/origin khai từ browser. Nếu tham chiếu mới từng được staging ở graph này, bỏ receipt không tạo đường lưu local. Một tham chiếu local có trước vẫn giữ dấu vết lineage khi thêm origin Workspace. Khi reopen, ưu tiên tái xác minh phạm vi Workspace đã lưu. Nếu nhiều origin có cùng ID, lỗi ở một origin giữ ID đó khỏi canvas. Các cạnh và overlay mất đầu mút cũng bị giữ khỏi canvas.

Tài liệu giữ authority gốc, binding generation, response reference, evidence keys, canonical references và pin. Mã archive và process key không vào tài liệu. Hết hạn manifest chỉ cản chọn bằng chứng mới, không làm mất origin đã lưu. Việc mở dùng catalog và verifier hiện hành. Source thu hồi không hiển thị node và giữ reference khi lưu tiếp. Tài liệu cũ thiếu workspace_origins vẫn mở theo GE.06. EvidenceWorkspace trong lượt gốc mở chi tiết qua grant Workspace. Node Workspace mở từ bản lưu chỉ hiển thị sự tồn tại của origin, cần quay về lượt được cấp grant để đọc archive. Bản lưu không cấp lại grant.

## 6. Host bản build

- Chạy API Workspace loopback theo cấu hình hiện hành, và Explorer launcher với database, target, policy, replay plan và dataset đã pin. Explorer áp migration trên SQLite chung.
- Trong frontend chạy npm.cmd run build. Đặt SOC_API_PORT và SOC_EXPLORER_PORT tương ứng hai process rồi chạy node node_modules/vite/bin/vite.js preview --port 4173. Cấu hình preview bind 127.0.0.1 và giữ guard Host, Origin, Sec-Fetch-Site cho Explorer. Proxy Workspace giữ Host của frontend để guard cùng nguồn hoạt động.
- Nghiệm thu dùng preview 4207 với API fixture 8018 và 8019. SPA deep link mở investigation đã lưu. Host static Explorer cũ nằm ngoài bản nghiệm thu.

## 7. Kiểm thử

- Suite chọn lọc GraphRAG, INT09, CRUD và migration đạt 356 passed, 1 skipped dành cho Chrome opt-in. Chạy bổ sung sau thay đổi authority và path gồm 16 passed, có giao với suite trước. Neo4j Docker ghi chỉ trên fixture. TypeScript, ESLint, build React và 7 test frontend đạt. Vite có cảnh báo kích thước bundle.
- API kiểm target sai, response hoặc evidence key giả, kiểu aggregate, field origin giả, vượt kích thước selection, pin, Save thiếu receipt, retry, Save thiếu endpoint, expires, source thu hồi và reopen. Fixture thuần kiểm redacted endpoint, path sai cấu trúc, pair thiếu coverage và count không import. Giới hạn Workspace kiểm 0, 1, 8, 9 và Event thiếu pin.
- Browser GE.02–GE.06 hồi quy đạt. Browser GE.07 opt-in đạt cả hai hướng, Save, Open in GraphRAG giữ lượt, và deep link sau khi dựng lại hai API fixture. Browser dùng Scripted cho cả hai câu hỏi, một call QU mỗi câu, 0 token do fixture, câu trả lời theo evidence. Chưa chạy live DeepSeek cho payload GE.07. Không có chi phí provider thực tế cho phép nghiệm thu này.
- Chưa có nghiệm thu nhập canonical pair end-to-end, reopen với 12 origin phức tạp, hay archive của origin đã hết hạn qua trình duyệt. Regression archive/fallback hiện có nằm trong suite backend. Không suy rộng độ trễ hay năng lực tới môi trường nhiều người dùng.

![Ask AI trên bản build](../data/ge07-ai.png)
![Xác nhận nhập một mục](../data/ge07-import.png)

## 8. Hiệu năng và giới hạn

| Phép đo trên bản build fixture | Giá trị |
|---|---:|
| Ask A HTTP với Event seed | 1.184–3.479 ms |
| Ask A pipeline | 1.095–3.285 ms, 1 call scripted, 20 Neo4j reads, 7 ACK reads |
| Ask B pipeline | 235–364 ms, 1 call scripted, 17 Neo4j reads, 6 ACK reads |
| Preview và merge A | 641–872 ms, một Event |
| Save A | 138–224 ms |
| Reopen API sau restart | 170–514 ms, khoảng 2,7 kB, hai Workspace refs |

Reopen và bridge chia deadline xác minh 12 giây cho các thao tác đọc theo origin. Scoped verifier có trần 40 operation, 800 lượt đọc tính theo instrumentation hiện có và transaction Neo4j có timeout theo thời gian còn lại. Driver cầu nối không tự retry giao dịch. Thời gian lấy kết nối, SQLite, serialize và xếp hàng tại lock có chi phí riêng. Các số trên ghi một vài lần chạy, chưa đo p95. Mỗi graph giữ tối đa 12 origin, staging tối đa 24 lượt chọn khác nhau, mỗi batch tối đa 8 refs. UI thêm một citation mỗi lần. Quyền nhập lại cần manifest còn hạn. Bản đã lưu vẫn dùng origin cũ theo quyền hiện hành. Với path/pair, hãy giữ đủ các đầu mút khi lưu lần đầu. Sau Save có thể gỡ đầu mút như thao tác GE.06.
