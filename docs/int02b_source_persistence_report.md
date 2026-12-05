# INT.02B – Source Persistence

## Kết quả và preflight

**Migration 0001 đã áp dụng thành công vào DB SOC sau khi xác minh backup.** Năm bảng Source Registry vẫn trống. Dữ liệu kiểm thử chỉ được ghi vào các file SQLite riêng.

- Workspace `D:\soc-graphrag`, nhánh `main`, HEAD `7829eb26db8e51deb0c77de24aa99f5a3ff74858` là checkpoint INT.01. Ban đầu index trống, file đã track sạch và `.gitignore copy` là file untracked duy nhất. File đó được giữ nguyên. Cuối lượt, index vẫn trống và working tree có các file INT.02B liệt kê bên dưới.
- Đã rà AGENTS, README, ba báo cáo INT.01, Settings, bootstrap, SQLite adapter, manifest và lock. C-E3 và C-E4 vẫn được theo dõi ở INT.04.
- SQLite runtime `3.54.1`, đường dẫn hiệu lực `D:\soc-graphrag\data\metadata\soc-graphrag.sqlite3`. Trước migration, DB đã ở WAL, `user_version=0`, schema rỗng và chưa có runner. Probe chỉ đọc độc lập trả `foreign_keys=0` và `busy_timeout=5000`, là giá trị riêng của connection probe. Sau migration, đo qua factory ứng dụng được `journal_mode=wal`, `foreign_keys=1`, `synchronous=2 (FULL)` và `busy_timeout=2000`.

## Migration và schema

| Mục | Bằng chứng |
|---|---|
| Version và tên | `1`, `source_registry` |
| SHA-256 file SQL | `d5be1fd0af7562f794b14c338725670edc0796e196c1cfe9a8c9ddcc45a764d9` |
| Applied at | `2026-12-05T09:26:08.489Z` trong `schema_migrations` |
| Xác nhận writer | Không có tiến trình API, Worker hoặc migration đã biết, và không có listener cổng 8000. CLI giành được `BEGIN IMMEDIATE` trước khi backup. |
| Backup trước migration | `data/backups/soc-graphrag-before-0001-20261205T092608Z-3608cd81.sqlite3`, tạo bằng SQLite Backup API và có `integrity_check=ok`. Kiểm lại backup ở chế độ chỉ đọc xác nhận schema trước migration. Backup được Git ignore. |
| Sau migration | Đúng 5 bảng nghiệp vụ và 1 bảng history. `foreign_key_check` không trả vi phạm, `integrity_check` trả `ok`, số bản ghi mỗi bảng nghiệp vụ bằng 0. |

| Bảng | Khóa và ràng buộc | Index bổ sung được xác minh |
|---|---|---|
| `schema_migrations` | Version nguyên dương là PK. Tên, checksum SHA-256 và applied_at đồng bộ với DDL trong cùng transaction. | — |
| `environments` | ID là PK, tên bắt buộc, description nullable, trạng thái ACTIVE/DISABLED. | — |
| `ingestion_clients` | ID là PK, FK environment, tên và client type bắt buộc, UNIQUE (client_id, environment_id). | `ingestion_clients_by_environment` |
| `data_sources` | ID là PK, FK environment, UNIQUE (source_id, environment_id), JSON hợp lệ dạng object mặc định `{}`, hint nullable. | `data_sources_by_environment` trên (environment_id, source_id) |
| `source_bindings` | ID là PK, UNIQUE (client_id, external_source_id). Hai composite FK buộc client và source cùng environment của binding. UNIQUE cũng phục vụ resolve theo client và external ID. | `source_bindings_by_client_environment`, `source_bindings_by_source_environment` |
| `client_credentials` | ID là PK, FK client, digest bắt buộc, ACTIVE/REVOKED, expiry/revocation nullable. | `client_credentials_by_client` |

Các bảng nghiệp vụ kiểm tra trạng thái và timestamp dạng UTC TEXT chuẩn tới mili giây. Repository cấp UUIDv4 mặc định và chấp nhận UUIDv4 cố định hợp lệ. Các FK dùng mặc định SQLite NO ACTION. Không có hard delete hoặc quyền thay đổi khóa, environment và đích binding qua repository. SQL nguồn nằm tại [0001_source_registry.sql](../backend/src/soc_graphrag/infrastructure/migrations/0001_source_registry.sql).

## Interfaces và transaction ownership

| Interface | Contract |
|---|---|
| `create/get/disable_environment`, `create/get/disable_client`, `create/get/disable_source`, `create/get/disable_binding` | Trả typed model. Disable giữ định danh và quan hệ, gọi lại giữ timestamp disable lần đầu. Insert trùng báo conflict. |
| `list_sources(environment_id)`, `update_source_metadata(source_id, metadata)` | Liệt kê theo environment. Update thay bộ metadata tường minh gồm tên, hai hint và JSON object. Producer hint không dùng danh sách vendor cố định. |
| `resolve_binding(client_id, external_source_id)` | Trả binding/environment/client/source IDs, external ID, metadata và bốn trạng thái. Đọc binding đã provision kể cả khi disabled. Không tạo bản ghi hoặc quyết định authentication. |
| `store_credential_digest`, `get_credential`, `get_credential_digest`, `revoke_credential` | Caller đưa digest đã tính. Các model và kết quả truy vấn công khai không chứa digest. Getter nội bộ chuyên biệt trả `SecretStr` được che khi hiển thị. Revoke giữ thời điểm lần đầu. |
| Persistence errors | `NotFound` khi không tìm thấy, `Conflict` khi trùng PK/UNIQUE, `IntegrityViolation` khi vi phạm constraint, `StorageError` khi lỗi SQLite/I/O như `SQLITE_BUSY`. |

`SourceRepository.transaction(db, write=True)` mở một connection riêng và giành lock bằng `BEGIN IMMEDIATE`. Caller có thể truyền cùng repository xuyên nhiều thao tác trong context đó. `SourceRepository(connection)` hỗ trợ caller đã mở transaction với foreign keys. Method repository không commit, mở transaction lồng hoặc gọi mạng. Connection không được chia sẻ giữa các thread. `SQLiteDatabase.connect()` mặc định giữ hợp đồng Foundation với `autocommit=False`; khi dùng `immediate=True`, adapter dùng SQL COMMIT/ROLLBACK tường minh trên connection `autocommit=True`.

Runner dùng thứ tự số phiên bản, đối chiếu tên và checksum file thật, dùng savepoint cho cả batch và `execute` từng statement hoàn chỉnh. SQL migration không được tự kết thúc transaction, đổi PRAGMA hoặc sửa history. Batch lỗi rollback cả DDL và history. `.gitattributes` cố định LF cho SQL để hash ổn định khi checkout trên Windows. API và Worker không chạy migration khi khởi động. Health endpoints giữ cách kiểm tra hiện tại.

## Kết quả kiểm thử

Mỗi ca SQLite dùng file tạm và connection thật. Các ca registry và SQLite fixture chạy kiểm tra foreign keys và integrity. Kiểm model có unit test riêng. Các test Kafka dùng bộ regression hiện có, không chạy gián đoạn broker.

| ID | Kết quả | Bằng chứng đã quan sát |
|---|---|---|
| SP-01 | PASS | File mới có đúng 6 bảng, đúng version, checksum và UTC timestamp. |
| SP-02 | PASS | Bảng và giá trị Foundation fixture giữ nguyên. |
| SP-03 | PASS | Rerun trả danh sách rỗng. History và bản ghi nguồn giữ nguyên. |
| SP-04 | PASS | Runner từ chối checksum đã thay đổi. |
| SP-05 | PASS | SQL lỗi và COMMIT trong script đều rollback cả batch, kể cả khi caller bắt lỗi bên trong outer context. |
| SP-06 | PASS | WAL, FK, FULL và busy timeout đúng ở cả hai mode connection. |
| SP-07 | PASS | Create/get cả bốn đối tượng. UUIDv4 chỉ định trước được giữ. |
| SP-08 | PASS | Duplicate (client, external ID) trả Conflict. |
| SP-09 | PASS | Hai client dùng cùng external ID có binding riêng. |
| SP-10 | PASS | Binding thiếu đối tượng tham chiếu trả IntegrityViolation. |
| SP-11 | PASS | Hai hướng sai environment bị từ chối qua repository và direct SQL. |
| SP-12 | PASS | SQLite từ chối JSON hỏng, array, null và string. |
| SP-13 | PASS | Từ chối trạng thái sai ở DTO và SQLite, từ chối timestamp SQL có offset khác UTC. |
| SP-14 | PASS | Resolve đúng định danh, metadata và trạng thái theo scope. |
| SP-15 | PASS | Unknown binding báo NotFound, bảng vẫn trống. |
| SP-16 | PASS | Metadata nested, Unicode và producer hint tùy ý round-trip qua SQLite. |
| SP-17 | PASS | Disable giữ ID và binding, resolve trả trạng thái mới. |
| SP-18 | PASS | Lưu digest thử nghiệm, không đưa nguyên bản vào DB. Model công khai, list và resolve không lộ digest. Revoke idempotent. |
| SP-19 | PASS | FK lỗi rollback cả thao tác ghi trước đó trong cùng transaction. |
| SP-20 | PASS | Mở lại file và đọc đúng binding. |
| SP-21 | PASS | Create trùng không thay ID, environment hay source đích. |
| SP-22 | PASS | Writer thứ hai dùng connection riêng nhận SQLITE_BUSY theo timeout 2 giây. DB toàn vẹn và ghi được sau khi lock giải phóng. |

CLI chạy thử trên DB riêng có dữ liệu kiểm tra. Backup nhất quán giữ dữ liệu cũ, schema mới có trên DB đích, lần chạy lại báo `Applied versions: none`. Hồi quy cuối gồm **49/49 pytest** (20 Foundation/Kafka và 29 Source Persistence), Ruff, `uv lock --check` và `git diff --check` đều PASS.

## File bàn giao và điều kiện chuyển tiếp

- `.gitattributes`, [README](../README.md) và báo cáo này.
- [Hạ tầng SQLite](../backend/src/soc_graphrag/infrastructure/sqlite.py), [runner migration](../backend/src/soc_graphrag/infrastructure/migrations/__init__.py) và [SQL 0001](../backend/src/soc_graphrag/infrastructure/migrations/0001_source_registry.sql).
- [Source Registry package](../backend/src/soc_graphrag/modules/source_registry/) gồm `__init__.py`, `models.py`, `repository.py` và `errors.py`. Thêm package marker `modules/__init__.py`.
- [CLI migration](../scripts/migrate-sqlite.py) và [tests](../backend/tests/test_source_persistence.py).

Không còn blocker cho Source Persistence. Kafka fault injection, credential issuance, digest algorithm, authentication và đánh giá expiration không thuộc kiểm thử INT.02B. Caller của INT.02C cần tính digest trước khi gọi repository và tự quyết định hiệu lực credential từ trạng thái cùng timestamp. Hướng dẫn migration chạy lại từ root nằm trong README. INT.02B dừng tại đây, chưa stage, commit, push hay triển khai INT.02C.
