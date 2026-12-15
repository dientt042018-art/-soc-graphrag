# SOC GraphRAG

DEV.01B cung cấp nền tảng phát triển cho Modular Monolith và background worker trên một host. API và worker dùng chung backend Python. Frontend React đọc health API qua Vite proxy.

## Chạy môi trường phát triển

Yêu cầu Python `3.12.16` do uv quản lý, Node.js `24` LTS, npm `11` và Docker Linux Engine với Compose. Chạy các lệnh PowerShell từ root repository.

```powershell
Copy-Item .env.example .env
```

Chỉ sao chép khi chưa có `.env`. Đặt `SOC_NEO4J_PASSWORD` thành mật khẩu phát triển riêng dài ít nhất 8 ký tự. API, worker và Compose dùng file `.env` tại root. Biến môi trường của phiên shell có độ ưu tiên cao hơn file.

```powershell
uv sync --project backend --locked --managed-python --no-python-downloads
npm.cmd --prefix frontend ci
docker compose -p soc-graphrag-dev up -d --wait neo4j
```

Mở một terminal cho mỗi tiến trình sau.

```powershell
uv run --project backend --locked --no-python-downloads soc-graphrag-api
npm.cmd --prefix frontend run dev
```

- System Status mặc định tại <http://127.0.0.1:5173>. Nút **Check again** gọi lại hai health endpoint.
- `GET /api/v1/health/live` xác nhận API đang phục vụ. `GET /api/v1/health/ready` truy vấn SQLite và Neo4j. Endpoint readiness trả `503` nếu có dependency không khả dụng và cho biết trạng thái riêng của từng dependency.
- Raw Worker có bước xác minh stream và offset trước khi chạy. Xem mục Raw Ingestion Worker bên dưới.
- Neo4j HTTP ở `http://127.0.0.1:7474` và Bolt ở `bolt://127.0.0.1:7687`. Dùng `docker compose -p soc-graphrag-dev stop neo4j` để dừng service và giữ volume.

## Normalization

Backend chứa runtime normalization ở `soc_graphrag.cdm_core`. Source checkout cung cấp schema và các mapping tại `resources/ocsf/` và `resources/mapping_configs/`. Wheel đóng gói hai thư mục tài nguyên này. [Thiết kế INT.07](docs/int07_design.md) · [Kiểm chứng độc lập](docs/fix_cdm01_independence_report.md)

Các harness dữ liệu thật dùng đường dẫn evaluation tường minh. Bộ test Toolkit dùng artifact phát hành có checksum riêng. [Cách cấp test artifacts](evaluation/README.md) · [Toolkit installer](tools/ocsf-toolkit/README.md)

## Cấu hình và dữ liệu

Các biến `SOC_*` được liệt kê trong [`.env.example`](.env.example). `SOC_DATA_DIR` tương đối được tính từ root workspace. `SOC_SQLITE_PATH` tương đối được tính từ data directory. Giá trị tuyệt đối cũng được chấp nhận. Mặc định SQLite nằm tại `data/metadata/soc-graphrag.sqlite3`, được mở khi có readiness check. Mỗi thao tác dùng connection riêng ở WAL mode, bật foreign keys và chờ khóa tối đa 2 giây. Context manager commit khi thành công, rollback khi có lỗi và đóng connection sau khi sử dụng.

### Migration SQLite được kích hoạt tường minh

Chạy từ root repository trong PowerShell với backend venv đã đồng bộ. Dừng API, Worker và các tiến trình có thể ghi vào DB SOC. Xác minh đường dẫn hiệu lực từ `Settings().sqlite_database` trước khi dùng lệnh. Ví dụ dưới đây dùng đường dẫn mặc định. Nếu có override, sửa đối số cho khớp đường dẫn đã xác nhận.

```powershell
$socDb = Join-Path (Get-Location).Path 'data/metadata/soc-graphrag.sqlite3'
$socBackup = Join-Path (Get-Location).Path "data/backups/soc-before-migration-$([guid]::NewGuid().ToString('N')).sqlite3"
backend/.venv/Scripts/python.exe scripts/migrate-sqlite.py --expect-database "$socDb" --backup "$socBackup"
```

CLI yêu cầu đường dẫn backup mới nếu DB đã tồn tại. SQLite tạo bản backup nhất quán và kiểm integrity trước khi chạy SQL. API và Worker không tự chạy migration. Xem [báo cáo INT.02B](docs/int02b_source_persistence_report.md) để đối chiếu checksum và kiểm thử.

Migration 0002 thêm Raw Persistence, 0003 thêm Normalized Persistence, 0004 mở rộng processing state của Normalization Worker, 0005 thêm trạng thái đồng bộ Knowledge Graph và 0006 bổ sung metadata recovery/re-projection. CLI áp dụng các migration còn thiếu và giữ lịch sử cùng các bản ghi raw. Dùng đường dẫn backup mới mỗi lần gọi CLI lên DB có sẵn. Lần chạy lại thành công báo `Applied versions: none`. Giữ backup trong thư mục `data/backups` đã được Git ignore.

Raw Persistence lưu payload nguyên gốc dưới dạng BLOB, receipt theo tọa độ Kafka và dữ liệu quarantine dành cho kiểm tra bằng chứng. HTTP 202 xác nhận Kafka delivery. Raw Worker archive độc lập và commit Kafka offset sau SQLite commit. Xem [báo cáo INT.04A](docs/int04a_raw_persistence_report.md) để biết schema, quy tắc retry và ranh giới transaction.

Normalized Persistence dùng SQLite-only. Snapshot OCSF đủ điều kiện lưu ở dạng JSON TEXT, kèm report BLOB và raw references có thứ tự. [Thiết kế INT.07](docs/int07_design.md) · [Báo cáo INT.07F](docs/int07f_normalized_persistence_report.md)

### Normalization Worker

Sau khi áp dụng migration 0004 cho SQLite đã chọn, chạy worker trong terminal riêng. Lệnh mặc định yêu cầu mapping đã duyệt. Với bộ mapping draft hiện tại, dùng `--allow-draft` để kiểm thử có chủ đích.

```powershell
uv run --project backend --locked python -m soc_graphrag.worker.normalization_worker
```

Mỗi SQLite database hỗ trợ một worker tuần tự. Nhấn Ctrl+C để hoàn thành record đang xử lý và thoát. Worker dùng tối đa 50 record mỗi lượt, chờ 200 ms khi rảnh và retry tối đa 5 lần với backoff từ 2 đến 60 giây. Các override dùng `SOC_NORMALIZATION_BATCH_SIZE`, `SOC_NORMALIZATION_IDLE_MS`, `SOC_NORMALIZATION_RETRY_LIMIT`, `SOC_NORMALIZATION_INITIAL_RETRY_S` và `SOC_NORMALIZATION_MAX_RETRY_S`. Worker lấy producer evidence từ approval trong source snapshot khi scope, thời gian và Parser đều khớp. Record phân loại thiếu producer evidence giữ `HOLD`. [Báo cáo INT.07G và verifier](docs/int07g_normalization_worker_report.md)

### Source Registry phát triển cục bộ

Sau khi migration SQLite đã áp dụng, chạy từ root bằng PowerShell. Kiểm tra đường dẫn theo Settings. Dừng API, Worker và các tiến trình có thể ghi DB trước khi áp dụng.

```powershell
$socDb = Join-Path (Get-Location).Path 'data/metadata/soc-graphrag.sqlite3'
backend/.venv/Scripts/python.exe scripts/provision-sources.py --expect-database "$socDb" --dry-run
$socBackup = Join-Path (Get-Location).Path "data/backups/soc-before-provision-$([guid]::NewGuid().ToString('N')).sqlite3"
backend/.venv/Scripts/python.exe scripts/provision-sources.py --expect-database "$socDb" --backup "$socBackup"
```

CLI dùng [cấu hình development](resources/source_registry/development.json), xác minh backup trước lần ghi và báo số đối tượng tạo hoặc giữ nguyên. Khi toàn bộ đối tượng đã khớp, lần chạy lại giữ nguyên dữ liệu và không tạo thêm backup. Đối tượng disabled giữ nguyên trạng thái. API loopback cung cấp danh sách environment, source, client và chi tiết source. Trạng thái `ACTIVE` là trạng thái quản trị của registry.

Sau khi duyệt bằng chứng cho một source binding, người vận hành chuẩn bị file policy JSON và áp dụng từ phiên quản trị cục bộ. `$approvalFile` trỏ đến JSON đã duyệt và `$socBackup` trỏ đến một đường dẫn backup mới.

```powershell
uv run --project backend --locked python scripts/provision-sources.py --expect-database "$socDb" --producer-approval "$approvalFile" --dry-run
uv run --project backend --locked python scripts/provision-sources.py --expect-database "$socDb" --producer-approval "$approvalFile" --backup "$socBackup"
```

Approval trong cấu hình nguồn đi vào snapshot của log mới sau khi áp dụng và trong thời gian hiệu lực. Record đã lưu giữ nguyên snapshot và processing state. Cấu hình development được phân phối chưa có approval. [Contract và hướng dẫn FIX-ATTR.01](docs/fix_attr01_runtime_attribution_report.md)

Provisioning không phát hành credential. Nếu cần cấp key, người vận hành phải chạy tường minh `SourceRegistryService(SQLiteDatabase(Settings().sqlite_database)).issue_credential(client_id)` trong phiên Python cục bộ đáng tin cậy. Chỉ lấy `issued.api_key.get_secret_value()` để bàn giao một lần trực tiếp qua kênh do người nhận kiểm soát, tránh terminal đang được ghi log. Nếu cần lưu, dùng kho bí mật của người vận hành hoặc vị trí được bảo vệ ngoài repository. Khi mất key, dùng `revoke_credential(credential_id)` rồi phát hành key mới. Xem [báo cáo INT.02D](docs/int02d_source_registry_report.md) để đối chiếu contract và kết quả.

## Kafka phát triển cục bộ

Từ root repository, dùng PowerShell 7 và `.env` đã chuẩn bị theo hướng dẫn trên để chạy riêng Kafka và tạo topic `soc.raw.logs.v1`.

```powershell
docker compose -p soc-graphrag-dev up -d --no-deps --wait kafka
pwsh -NoProfile -File ./scripts/init-kafka-topics.ps1
```

Kafka lắng nghe trên `127.0.0.1:9092` từ Windows và `kafka:29092` từ mạng Compose. Xem [hướng dẫn Kafka](infra/kafka/README.md) để kiểm tra broker, đọc cấu hình retention và dừng riêng service.

## HTTP Acquisition Gateway

Sau khi Kafka và raw topic đã sẵn sàng, khởi chạy `soc-graphrag-api` bằng lệnh ở phần môi trường phát triển. Dùng kết nối localhost. `GET http://127.0.0.1:8000/health/acquisition` trả `200` khi coordinator đang chạy và Kafka trả metadata của raw topic, hoặc `503` nếu một trong hai chưa khả dụng. Health chỉ phản ánh trạng thái tại thời điểm kiểm tra.

`POST /api/v1/logs` nhận `Authorization: Bearer <API_KEY>` của client có binding cho source và `Content-Type: application/json` (UTF-8). Có thể bỏ `Content-Encoding` hoặc dùng `identity`. Swagger tại <http://127.0.0.1:8000/docs> mô tả một message v1.0 với các trường bắt buộc `contract_version`, `message_id`, `external_source_id`, `content_type`, `payload_encoding`, `payload` và các trường tùy chọn `log_type_hint`, `time_context`. `payload_encoding` là `base64`. `payload` chứa Base64 chuẩn của raw bytes. `content_type` trong JSON mô tả payload. Topic do `SOC_KAFKA_RAW_TOPIC` cấu hình.

Với OpenSSH syslog thiếu năm và múi giờ, client có thể gửi `time_context` gồm `year` và `utc_offset` theo dạng `±HH:MM`. `source_ref` tùy chọn ghi nguồn metadata. Retry cùng `message_id` giữ nguyên `time_context`. Worker kết hợp metadata với timestamp gốc để chuẩn hóa sau khi SQLite đã áp dụng migration 0008.

```json
{
  "contract_version": "1.0",
  "message_id": "relay-message-0001",
  "external_source_id": "synthetic-source",
  "content_type": "text/plain",
  "payload_encoding": "base64",
  "payload": "aGVsbG8="
}
```

Gateway chỉ trả `202` sau khi Kafka xác nhận delivery. Response mẫu bên dưới ghi vị trí record trong Kafka. Raw archive, normalization và cập nhật graph diễn ra ở các bước xử lý sau.

```json
{
  "status": "accepted",
  "message_id": "relay-message-0001",
  "delivery": {"topic": "soc.raw.logs.v1", "partition": 1, "offset": 42}
}
```

| HTTP | Ý nghĩa |
|---|---|
| `400`, `408` | JSON sai, kể cả key trùng, body không đầy đủ hoặc hết thời gian đọc. |
| `401`, `403` | Bearer credential không hợp lệ hoặc client thiếu quyền cho source. |
| `413`, `415`, `422` | Body hoặc raw payload vượt giới hạn, media type hay encoding không hỗ trợ, hoặc external contract không hợp lệ. |
| `503` | Gateway, Registry hoặc producer không khả dụng, capacity đã đầy, hoặc Kafka delivery chưa được xác nhận. |
| `504` | Hết thời gian chờ xác nhận delivery. |
| `500` | Lỗi nội bộ khi xử lý request. |

Response lỗi gồm `status`, `error.code`, `error.message` và `error.delivery_outcome`. `rejected` đi với `not_enqueued`. `unconfirmed` đi với `unknown` và record có thể đã đến Kafka. Gateway không tự resend. Nếu retry, giữ nguyên `message_id` và các trường external bất biến, kể cả raw payload. Deduplication thuộc tầng lưu raw.

Giới hạn P0 gồm 524.288 byte cho HTTP body, 262.144 byte cho raw payload, 786.432 byte cho serialized envelope và 65.536 byte cho source config. Tối đa 32 acquisition request trên mỗi API process. Gateway từ chối sớm bằng `503` khi đầy và mặc định chờ body tối đa 10 giây. Có thể điều chỉnh `SOC_ACQUISITION_REQUEST_CAPACITY` và `SOC_ACQUISITION_BODY_TIMEOUT_S` theo [template](.env.example).

## Raw Ingestion Worker

Trước khi chạy worker, xác minh DB hiệu lực đã ở migration 0002. Đọc identity thật của Kafka topic qua Admin API.

```powershell
backend/.venv/Scripts/python.exe -c "from soc_graphrag.core.config import Settings; from soc_graphrag.infrastructure.kafka.admin import KafkaAdmin; s=Settings(); print(KafkaAdmin(s).topic_identity(s.kafka_raw_topic))"
```

Sau khi xác nhận đúng cluster và topic đã provision, đặt `SOC_RAW_WORKER_CLUSTER_ID` và `SOC_RAW_WORKER_TOPIC_ID` theo kết quả. Chỉ bật `SOC_RAW_WORKER_ALLOW_BOOTSTRAP=true` cho lần khởi tạo đã xác minh. Partition thiếu committed offset chỉ được bắt đầu từ 0 khi Kafka low watermark là 0 và SQLite chưa có receipt của partition đó. Offset hết hạn, offset ngoài range, thiếu receipt đối chiếu hoặc topic ID thay đổi đều yêu cầu kiểm tra trước khi chạy lại.

```powershell
uv run --project backend --locked --no-python-downloads soc-graphrag-worker
```

Chạy một worker cho cấu hình P0. Dùng `Ctrl+C` hoặc `Ctrl+Break` để yêu cầu dừng. Nếu native Kafka call còn chờ, theo dõi tiến trình và đối chiếu committed offsets với durable receipts trước khi vận hành lại. Xem [báo cáo INT.04B](docs/int04b_raw_consumer_report.md) để biết các giới hạn và lệnh kiểm thử topic riêng.

## Khởi chạy Data Pipeline

1. Chuẩn bị cùng một SQLite path đã áp dụng migration 0001–0004 cho Gateway và hai worker. Provision Source Registry, áp dụng producer approval đủ scope và cấp credential cho client của Simulator.
2. Xác nhận Kafka broker và raw topic, topic identity cho Raw Consumer, cùng executable Toolkit và OCSF schema theo pin.
3. Chạy Gateway, Raw Consumer và Normalization Worker trong ba terminal với cùng cấu hình. Với mapping draft, thêm `--allow-draft` vào lệnh Normalization Worker trong lượt thử nghiệm đã chọn.

```powershell
uv run --project backend --locked soc-graphrag-api
uv run --project backend --locked soc-graphrag-worker
uv run --project backend --locked python -m soc_graphrag.worker.normalization_worker
```

Khởi chạy Simulator từ repository Simulator, chọn destination loopback của Gateway và gửi replay bằng credential đã cấp. HTTP `202` xác nhận Kafka delivery. Raw archive và normalized commit có số đếm riêng. Verifier INT.07I tự khởi chạy listener của lượt thử nghiệm và dùng SQLite, topic, group riêng trên broker Kafka loopback đã sẵn sàng. [Lệnh chạy lại và kết quả INT.07I](docs/int07i_data_pipeline_acceptance_report.md)

## Graph Schema

CLI dùng Neo4j URI và credential trong Settings. Chỉ định database đích và kiểm tra definition trước khi áp dụng. Chế độ đọc là mặc định và trả lỗi nếu schema thiếu hoặc lệch. Chế độ áp dụng chỉ gửi DDL cho definition còn thiếu.

```powershell
uv run --project backend --locked python scripts/init-graph-schema.py --database neo4j --check
uv run --project backend --locked python scripts/init-graph-schema.py --database neo4j --apply --online-timeout 30
```

Trạng thái PASS yêu cầu các constraints và range indexes đúng definition, kể cả backing indexes đã ONLINE. Nếu áp dụng DDL dừng giữa chừng, dùng `--check` để xác minh thực trạng trước khi chạy lại. [Graph Schema v1](docs/graph_schema_v1.md) · [Báo cáo INT.08A.2](docs/int08a2_schema_implementation_report.md)

`GraphProjectionService` bàn giao một normalized record đủ điều kiện cho một Neo4j transaction. Caller dùng driver hiện có, khai báo thư mục evidence ngoài Git, nạp policy snapshot từ nguồn đã phê duyệt và bảo đảm một writer cho mỗi database. Replay kiểm graph thực tế. Controlled replacement cần expected fingerprint. Verifier INT.08D tạo Neo4j Community tạm và đối chiếu với SQLite tạm qua Toolkit thật. [Contract và cách chạy verifier](docs/int08d_graph_projection_report.md)

Knowledge Graph cập nhật qua `scripts/update-knowledge-graph.py`. Sau khi áp dụng các migration hiện hành và khởi tạo Graph Schema, dùng `create` để chốt danh sách event, `run` để xử lý đúng job đó và `status` để kiểm tra trạng thái SQLite. Lần đầu cần Neo4j database trống, target ID và approved policy bundle. Target có intent chưa xác định sẽ chặn job mới. [Nghiệm thu incremental](docs/int08e1_incremental_update_report.md) · [Thiết kế đồng bộ](docs/int08e_synchronization_design.md)

Sau migration 0006, dùng `resume` cho job bị gián đoạn hoặc retry đã đến hạn, `retry` để yêu cầu chạy lại items `FAILED` trong chính job, và `reproject` để chốt một lượt compare-and-set có policy pin mới. `verify-target` đối chiếu marker, SQLite state và actual graph theo yêu cầu. Hai lệnh `create` và `reproject` tạo job, `run` thực hiện ghi graph. [Hướng dẫn recovery và re-projection](docs/int08e2_recovery_reprojection_report.md)

## Kiểm thử

```powershell
uv run --project backend --locked --no-python-downloads ruff check backend scripts
uv run --project backend --locked --no-python-downloads pytest backend
uv run --project backend --locked --no-python-downloads python scripts/verify-neo4j.py
npm.cmd --prefix frontend run build
```

Pytest dùng database SQLite riêng trong thư mục tạm để kiểm tra ghi, đọc đồng thời và rollback. Kiểm thử API dùng HTTPX qua ASGI, và ca mất kết nối dùng Neo4j driver thật qua cổng loopback không có server lắng nghe. Script xác minh Neo4j cần service đang chạy và dùng driver thật để đọc phiên bản, edition và thực thi `RETURN 1 AS ok`.
