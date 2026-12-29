# GE.04 — Entity Exploration & Evidence Drill-down

## 1. Kết quả

Đạt luồng chức năng trên bản thử nghiệm. Chọn Entity → Related Entities → chọn hướng và khoảng thời gian → Xem nhóm → Xem bằng chứng → đánh dấu Event → Thêm bằng chứng. Không truy vấn tự động khi kéo node. Activities vẫn dùng ExpandEntity. Không tạo node tổng hợp, không ghi vào KG và không gọi AI.

Trên IP host_scope của intranet_server có 78 Event, 6 Event xác thực nối đến một Account, 3 trong số đó có cạnh OBSERVED_ON tới Device. Lần thêm thứ nhất chọn hai Event, canvas từ một IP lên **4 node / 4 cạnh**. Lần sau thêm một Event khác ở trang hai, giữ Account cũ và đạt **5 node / 6 cạnh**. Các Event không chọn không lên canvas.

Thử nghiệm local dùng frontend 5198 và API 8014 để giữ nguyên các tiến trình trước. Nếu dùng cổng mặc định cần nạp lại Explorer từ source hiện tại. Không chuyển router, không sửa bootstrap sản phẩm.

## 2. Implementation Map

So với working tree GE.03 ngay trước khi sửa, đếm dòng vật lý gồm dòng trống. Chỉ tính file chạm tới, không tính ảnh hoặc báo cáo. Runtime **2.245 → 2.571 (+326)**, kiểm thử **895 → 1.072 (+177)**.

| File | Trước | Sau | Trách nhiệm, thay đổi và caller |
|---|---:|---:|---|
| `backend/src/soc_graphrag/modules/graphrag/graph_retrieval/exploration.py` | 0 | 55 | Mới. Danh mục cố định và gom nhóm thuần dùng bởi service, API context. Không chứa Cypher. |
| `backend/src/soc_graphrag/modules/graphrag/graph_retrieval/graph.py` | 748 | 800 | GraphQueryService._activity_ids, related_entities, _project, shared_events. Dùng lại verifier cho Explorer. |
| `backend/src/soc_graphrag/api/graph_explorer.py` | 326 | 354 | Contract, danh mục, validation và dispatch local. |
| `frontend/src/features/graph-explorer/graphState.ts` | 70 | 73 | Chặn merge khác rule_version cho overlay trùng khóa. |
| `backend/tests/test_graphrag_security.py` | 420 | 538 | Fixture Docker riêng, integrity và PROFILE. |
| `frontend/src/shared/api/explorer.api.ts` | 175 | 213 | Kiểu API, đối chiếu lựa chọn và environment cho hook. |
| `frontend/src/features/graph-explorer/hooks/useGraphExplorer.ts` | 178 | 222 | Giữ group/witness riêng, hủy, Back, xác minh cả hai cạnh khi Add. |
| `frontend/src/features/graph-explorer/components/GraphDetailsPanel.tsx` | 128 | 154 | Đổi Activities/Related Entities và lọc theo template. |
| `frontend/src/features/graph-explorer/GraphExplorerPage.tsx` | 144 | 148 | Chọn preview, loading và điều phối panel. |
| `frontend/src/features/graph-explorer/components/RelatedResults.tsx` | 0 | 69 | Mới. Danh sách nhóm và trang witness, không chứa truy vấn. |
| `frontend/src/features/graph-explorer/graphExplorer.css` | 134 | 141 | Kiểu nút nhóm và giới hạn phần đầu panel. |
| `frontend/tests/ge02-state.test.mjs` | 73 | 75 | Regression phiên bản overlay. |
| `scripts/ge02_browser.mjs` | 179 | 212 | Mở rộng nghiệm thu GE.02 và GE.03 trong Chrome. |
| `backend/tests/test_int09e_graph_explorer.py` | 223 | 247 | Request âm và nhóm nhiều occurrence. |
| `frontend/src/shared/components/graph/GraphCanvas.tsx` | 342 | 342 | Tăng khoảng cách node mới ở Explore sau khi thấy IP chồng lên Event trong ảnh nghiệm thu. |

## 3. Danh mục và oracle

Mỗi dòng là một hướng, không đảo ngầm role. Trên snapshot chỉ đọc, oracle Cypher ghép hai cạnh từ **cùng** Event theo class, role, environment và scope, loại trùng seed. Với mỗi hướng chọn một seed có nhiều nhóm nhất, duyệt nhóm và witness theo trang 2 phần tử. Tất cả ID distinct khớp oracle từng nhóm. Cột cuối là tổng số lượt Event trong các nhóm của seed mẫu, không phải tổng Event toàn miền. Seed mẫu có thể khác IP hub ở mục 1.

| Template | Seed → Entity đích | Role seed / đích | Nhóm | Lượt |
|---|---|---|---:|---:|
| account_ip | Account → IP | HAS_ACCOUNT / SOURCE_IP | 1 | 6 |
| account_device | Account → Device | HAS_ACCOUNT / OBSERVED_ON | 1 | 3 |
| device_account | Device → Account | OBSERVED_ON / HAS_ACCOUNT | 1 | 7 |
| device_ip | Device → IP | OBSERVED_ON / SOURCE_IP | 1 | 7 |
| ip_account | IP → Account | SOURCE_IP / HAS_ACCOUNT | 3 | 6 |
| ip_device | IP → Device | SOURCE_IP / OBSERVED_ON | 1 | 3 |
| flow_dest | IP nguồn → IP đích | SOURCE_IP / DESTINATION_IP | 5 | 10 |
| flow_src | IP đích → IP nguồn | DESTINATION_IP / SOURCE_IP | 2 | 7 |
| ip_dns | IP → Domain | SOURCE_IP / QUERIES_DOMAIN | 3 | 10 |
| dns_ip | Domain → IP nguồn | QUERIES_DOMAIN / SOURCE_IP | 1 | 4 |
| dns_answer | Domain → IP trong phần trả lời | QUERIES_DOMAIN / DNS_ANSWER_IP | 4 | 4 |

Sáu hướng đầu dùng Authentication 3002, hai hướng Flow dùng NetworkActivity 4001, ba hướng cuối dùng DNSActivity 4003. Chỉ kết luận cùng quan sát trong Event. Không suy ra cùng phiên, chủ sở hữu, phân giải DNS hay CNAME. Không tạo cạnh từ host scope. Không đưa HTTP → Domain vào danh mục.

## 4. API, authority và freshness

GET /api/explorer/context thêm templates với class, nhãn, loại hai đầu, role, meaning và event_types từ SOURCE_TYPES. POST /api/explorer dùng body sau cho nhóm.

```json
{"operation":"RelatedEntities","seed_id":"<digest>","template_id":"ip_account","filters":{"source_event_type":"ssh_login_accepted"},"limit":10,"offset":0}
```

Thêm related_id là digest đích để lấy witness. Cùng template và filters. Ngoài source_event_type chỉ cho phép start_ms, end_ms, biên bao gồm, theo giờ địa phương nhập vào UI. Không có mặc định 24 giờ. Không nhận role, count, witness ID, target hay quyền do client tự khai. Từ chối template sai, self, sai loại Event hoặc field lạ. Mỗi request độc lập, dựng lại role và class từ danh mục. Không cần state nhóm ở server. Client kiểm selection trả về và target/environment. Thay điều kiện tạo truy vấn mới và bỏ lựa chọn cũ.

Quyền Explorer local tiếp tục qua loopback, query_lock, RuntimeEvidenceReader._read, binding và lock của target, scope token, ACK, policy, compatibility, fingerprint và kiểm tra occurrence. Không đi qua authority của Workspace, không thay đổi sáu operation LLM. Generation kiểm tra quyền sở hữu target, không tăng theo từng mutation. REQUEST_TRANSACTION chỉ áp dụng một lần đọc. Không dùng target_id, policy hash hay timestamp làm revision. Không giữ transaction xuyên trang.

Nhóm trả EXACT_GROUPS, complete=true cho phép đếm đã xác minh, event_count của seed theo filter, group_count, groups, offset và next_offset. Key nhóm là entity_id trong một role cố định. Dùng tập record_id để loại lặp, loại self, sort giảm theo count rồi theo canonical ID. first_ms/last_ms để null nếu thiếu mốc. EMPTY chỉ sau kiểm tra, khác với unsupported, BUDGET hoặc UNAVAILABLE. Không xuất số 0 thay cho thất bại. limit 1–50, offset 0–10.000, UI 10 nhóm hoặc 5 witness mỗi trang, response tối đa 8 MiB.

## 5. Đường bằng chứng

_selection chọn Event theo seed, class, role và filter. aggregate_events cũ hỗ trợ entity_id nhưng không đồng thời trả cả hai mốc và thực thể qua cùng phép đếm, scan theo adjacency không thích hợp cho hub. GE.04 giữ nguyên primitive đó, dùng chung _seed, _event_rows và _project để kiểm tra toàn bộ occurrence trước khi tính nhóm. Không dùng các nhóm làm bằng chứng trực tiếp.

SharedEvents giao hai danh sách ID distinct có thứ tự, _resolve xác minh trang cần trả, đối chiếu từng role và giữ rel_id. DISTINCT_EVENT_PAGE mô tả riêng trang witness. Đọc lại có thể thấy dữ liệu khác. Back giữ trang nhóm và bộ lọc đã đọc. Đổi seed/template/bộ lọc xóa preview liên quan, dùng AbortController. Add đưa Entity đích và chỉ các Event đã chọn qua ResolveEvidence trên S ∪ Δ, kiểm pin, hai role, revision và giới hạn GE.03 trước commit. Không tạo cạnh bắc cầu. Overlay cùng rule/seed/match khác phiên bản bị từ chối, không ghi đè.

## 6. Kiểm thử và browser acceptance

- Backend Python đã pin, pytest test_graphrag*.py và test_int09*.py với SOC_TEST_ISOLATED_NEO4J=1 đạt **176 passed** trong 103,33 giây. Một cảnh báo deprecation Starlette TestClient. Sau khi bổ sung đo HTTP trong test hub, chạy lại riêng test_ge04_hub đạt 1/1, không cộng vào 176.
- Đã kiểm tra validate payload, scope khác nhau cùng value, occurrence lặp và Event nhiều nhóm bằng fixture, loại self, role đảo chiều, khoảng rỗng, authority khác environment/target, seed và đích sai scope, contributor bị sửa fingerprint, pin cũ, vượt budget, overlay version. Thay đổi fingerprint giữa hai lần đọc chỉ trên Docker biệt lập khiến lần đọc lại trả UNAVAILABLE, không trả count.
- npm run typecheck, npm run lint đạt. Node --experimental-strip-types --test tests/ge02-state.test.mjs đạt 5/5. EvidenceWorkspace dùng H02 đóng băng trong Chrome có 9 node / 3 cạnh.
- Chrome headless với API thật qua scripts/ge02_browser.mjs <IP-hub> "<nhãn scope>" 5198. Hồi quy 25 dòng đầu, thêm 3 + 2 trên 78, tìm kiếm khác giữ canvas, kiểm tra hủy và xóa khi chờ. Search độc lập cả hai thứ tự cùng rel_id. EC.03-O nét đứt, xác minh và xóa overlay đúng. GE.04 kiểm tra trang witness 5 + 1, Back, thêm một phần ở cả hai trang, giữ nguyên khi về Activities. Duyệt nhiều trang nhóm đã kiểm qua API với limit=2, chưa có bài Chrome riêng cho nhóm trên 10 dòng.
- Không gọi LLM. Tất cả ghi fixture ở Neo4j tạm và SQLite thử nghiệm. Ảnh local có dữ liệu vận hành, nằm ngoài Git.

![Nhóm Account của IP](../data/ge04-groups.png)
![Witness sau khi thêm hai Event](../data/ge04-witness.png)

## 7. PROFILE và hiệu năng

Đo PROFILE từng Cypher đi qua GraphQueryService._rows, cộng dbHits theo cây operator. Không gồm binding, SQLite hoặc các tx.run nội bộ ngoài _rows, đặc biệt _verified_record của aggregate cũ. Vì vậy số hits không phải tổng physical reads, không suy ra hệ số tăng tốc từ tỷ lệ đó. Thời gian là một lượt gọi Python riêng không PROFILE, gồm kiểm tra runtime. Byte là JSON kết quả primitive qua json.dumps, kích thước HTTP đo riêng. Không phải phân vị latency.

### Replay vận hành, hub 78 Event

| Đường đo | Candidate và xác minh | DB hits | ms | Byte |
|---|---|---:|---:|---:|
| aggregate_events cũ, group entity_id | 6 contributor | 779 | 146,4 | 897 |
| related_entities ip_account | 6 contributor, 15 occurrence | 1.121 | 40,7 | 724 |
| SharedEvents trực tiếp | 6 và 9 ID, xác minh 5 Event / 13 occurrence | 1.156 | 89,8 | 14.701 |
| Witness theo template | Cùng trang 5 Event / 13 occurrence, trả 10 cạnh | 1.156 | 77,8 | 14.701 |

NodeUniqueIndexSeek theo seed, Expand(All), Filter rồi kiểm tra Event và occurrence. Trang witness đi cùng đường SharedEvents, không coi chênh lệch thời gian một lượt là cải thiện. JSON API local sau parse và serialize gọn lần lượt 1.169 và 14.634 byte cho nhóm và trang witness.

### Neo4j 5.26.34 biệt lập, bậc trên 20.000

Test test_ge04_hub giữ 30 SSH và 1 Audit qua sync thử nghiệm. Thêm 20.000 Event và cạnh SOURCE_IP **chỉ làm tải ngoài cửa sổ**, không có ACK, không dùng chúng làm contributor. Đây là thử nghiệm chọn lọc theo bậc chứ không phải 20.000 hồ sơ đã ingest đầy đủ. Lát cắt cùng millisecond có 31 candidate trước lọc loại, 30 SSH sau lọc. Toàn bộ 30 qua xác minh thật. Ba trang 10 witness không trùng, hợp ID bằng count 30 trên fixture cố định.

| Đường đo | Kết quả | DB hits | ms | Byte primitive |
|---|---|---:|---:|---:|
| aggregate_events theo adjacency | 30 contributor sau lọc | 161.467 | 477,6 | 891 |
| Guard SharedEvents khi không có class_uid | Dừng sau seed và degree như GE.03 | 17 | Xem HTTP | Không có tập kết quả |
| Nhóm theo index | 31 → 30, 90 occurrence | 3.818 | 172,8 | 726 |
| Witness trang 1 | Hai phía 30 và 30, xác minh 10 Event / 30 occurrence | 2.093 | 152,6 | 26.319 |
| Trang 2 | 10 / 30 | 2.093 | 77,1 | 26.320 |
| Trang 3 | 10 / 30 | 2.093 | 77,2 | 26.327 |

TestClient HTTP riêng, gồm envelope và serialization. SharedEvents có thời gian và loại SSH nhưng không có class_uid trả BUDGET 418 byte / 43,8 ms. RelatedEntities rộng trả BUDGET 421 byte / 36,8 ms. Truy vấn nhóm hẹp FOUND 1.259 byte / 79,5 ms. Witness trang 1 MORE 25.899 byte / 75,5 ms. Không lấy lỗi budget làm số 0.

Kế hoạch hub lớn dùng index sẵn có kg21_event_scope_class_time (environment_id, class_uid, record_time_ms), PROFILE ghi NodeIndexSeek 94 hits cho 31 candidate. Sau đó dùng canonical ID và NodeUniqueIndexSeek kiểm tra role, rồi xác minh toàn bộ occurrence của contributor hoặc trang. Có hai chặn trước khi mở rộng từ Event, tối đa 10.000 candidate trong lát cắt class/time và tổng bậc của chúng tối đa 10.000. LIMIT 10.001 để phát hiện vượt trần. Phải có class và cả hai mốc. Nếu lát cắt quá rộng dù một loại Event hiếm thì vẫn từ chối. Seed nhỏ tiếp tục dùng đường theo bậc ≤10.000.

aggregate_events giữ mặc định 1.000 Event, trần scan 10.000 và giá trị 100.000. Nhóm mới giới hạn 1.000 Event, 10.000 occurrence và tối đa 50 nhóm trả về mỗi trang. Resolve canvas giữ giới hạn 1.000 node, 3.000 liên kết gồm overlay, kiểm tra lại toàn S ∪ Δ và giới hạn byte 8 MiB.

## 8. Giới hạn và điều kiện GE.05

Đạt kiểm chứng chức năng và lát cắt hẹp trên fixture bậc cao. Chưa đo một triệu Event, hub có mọi hồ sơ được ACK, tải đồng thời, latency p95 hoặc dữ liệu liên tục thay đổi. Phân trang vẫn tính lại hai phía, kiểm tra lại group và witness theo transaction riêng. Không có chứng minh về hợp nhiều trang trên dữ liệu thay đổi. Không bổ sung cache hay index mới.

Có thể chuyển GE.05 trong phạm vi replay với điều kiện tiếp tục giữ authority, pin, phân biệt nhóm và bằng chứng, báo giới hạn khi hết budget, và không coi policy hash là snapshot. Persistence, CRUD, timeline mới, AI panel, Add Evidence từ GraphRAG và migration API chưa triển khai trong GE.04.
