# INT.04A – Raw Storage & Identity Model

## Workspace và preflight

Workspace `D:\soc-graphrag`, nhánh `main`, HEAD `bb9c81cbecff8faeac7b411752396c18d35a300a` (`feat: implement and verify HTTP log acquisition gateway`). Index ban đầu trống và working tree chỉ có `.gitignore copy` chưa track. Bảo toàn checkpoint và file đó. Rà soát README, báo cáo INT.01C, INT.02B–D, INT.03A–D, Source Registry, Acquisition contracts, KafkaRecord và SQLite infrastructure trước khi triển khai.

Python 3.12.16 dùng SQLite runtime 3.54.1. Path hiệu lực là `D:\soc-graphrag\data\metadata\soc-graphrag.sqlite3`. Preflight đọc thấy migration version 1, integrity OK, foreign-key check sạch và số hàng Source Registry theo thứ tự environment, client, source, binding, credential là `1, 1, 3, 3, 0`.

## Migration và schema

Migration `0002_raw_persistence.sql` có SHA-256 `71c0485b30c311af9eebb694891db7e46372f695ee2c6c8983aadc9a4b8e7739`. SHA-256 của migration 0001 vẫn là `d5be1fd0af7562f794b14c338725670edc0796e196c1cfe9a8c9ddcc45a764d9`. Migration dùng runner và cùng một DB SOC đã có.

| Bảng | Nội dung và constraints |
|---|---|
| `raw_records` | UUIDv4, unique `(client_id, message_id)`, payload BLOB, độ dài khớp BLOB với cap 262.144 byte, hash hex SHA-256, external metadata và source snapshot lần đầu. Timestamp UTC giữ microsecond. Source config là JSON object với cap 65.536 byte UTF-8. FK kiểm tra environment, client, source, binding và credential thuộc đúng client. |
| `raw_delivery_receipts` | UUIDv4, unique `(cluster_id, topic_incarnation, topic, partition_id, record_offset)`, outcome `ARCHIVED`, `DUPLICATE` hoặc `QUARANTINED`, fingerprint, SHA-256 của Kafka value nếu có, processing time và metadata. Một partial unique index giới hạn một receipt ARCHIVED mỗi raw record. |
| `raw_quarantine` | UUIDv4, đúng một dòng mỗi receipt QUARANTINED. Lưu Kafka value/key nguyên gốc dưới dạng nullable BLOB và headers tách riêng. Conflict bắt buộc trỏ tới cùng raw ID gốc mà receipt ghi nhận. |
| `raw_processing_state` | PK/FK theo raw ID, trạng thái `PENDING`, thời điểm tạo và cập nhật; updated_at phải từ created_at trở đi. |

Bốn bảng là SQLite STRICT. Hai composite unique index bổ sung trên bảng Registry giúp FK kiểm tra đúng toàn bộ binding attribution và credential owner. Index `raw_receipts_by_record` phục vụ truy xuất receipt, `raw_processing_by_status` phục vụ hàng chờ. SQL triggers chặn UPDATE và DELETE trên bảng bằng chứng. Foreign key dùng hành vi mặc định, không có cascade. Repository chỉ cung cấp thao tác đọc và thêm bằng chứng.

## Business identity và transport identity

Business identity là `(client_id, message_id)`. So sánh chính xác về chữ hoa/thường. Những trường bất biến gồm `contract_version`, `external_source_id`, `log_type_hint` (phân biệt null và chuỗi rỗng), `content_type`, `payload_encoding`, raw bytes và size/hash, cùng IDs environment, client, source, binding sau khi resolve. Repository đối chiếu trực tiếp bytes. Message ID khác hoặc client khác tạo raw record độc lập, kể cả khi payload giống nhau.

- Message mới tạo raw record, một ARCHIVED receipt và một PENDING state.
- Business retry tạo DUPLICATE receipt cho tọa độ mới và giữ raw record ban đầu. Rotation, timestamp mới và thay đổi source hints/config không đổi business identity. Mỗi valid delivery lưu projection của envelope vào receipt metadata, bỏ Base64 payload và giữ `credential_id`, source metadata và timestamps riêng.
- Conflict tạo QUARANTINED receipt và lưu record đến sau nguyên bytes với reason `MESSAGE_ID_CONFLICT`, liên kết raw record cũ. Source/credential đã disabled hoặc revoked sau authorization vẫn có thể được archive nếu quan hệ định danh còn khớp.
- Cùng tọa độ Kafka và cùng fingerprint trả `ALREADY_PERSISTED` với receipt đã có. Fingerprint khác trả `TransportIntegrityError`. Caller phải dừng ở record đó và không commit offset.

`KafkaStreamIdentity(cluster_id, topic_incarnation)` nhận hai chuỗi do caller xác minh. INT.04B cần xác minh cả cluster lẫn incarnation của topic. Nếu môi trường thiếu topic ID có thể kiểm chứng, cần cấu hình namespace incarnation tường minh và quy trình thay giá trị khi topic được tạo lại. Hãy dừng xử lý khi chưa xác minh được namespace. Topic name hoặc consumer group riêng lẻ không đủ để tái sử dụng offsets đã lưu.

Fingerprint v1 dùng SHA-256 với prefix nhị phân `soc.raw.kafka.record.v1\0`. Theo sau là key rồi value, mỗi mục có tag phân biệt null và bytes. Bytes gồm chiều dài unsigned 64-bit big endian rồi nội dung. Headers có tag null/present và số lượng theo cùng dạng big endian, rồi từng tên UTF-8 và value theo thứ tự. Tên trùng, value null, binary, headers vắng và danh sách rỗng đều được phân biệt. Tọa độ được xác định riêng bằng unique key.

## Repository, quarantine và durability

- `RawRepository.persist_validated(stream, record, envelope)` xác minh lại Internal Envelope v1.0 từ Kafka value, đối chiếu DTO, raw size/hash, canonical partition key và các quan hệ attribution. Không yêu cầu ACTIVE ở thời điểm lưu. `persist_quarantine(stream, record, reason)` lưu tombstone, malformed envelope, source context hoặc partition key không hợp lệ theo reason caller chọn. Conflict business do repository phân loại. Quarantine và receipt cùng transaction, không tạo processing state.
- Headers trong quarantine được lưu dạng JSON array có thứ tự. Chỉ header value dạng bytes được Base64 hóa để giữ chính xác binary, duplicate names và null. Raw evidence chỉ xuất hiện qua interface đọc tường minh. Repr ẩn payload, key, headers và metadata tự do. Lỗi storage/constraint có thông báo cố định.
- `RawRepository.read()` cung cấp `get_raw_record`, `get_by_message`, `get_receipt`, `list_receipts`, `get_quarantine`, `get_processing_state` và `list_pending`. Các list có limit từ 1 đến 100. Receipt list hỗ trợ offset. PENDING list sắp theo created_at và raw ID.
- Single-write methods chỉ trả `durable=True` sau khi outer transaction commit xong. `RawRepository.transaction()` hoặc `RawTransaction(connection)` cho phép caller dùng nhiều thao tác trong cùng transaction. Caller truyền connection `SQLiteDatabase.connect(immediate=True)`. Kết quả trong transaction giữ `durable=False`; caller có thể coi chúng là durable sau khi outer context kết thúc thành công. Mỗi thao tác có savepoint để lỗi không để lại raw, receipt hay quarantine nửa chừng kể cả khi caller bắt lỗi và tiếp tục batch. Connection dùng WAL, FK ON, synchronous FULL và busy timeout 2.000 ms. SQL bind toàn bộ giá trị từ caller. Repository không gọi mạng.
## Kết quả acceptance

| ID | Kết quả | Bằng chứng |
|---|---|---|
| RP-01 | PASS | Catalog chạy migration 1 và 2 trên DB mới. SHA-256 version 2 khớp file SQL. |
| RP-02 | PASS | DB version 1 lên version 2 giữ nguyên các bảng Registry và dòng migration 1. |
| RP-03 | PASS | Rerun không áp dụng phiên bản mới, mọi row và migration history giữ nguyên. |
| RP-04 | PASS | Raw ID, receipt ID đều UUIDv4, một ARCHIVED receipt và một PENDING state. |
| RP-05 | PASS | JSON opaque đọc lại đúng bytes. |
| RP-06 | PASS | CRLF, LF và UTF-8 Unicode đọc lại đúng bytes. |
| RP-07 | PASS | Binary có NUL và byte ngoài UTF-8 đọc lại đúng. |
| RP-08 | PASS | Đối chiếu size/hash trên BLOB, từ chối size/hash hoặc value khác DTO. |
| RP-09 | PASS | Archive và đọc lại đúng 262.144 byte. |
| RP-10 | PASS | Retry cùng business identity và immutable fields tạo DUPLICATE receipt. |
| RP-11 | PASS | Rotation, receipt timestamps mới và cập nhật source metadata giữ raw ID. |
| RP-12 | PASS | Snapshot đầu và processing timestamp giữ nguyên. Receipt mới giữ context riêng. |
| RP-13 | PASS | Raw gốc nguyên vẹn. Conflict giữ bytes, key, headers và raw ID liên quan. |
| RP-14 | PASS | Content type, null so với empty hint, hoặc resolved source khác tạo conflict. |
| RP-15 | PASS | Message ID khác nhau về chữ hoa/thường với payload giống nhau tạo hai raw record. |
| RP-16 | PASS | Hai client dùng cùng message ID có hai raw ID. |
| RP-17 | PASS | Redelivery trả cùng receipt và không tạo dòng trùng. |
| RP-18 | PASS | Thay value, key hoặc headers tại cùng tọa độ gây lỗi integrity, receipt cũ giữ nguyên. |
| RP-19 | PASS | Cùng offset với cluster hoặc topic incarnation mới tạo receipt riêng. |
| RP-20 | PASS | Malformed Kafka value, key và headers Unicode/binary được bảo toàn. |
| RP-21 | PASS | Tombstone, key null, header null, binary và tên trùng được bảo toàn. |
| RP-22 | PASS | Quarantine không tạo PENDING state. |
| RP-23 | PASS | Trigger từ chối insert receipt hoặc state. Savepoint xóa mọi thay đổi của thao tác lỗi. |
| RP-24 | PASS | Trigger từ chối quarantine và receipt bị rollback cùng transaction. |
| RP-25 | PASS | Deferred FK tạo lỗi tại COMMIT thật. Repo không trả kết quả durable. |
| RP-26 | PASS | SQLite mở lại đọc đúng raw BLOB và receipt. |
| RP-27 | PASS | Hai thread dùng kết nối riêng cho cùng identity chỉ tạo một raw record. |
| RP-28 | PASS | Environment, client, source, binding bị disable và credential revoke sau authorize vẫn archive được. |
| RP-29 | PASS | ID environment, source, binding, credential hoặc client không khớp bị từ chối archive, có thể quarantine bằng reason an toàn. |
| RP-30 | PASS | Pending list trả đúng raw record, có cap, không lặp work vì duplicate hoặc quarantine. |
| RP-31 | PASS | Truy ngược đúng receipt, Source Registry, times, source config, fingerprint và Kafka value hash. |
| RP-32 | PASS | Captured logs, repr, lỗi và receipt metadata không lộ credential hay raw evidence. Interface đọc evidence trả bytes nguyên gốc. |

## Regression và kiểm tra môi trường

| Kiểm tra | Kết quả |
|---|---|
| `backend/.venv/Scripts/python.exe -m pytest backend -q --basetemp backend/.pytest_cache/int04a-regression --tb=short` | PASS 313/313, gồm 268 ca có sẵn và 45 ca mới. Một cảnh báo Starlette TestClient/HTTPX đã biết. |
| `backend/.venv/Scripts/ruff.exe check backend scripts` | PASS. |
| `uv --no-config --offline lock --check --project backend --managed-python --no-python-downloads` | PASS, dùng `.uv-cache` của workspace. |
| `git diff --check` và kiểm tra file untracked | PASS. Index vẫn trống. |
| Kafka raw topic | PASS. Latest offsets trước/sau là `{0: 0, 1: 0, 2: 0}`. Chỉ truy vấn metadata và offsets của broker thật. |

Test Raw Persistence dùng SQLite file tạm với migration và Source Registry thật, synthetic Internal Envelope, KafkaRecord trong process và kiểm tra cuối bằng `PRAGMA foreign_key_check`, `PRAGMA integrity_check`. Các ca lỗi ghi dùng trigger, deferred FK và SQLite thật. Unit test fingerprint không dùng service. Không chạy consumer worker, produce hoặc commit offset.

Các test INT.02B kiểm tra dựa trên catalog hiện hành đã được cập nhật để thấy version 2 và vẫn kiểm tra chính xác checksum migration 1. Một lần chạy hồi quy gặp thiếu import `uuid4` ở ca SQL mới. Sau khi thêm import, toàn bộ 313 ca đạt.

## DB SOC sau migration

Sau khi xác minh path và không phát hiện API, worker, SQLite maintenance process hoặc listener trên cổng API, CLI migration hiện có tạo backup nhất quán rồi áp dụng version 2. Lần gọi CLI thứ hai tạo backup mới và báo `Applied versions: none`. Cả hai backup được đối chiếu với snapshot trước lần gọi tương ứng, integrity OK và foreign-key check sạch. Một bước preflight ban đầu nhận diện chính shell đang kiểm tra. Lượt áp dụng loại đúng PID shell đó rồi kiểm tra lại, không phát sinh thao tác dừng tiến trình.

Source Registry giữ nguyên tất cả row, với số lượng `1, 1, 3, 3, 0` theo thứ tự environment, client, source, binding, credential. Hash snapshot logic Registry là `2bb8acc54ca76038a53abd3a7a6b4973f0c380818b1e878d937fcbd5b1efe4db`. Cả bốn bảng mới đều rỗng sau áp dụng và sau rerun. Migration history gồm 0001 và 0002.

Backup trong `data/backups` được Git ignore.

- `soc-graphrag-before-int04a-b6fb1b4e2aaa460fbdf05c49842a1476.sqlite3` chứa DB version 1.
- `soc-graphrag-rerun-int04a-b6fb1b4e2aaa460fbdf05c49842a1476.sqlite3` chứa DB version 2 trước lần chạy lại.

## Bàn giao INT.04B

- [Migration 0002](../backend/src/soc_graphrag/infrastructure/migrations/0002_raw_persistence.sql).
- [Raw ingestion package](../backend/src/soc_graphrag/modules/raw_ingestion/__init__.py), [models](../backend/src/soc_graphrag/modules/raw_ingestion/models.py), [errors](../backend/src/soc_graphrag/modules/raw_ingestion/errors.py), [transport fingerprint](../backend/src/soc_graphrag/modules/raw_ingestion/transport.py) và [repository](../backend/src/soc_graphrag/modules/raw_ingestion/repository.py).
- [Raw persistence tests](../backend/tests/test_raw_persistence.py), [Source Registry regression](../backend/tests/test_source_persistence.py), [README](../README.md) và báo cáo này.

INT.04A không còn blocker. INT.04B cần cung cấp stream identity đã xác minh, quyết định quarantine đối với input malformed hoặc thiếu attribution và chỉ tiến offset sau khi transaction lưu trữ commit thành công. Status xử lý hiện chỉ có PENDING. C-E3 và C-E4 thuộc INT.04C. Chưa stage hoặc commit.
