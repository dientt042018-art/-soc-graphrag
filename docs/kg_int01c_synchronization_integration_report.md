# KG.INT.01C — Nghiệm thu Synchronization Integration

**PASS về implementation, fixture và kiểm kê live chỉ đọc.** Neo4j chính có catalog v2.1 chính xác và SQLite có đủ migration 0001–0010. Projection và recovery trên database chính vẫn `NOT_RUN`, thuộc KG.INT.01D.

## Source audit

Đã đọc tài liệu và đối chiếu đủ chín file trong gói. Sáu file khớp từng byte. Ba file được chỉnh để đạt Ruff gồm `test_kg_int01c.py` giữ fixture bằng alias cục bộ, `update-knowledge-graph.py` sắp xếp import và `audit-kg-integration.py` chỉ bắt các nhóm lỗi dự kiến để giữ kết quả kiểm kê từng kho. Không đổi runtime projection hoặc test baseline.

SHA-256 của Schema v2.1, Mapping Engine, Entity Resolver, Projection, synchronization replay, correlation rules, RuntimeScopeReader, compiled OCSF và DDL khớp bản đã nghiệm thu. Data Pipeline, Compose và migration giữ nguyên.

- `GraphSyncService` v1 thay đúng ba điểm gọi compatibility pin bằng hook. AST sau khi đưa ba call site về dạng cũ và bỏ hook trùng bản Git. Hook mặc định vẫn gọi pin v1. Runtime subclass đưa pin v2.1 vào tạo job, khởi tạo và kiểm khi chạy lại.
- `EvidenceReader` cũ chuyển scope, validation và budget sang hook với giá trị mặc định giữ nguyên. 24 test FIX.06F PASS. `RuntimeEvidenceReader` dùng override riêng cho Event có hoặc thiếu replay scope và kiểm ACK.
- CLI `update-knowledge-graph.py` dùng `RuntimeSyncService` và worker hữu hạn hiện có. Parser chỉ chấp nhận schema 2.1, từ chối 1.0.0 trước khi mở database. `init-graph-schema.py` mặc định v2.1 ở CLI và giữ tùy chọn v1 tường minh. Không gọi lệnh tạo hoặc chạy job live.

## Runtime integration trên fixture

Dùng SQLite thật có migration hiện hành, normalized Event tổng hợp và Neo4j driver double hỗ trợ transaction. Ca KG.08R.3 riêng dùng 266 raw record DS.02 thực tế với normalized fixture. Các ca này không thực thi Cypher ghi hoặc runtime retrieval trên Neo4j chính.

| Kiểm tra | Kết quả |
|---|---|
| Ba bảng SQLite hiện có | Job và membership dùng `graph_sync_jobs`, `graph_sync_job_items`. ACK dùng `graph_projection_state`. Không thêm migration hoặc Journal riêng |
| Durable intent và ACK | Kết nối SQLite thứ hai đọc được item `PROJECTING` và desired fingerprint trước managed write. Post-commit readback xảy ra trước ACK. ACK khớp fingerprint đã đọc lại |
| Rollback và recovery | Kiểm mô phỏng rollback, mất phản hồi sau commit, lỗi ACK và `SystemExit` trước ACK. Mở lại service từ cùng SQLite, xác nhận cùng fingerprint và tránh ghi trùng. Không có hard-kill hệ điều hành tại C |
| Retry và conflict | Retry budget lưu qua lần chạy lại, hết budget chặn write thêm. Graph khác intent bị từ chối trước ACK |
| Vượt giới hạn 266 | Fixture ghi 267 Event và một marker. Đo được 801 lần đọc riêng từng Event, đúng ba lần mỗi Event. Đọc ở offset 265 trả hai Event. Full audit graph là lệnh `verify-target` riêng |
| RuntimeEvidenceReader | Từ chối khi có intent chưa giải quyết, ACK có fingerprint sai hoặc graph bị sửa. Kiểm target/policy và fingerprint tính lại từ Event cùng các cạnh liên quan |
| Ownership | Marker v2 pin database, owner SQLite và policy. Fixture từ chối database ID sai, từ chối marker v1 ở runtime, và xác nhận reader v1 từ chối marker v2 |
| Scope và membership | Event thiếu scope giữ observation và không có cạnh. Claim sai làm fail item riêng. Event đến sau lúc chốt membership vào job kế tiếp |

## Kiểm kê live chỉ đọc

Hai lệnh chạy bằng Python tại `backend/.venv`. Kết quả inventory giống nhau ở hai lượt kiểm tra.

| Hạng mục | Quan sát |
|---|---|
| Neo4j | 5.26.34 Community tại `127.0.0.1:7687/neo4j` |
| Database ID | `D3476FF96A48F1AA899E368362DEEEBFAB68D9564D41DF714E5EB9924034ADC1` |
| Catalog v2.1 | 15 uniqueness constraint, 4 RANGE index độc lập, 19 managed index ONLINE. Hai LOOKUP index mặc định nằm ngoài số này. CLI xác nhận **0 DDL submitted** |
| Dữ liệu Neo4j | 0 node, 0 relationship, 0 marker v1, 0 marker v2 |
| SQLite chính | `data/metadata/soc-graphrag.sqlite3`. Đủ 10 migration và khớp checksum. Quick check OK, 0 lỗi foreign key |
| Archive và sync | 0 raw/normalized event. Ba bảng sync đều có 0 hàng. Registry hiện có 1 environment, 1 client, 3 source và 3 binding |

Audit có năm thông báo Neo4j về các label/property chưa xuất hiện trên graph trống. Cả hai lệnh trả exit 0. Không tạo marker, job, container, workspace hoặc migration. Live runtime projection, recovery và retrieval trên graph có dữ liệu vẫn chưa chạy.

## Hồi quy

- **277/277 PASS**, gồm 16 KG.INT.01C, 234 FIX.06A–F, 16 KG.INT.01B và 11 KG.08R.3.
- Ruff PASS trên tám file Python. `git diff --check` PASS.
- Full pytest **1.563 PASS, 61 FAIL, 61 ERROR, 13 SKIP và 803 subtest PASS**. 122 ca FAIL/ERROR khớp baseline theo node ID và trạng thái. Không có lỗi mới.

[JSON kiểm chứng, catalog và inventory](kg_int01c_synchronization_integration_verification.json)
