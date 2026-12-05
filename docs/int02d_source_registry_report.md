# INT.02D – Source Registry Provisioning, Read API & Verification

**Hoàn thành.** Đã provision cấu hình development vào database SOC, xác minh idempotency và kiểm thử Read API qua HTTP localhost thật. Không phát hành credential trên DB SOC.

## Workspace và cấu hình

Workspace `D:\soc-graphrag`, nhánh `main`, HEAD `7829eb26db8e51deb0c77de24aa99f5a3ff74858` (INT.01). Git index trống. Working tree ban đầu có các thay đổi INT.02B/INT.02C chưa commit và `.gitignore copy` có sẵn. Các thay đổi tiếp nối trong repository và hạ tầng SQLite là bổ sung read operations và chia sẻ helper backup. Migration 0001, các persistence models và credential service giữ nguyên.

[Development JSON](../resources/source_registry/development.json) có `schema_version: 1`, một environment và một client bắt buộc, cùng danh sách sources và bindings. Loader từ chối khóa JSON trùng, version sai, field ngoài schema, UUID không phải v4, ID bị lặp và binding ngoài scope. Metadata khai báo tên và các hint, với `source_config` trống theo schema provisioning v1. Các nguồn dưới đây là nguồn logic development. Các hint chưa xác minh producer và không chọn Parser, Mapping hoặc timezone.

| Loại | Tên hoặc external source ID | UUIDv4 |
|---|---|---|
| Environment | SOC Development | `0e94a8d0-f33d-4732-a903-000000000001` |
| Client | Log Replay Simulator | `0e94a8d0-f33d-4732-a903-000000000002` |
| Source | Suricata | `0e94a8d0-f33d-4732-a903-000000000003` |
| Source | OpenSSH authentication | `0e94a8d0-f33d-4732-a903-000000000004` |
| Source | Ansible host inventory | `0e94a8d0-f33d-4732-a903-000000000005` |
| Binding | `suricata-01` | `0e94a8d0-f33d-4732-a903-000000000006` |
| Binding | `linux-auth-01` | `0e94a8d0-f33d-4732-a903-000000000007` |
| Binding | `ansible-01` | `0e94a8d0-f33d-4732-a903-000000000008` |

## Provisioning và credential

`load_config(path)` kiểm tra cấu hình trước khi mở transaction. `provision_sources(repository, config, dry_run=...)` trả `ProvisioningResult(created, unchanged)`. CLI xác nhận DB path từ Settings. Dry-run mở SQLite `mode=ro`; apply dùng một `BEGIN IMMEDIATE`, lập kế hoạch dưới khóa, tạo backup nhất quán trước thao tác ghi và rollback toàn bộ khi có lỗi. Conflict giữa dữ liệu hiện tại và cấu hình được báo ra với exit code khác 0. Đối tượng disabled khớp cấu hình được giữ cùng trạng thái và timestamps. Apply lại khi không có đối tượng cần tạo không tạo thêm backup.

Credential issuance là bước do người vận hành chủ động gọi qua `SourceRegistryService.issue_credential`. Key đã che bằng `SecretStr` chỉ được bàn giao một lần sau khi commit. Quy trình thao tác cục bộ, vị trí lưu an toàn do người vận hành kiểm soát và revoke khi mất key được mô tả trong [README](../README.md). Các ca kiểm thử phát hành và authorize dùng DB tạm. Trong DB SOC, `client_credentials` có 0 dòng.

## Read API

| GET route | Kết quả HTTP 200 |
|---|---|
| `/api/v1/environments` | Danh sách environment cùng ID, tên, description, trạng thái và timestamp. |
| `/api/v1/environments/{environment_id}/sources` | Danh sách source trong environment, gồm ID, tên, hint, trạng thái và timestamp. |
| `/api/v1/sources/{source_id}` | Metadata tóm tắt của một source, gồm ID của environment. |
| `/api/v1/environments/{environment_id}/clients` | Danh sách client trong environment, gồm ID, tên, loại client, trạng thái và timestamp. |

API dùng response model có kiểu. UUIDv4 không tồn tại trả 404, path sai kiểu trả 422, lỗi storage trả 503 với thông báo chung và peer ngoài loopback trả 403. Mỗi request đọc một snapshot trên connection chỉ đọc, mở và dùng trong cùng handler. Source DTO bỏ trường cấu hình tự do và chỉ trả các field định trước. Không có endpoint credential hay write/provision. `ACTIVE` là trạng thái quản trị, không phải tín hiệu đang gửi log. Foundation health route giữ nguyên.

## Kết quả PRV trên SQLite file tạm

| ID | Kết quả | Bằng chứng |
|---|---|---|
| PRV-01 | PASS | Đọc version, UUID và ba external ID đúng. |
| PRV-02 | PASS | Từ chối version sai, version boolean và field lạ. |
| PRV-03 | PASS | Kế hoạch báo tám đối tượng và dump DB giữ nguyên. |
| PRV-04 | PASS | Tạo đúng 1 environment, 1 client, 3 sources, 3 bindings. |
| PRV-05 | PASS | Rerun giữ nguyên toàn bộ dump, gồm ID và timestamps. |
| PRV-06 | PASS | Conflict metadata, natural key và đích binding giữ nguyên dữ liệu. |
| PRV-07 | PASS | Từ chối binding cross-environment trong config. |
| PRV-08 | PASS | SQLite trigger làm insert cuối lỗi và rollback cả tám đối tượng. |
| PRV-09 | PASS | Rerun giữ nguyên bốn loại đối tượng đã disabled. |
| PRV-10 | PASS | Rerun không tạo credential mới và giữ credential đã cấp tường minh. |
| PRV-11 | PASS | Service hiện có phát hành và xác thực credential thử. |
| PRV-12 | PASS | Một credential thử authorize đúng cả ba binding. |
| PRV-13 | PASS | External ID lạ bị từ chối, dump không đổi. |
| PRV-14 | PASS | Read API liệt kê đúng environment. |
| PRV-15 | PASS | Hai environment trả source đúng scope. |
| PRV-16 | PASS | Chi tiết source khớp ID, hint và status, bỏ opaque config. |
| PRV-17 | PASS | Chỉ liệt kê client thuộc environment được yêu cầu. |
| PRV-18 | PASS | UUIDv4 không tồn tại trả 404 cho ba path có ID. |
| PRV-19 | PASS | DB thiếu/hỏng trả 503 chung, GET trên DB thiếu không tạo file DB. |
| PRV-20 | PASS | Đã rà response, log capture và JSON config không có key/digest thử nghiệm. |
| PRV-21 | PASS | Các GET giữ nguyên dump và không có route ghi log. |
| PRV-22 | PASS | SQL, history và schema giữ nguyên. FK và integrity đạt. |

Các ca bổ sung xác minh SQLite read-only từ chối DELETE, peer ngoài loopback bị chặn trong TestClient, JSON trùng khóa bị từ chối và CLI tạo backup trước khi ghi. Kiểm thử dùng repository, service và FastAPI TestClient thật trên file tạm.

## DB SOC, idempotency và HTTP thật

- DB hiệu lực `D:\soc-graphrag\data\metadata\soc-graphrag.sqlite3`. Đã kiểm tra không có API, Worker hoặc tiến trình maintenance SQLite được nhận diện đang chạy. Dry-run báo `would_create=8 unchanged=0 conflicts=0`.
- Bản backup SQLite nhất quán `data/backups/soc-graphrag-before-int02d-894567ead84748bab47e57b577ea412d.sqlite3` được Git ignore. Backup kiểm được năm bảng đều trống, FK và integrity đạt.
- Apply báo `created=8 unchanged=0 conflicts=0`. Số hàng thực tế theo thứ tự environment, client, source, binding, credential là `1,1,3,3,0`. Không có vi phạm FK và `integrity_check` trả `ok`. Migration `1` và checksum SQL `d5be1fd0af7562f794b14c338725670edc0796e196c1cfe9a8c9ddcc45a764d9` giữ nguyên; schema fingerprint trước và sau khớp.
- Apply lần hai báo `created=0 unchanged=8 conflicts=0`, không tạo backup mới. SHA-256 của logical dump giữ nguyên sau rerun và HTTP smoke.
- API thật tại `127.0.0.1:8000` trả 200 cho danh sách 1 environment, 3 sources, 1 client và chi tiết cả ba source. Source ID lạ trả 404. `/health/live` và `/health/ready` trả 200 với SQLite và Neo4j khả dụng. Tiến trình API thử đã được dừng.

## Hồi quy, file và bàn giao

**PASS** 115/115 pytest trong `backend/.venv` gồm 84 ca có sẵn và 31 ca INT.02D. Ruff, `uv lock --check`, `git diff --check` đạt. Neo4j Community 5.26.34 thực thi `RETURN 1 AS ok` thành công. Kafka 4.3.2 và Neo4j giữ nguyên container, thời điểm khởi chạy và trạng thái healthy. Kafka fault injection **NOT TESTED** trong INT.02D. C-E3 và C-E4 vẫn thuộc INT.04. TestClient trên bộ dependency hiện tại phát cảnh báo deprecation của Starlette với HTTPX, các ca đều đạt và lockfile được giữ nguyên.

- Tạo [development.json](../resources/source_registry/development.json), [provisioning module](../backend/src/soc_graphrag/modules/source_registry/provisioning.py) và [CLI](../scripts/provision-sources.py).
- Tạo [Read API](../backend/src/soc_graphrag/api/source_registry.py), đăng ký router trong [main.py](../backend/src/soc_graphrag/main.py) và thêm truy vấn list trong [repository.py](../backend/src/soc_graphrag/modules/source_registry/repository.py).
- Bổ sung [SQLite read-only connection](../backend/src/soc_graphrag/infrastructure/sqlite.py), tách [SQLite backup helper](../backend/src/soc_graphrag/infrastructure/sqlite_backup.py) để dùng lại trong [migrate-sqlite.py](../scripts/migrate-sqlite.py).
- Thêm [tests](../backend/tests/test_source_provisioning.py), cập nhật [README](../README.md) và tạo báo cáo này.

Không còn blocker trong phạm vi INT.02D. Khi INT.03 được giao, dùng `authorize_ingestion` hiện có và credential do người vận hành phát hành tường minh nếu cần kiểm tra live. Các nguồn development đã provision sẵn. INT.03 chưa triển khai. Chưa stage, commit hoặc push.
