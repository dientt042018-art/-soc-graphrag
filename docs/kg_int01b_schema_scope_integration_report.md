# KG.INT.01B — Nghiệm thu Schema & Scope Integration

**Scope integration và hồi quy PASS. Kiểm tra catalog Neo4j hiện tại BLOCKED.** RuntimeScopeReader khớp ReplayScopeReader ở cả 266 Event DS.02. Neo4j đã cấu hình trả `ServiceUnavailable`, nên chưa đủ bằng chứng để chuyển đổi schema.

## Đối chiếu source

Đã đọc tài liệu KG.INT.01B và kiểm đủ bốn file trong gói. `init-graph-schema.py`, `runtime_scope.py` và tài liệu khớp từng byte. File test chỉ được sắp xếp lại import để Ruff sạch. SHA-256 của các module A–F, compiled OCSF và DDL v2.1 khớp bản đã nghiệm thu.

CLI schema giữ v1 là mặc định. Đường `--schema-version 2.1 --check` đọc danh tính database và catalog, kiểm version, định nghĩa, index sở hữu và trạng thái ONLINE. Fixture kiểm từ chối catalog v1 hoặc foreign, xung đột định nghĩa và database ID sai. Đường apply không được gọi trong lượt này. RuntimeScopeReader chỉ đọc normalized event đã commit cùng raw references và Source Snapshot lưu trữ. Reader yêu cầu proof khi có replay claim, giữ scope thiếu theo nghĩa quan sát và từ chối claim hoặc raw reference không hợp lệ. Compose, Data Pipeline và cấu hình lưu trữ giữ nguyên.

Script kiểm kê KG.INT.01A chưa có trong working tree. Đã khôi phục đúng file từ `KG_INT01A_Audit.zip` để chạy lệnh được yêu cầu. Ruff PASS trên ba file Python KG.INT.01B. Script A được giữ nguyên từng byte và có 5 finding sẵn trong gói gồm I001, F401 và 3 BLE001.

## Kiểm kê database cấu hình hiện tại

Đã chạy hai lệnh theo thứ tự, dùng Python trong `backend/.venv`.

```powershell
backend/.venv/Scripts/python.exe -B scripts/audit-kg-integration.py --database neo4j
backend/.venv/Scripts/python.exe -B scripts/init-graph-schema.py --database neo4j --schema-version 2.1 --check
```

| Hạng mục | Quan sát |
|---|---|
| Neo4j `127.0.0.1:7687/neo4j` | Cả hai lệnh trả exit 1 với `ServiceUnavailable`. Database ID, version, số node/cạnh, catalog và marker v1 chưa xác định |
| SQLite cấu hình | `data/metadata/soc-graphrag.sqlite3`. Có 1 environment, 1 client, 3 source và 3 binding |
| Catalog SQLite | Đã áp dụng 0001 và 0002. Catalog không khớp bộ migration hiện tại. Quick check OK, 0 vi phạm foreign key |
| Raw SQLite | 0 raw record, 0 receipt, 0 quarantine, 0 raw processing state |
| Normalized và synchronization SQLite | Các bảng normalized event, raw references, sync jobs, job items và projection state chưa tồn tại. Không có số đếm hàng hoặc trạng thái pending để báo |

Không gửi DDL hoặc khởi động dịch vụ. Catalog v1 chưa thể xác nhận. Trước chuyển đổi cần kiểm kê lại khi target kết nối được. Nếu có v1, cần ghi nhận database ID, catalog, node/cạnh, marker và mọi job/projection state liên quan, rồi bảo toàn dữ liệu và xác nhận phương án chuyển đổi trước apply.

## Đối chiếu scope

Chạy pipeline FIX.05E với 266 raw record DS.02, 17 binding đã đăng ký, Toolkit thật và SQLite tạm trong project. Cả 266 READY, STORED và HANDOFF. Replay trả 266 ALREADY_STORED, không phát sinh cảnh báo OCSF mới.

RuntimeScopeReader và ReplayScopeReader trả kết quả bằng nhau ở cả sáu trang và từng lần đọc theo ID. Đối chiếu đủ **266/266 VERIFIED_REPLAY_SCOPE, 83 Sensor Scope, 183 Host Scope và 87 Account Observation Scope**, gồm cùng handoff, raw evidence và cursor. SQLite snapshot trước và sau đọc khớp. Integrity và foreign-key checks PASS.

| Ca kiểm | Kết quả |
|---|---|
| Log mới không có archived scope | Fixture archive thật với normalized Event kiểm thử trả `MISSING_SCOPE / ARCHIVED_SCOPE_ABSENT`. Mapping preview giữ IP và account label, resolver chỉ trả fallback và không cấp Entity ID |
| Archived metadata sai | Fixture SQLite riêng bị từ chối với `ARCHIVED_SCOPE_OR_BINDING_MISMATCH` |
| Source claim sai partition | Fixture bị từ chối với `RAW_NOT_IN_DECLARED_PARTITION` |
| Raw reference có digest sai | Fixture bị từ chối với `RAW_REFERENCE_INTEGRITY_MISMATCH` |
| Archived replay claim không có plan/dataset | Một Event DS.02 thật bị từ chối với `REPLAY_SCOPE_PROOF_REQUIRED` |

## Hồi quy và phạm vi

**16/16 KG.INT.01B, 234/234 FIX.06A–F và 11/11 KG.08R.3 PASS**, gồm ca KG.08R.3 dùng dataset DS.02. Full pytest đạt **1.547 PASS, 61 FAIL, 61 ERROR, 13 SKIP và 803 subtest PASS**. Cả 122 lỗi khớp baseline về node ID và trạng thái. `git diff --check` PASS.

Không tạo Docker instance, không ghi database chính, không chuyển Graph Worker sang v2.1 và không triển khai KG.RUNTIME.01.

[JSON kiểm chứng](kg_int01b_schema_scope_integration_verification.json) · [Inventory chỉ đọc](kg_int01b_database_inventory.json)
