# INT.04B – Raw Consumer & Offset Management

## Workspace và phạm vi

Workspace `D:\soc-graphrag`, HEAD `bb9c81cbecff8faeac7b411752396c18d35a300a`. Index trống. Giữ các file INT.04A và `.gitignore copy`. README cập nhật cách chạy worker. Raw repository bổ sung một truy vấn chỉ đọc lấy receipt offset cao nhất theo stream và partition. Không đổi migration 0001 hoặc 0002.

## Worker và stream identity

`RawConsumerWorker(settings, repository).run(stop)` chạy đồng bộ trên một owner. Entry point worker nối `Settings`, `SQLiteDatabase` và `RawRepository`, độc lập với FastAPI. Owner tạo consumer khi start, gọi subscribe, poll, assign, commit và close. Thread theo dõi shutdown chỉ báo lỗi nếu owner chưa thoát sau 15 giây kể từ khi nhận yêu cầu dừng. Native call có thể trì hoãn việc nhận signal. Supervisor cần quan sát tiến trình còn sống; hết thời gian chờ không xác nhận native call đã hủy.

Trên confluent-kafka 2.16.2, `list_topics` trả cluster ID và `describe_topics(TopicCollection(...))` trả topic ID cùng partitions. Worker so cặp ID do broker trả với `SOC_RAW_WORKER_CLUSTER_ID` và `SOC_RAW_WORKER_TOPIC_ID` đã được người vận hành xác nhận. Không dùng fallback theo tên topic hoặc group. Đối chiếu trước khi tạo consumer, mỗi assignment, trước khi xử lý một batch, trước commit từng partition và định kỳ khi chờ (mặc định 5 giây). Khi không đọc được identity hoặc phát hiện thay đổi, worker dừng. Topic ID thuộc incarnation, dự kiến giữ qua lần restart broker thông thường với dữ liệu broker được giữ. INT.04B đã kiểm chứng worker restart. Kiểm chứng broker restart với worker thuộc INT.04C. Recheck Admin và native commit là hai lời gọi riêng. Không vận hành lại khi đang tạo lại topic hoặc chuyển cluster.

Consumer dùng classic eager assignment, strategy range. `on_revoke` và `on_lost` xóa assignment tại worker. Nếu assignment thay đổi trong lúc thu batch, worker dừng và để Kafka giao lại. Trước mỗi commit, worker kiểm tra assignment cục bộ và thời gian từ poll gần nhất; Kafka kiểm tra group generation khi xử lý commit. Callback rebalance không commit.

## Batch và phân loại input

- Giới hạn 100 records, collection window 200 ms từ record đầu tiên, và ngưỡng bytes mặc định 8 MiB. Worker ngừng lấy thêm khi đạt ngưỡng, kể cả nếu record cuối đưa batch lên cao hơn ngưỡng. Kafka prefetch có cấu hình queue/fetch và giữ record Kafka nguyên vẹn. `max.poll.interval.ms` mặc định 300.000 ms. Không có queue tách rời.
- Deserialize v1.0 và kiểm tra payload/key trước SQLite write. RawRepository kiểm tra lại wire, raw bytes, hash và attribution tại persistence boundary. Tombstone, malformed, unsupported version và sai integrity của envelope dùng reason `MALFORMED_ENVELOPE`, với mã lỗi contract chi tiết ở debug log an toàn. Sai key dùng `INVALID_PARTITION_KEY`, sai attribution dùng `INVALID_SOURCE_CONTEXT`, business conflict do repository ghi `MESSAGE_ID_CONFLICT`. Không đọc nội dung nghiệp vụ trong raw bytes.
- Batch dùng một `RawRepository.transaction()` với savepoint theo record. Kết quả provisional trong transaction được dùng để đếm outcome sau khi outer commit thành công. Mọi network I/O diễn ra ngoài SQLite write transaction. Lỗi SQLite hoặc transport identity rollback hoặc dừng theo ranh giới thực tế và không làm tiến offset của batch chưa durable. Log chỉ có counters và tọa độ commit, không ghi key, payload hoặc credential.

## Offset và phục hồi

Group giữ `enable.auto.commit=false`, `enable.auto.offset.store=false` và `auto.offset.reset=error`. Assignment lấy committed offsets và watermarks thật. Nếu có committed offset dương trong range, đối chiếu receipt SQLite tại `offset - 1` của cùng stream/partition. Offset thấp hơn low watermark, vượt high watermark hoặc thiếu receipt dẫn tới dừng. Trong batch, offset gap được đối chiếu low watermark trước SQLite write, cho phép gap trong Kafka khi low watermark chưa vượt vị trí cần đọc.

Nếu partition chưa có committed offset, chỉ bật `SOC_RAW_WORKER_ALLOW_BOOTSTRAP=true` cho lần đầu đã xác minh đúng namespace. Điều kiện cho partition đó là low watermark 0 và chưa có receipt của stream trong SQLite. Worker assign rõ offset 0. Không commit một vị trí bootstrap chỉ để tạo offset. Nếu đã có receipt nhưng mất committed offset, worker dừng để operator xác minh lại lịch sử. Không reset offset tự động.

Worker truyền record cuối đã durable của từng partition cho `KafkaConsumer.commit(record)`. Adapter cộng 1 đúng một lần và đối chiếu acknowledgement của partition. Kafka offset commit không rollback SQLite. Nếu partition thứ hai chưa xác nhận, worker dừng và không poll thêm hay commit các partition tiếp theo. Recovery đọc lại committed offset của broker và đối chiếu SQLite. Nếu offset vẫn ở vị trí cũ và có anchor hợp lệ, redelivery được xử lý idempotent. Nếu không biết được lịch sử, cần đối chiếu broker, SQLite evidence và retention trước khi chạy lại. `TransportIntegrityError` giữ receipt cũ, dừng worker và không tiến offset.

C-E3 và C-E4 tiếp tục thuộc INT.04C. INT.04B không chạy fault injection và không đặt deadline giả cho synchronous commit.

## Kết quả nghiệm thu

Các ca RC-01–RC-24 và RC-28 dùng fake Consumer/Admin và SQLite tạm, cùng adapter regression với native client mock. RC-25–RC-27 dùng Kafka thật, một SQLite tạm có migration 0001–0002 và Source Registry provision thật, với topic `soc.test.int04b.v1`, 3 partitions, RF 1 và group mới theo run ID. Harness gửi synthetic envelope trực tiếp vào topic thử, không chạy Gateway.

| ID | Kết quả | Bằng chứng |
|---|---|---|
| RC-01 | PASS | Xác minh cluster/topic trước khi tạo consumer, rồi assign offset tường minh. |
| RC-02 | PASS | Thiếu cặp ID hoặc Admin không xác nhận thì không tạo consumer. |
| RC-03 | PASS | Từ chối topic ID khác ở startup và khi đã thu batch. |
| RC-04 | PASS | Valid envelope giải mã và đối chiếu raw bytes. |
| RC-05 | PASS | Tạo raw record và đúng một PENDING state. |
| RC-06 | PASS | Business retry tạo DUPLICATE receipt, không thêm raw record. |
| RC-07 | PASS | Redelivery từ vị trí committed cũ dùng lại receipt và cho tiến offset sau commit. |
| RC-08 | PASS | Message conflict giữ bằng chứng ở quarantine. |
| RC-09 | PASS | Malformed value được quarantine. |
| RC-10 | PASS | Tombstone và envelope sai integrity được quarantine. |
| RC-11 | PASS | Sai canonical key và attribution có reason riêng. |
| RC-12 | PASS | Batch còn ít hơn cap được lưu sau collection deadline mô phỏng. |
| RC-13 | PASS | Nhiều record chung outer transaction. Lỗi record sau rollback record trước. |
| RC-14 | PASS | Trước lời gọi commit Kafka, connection SQLite khác nhìn thấy toàn batch. |
| RC-15 | PASS | SQLite error rollback batch, không commit offset. |
| RC-16 | PASS | Lỗi insert quarantine rollback cả receipt và batch, không commit offset. |
| RC-17 | PASS | Fingerprint mismatch cùng tọa độ dẫn tới dừng, receipt gốc giữ nguyên. |
| RC-18 | PASS | Adapter cộng 1 một lần; gaps trong Kafka không ảnh hưởng phép tính. |
| RC-19 | PASS | Mỗi partition có tiến trình riêng. Lỗi ở partition sau không làm mất acknowledgement trước. |
| RC-20 | PASS | Batch chưa durable không tiến offset. |
| RC-21 | PASS | Missing/out-of-range, retention gap, thiếu anchor, và missing offset với local history đều dừng. |
| RC-22 | PASS | Commit chưa xác nhận giữ SQLite durable rồi dừng, không tiếp tục poll hoặc commit. Lỗi mô phỏng. |
| RC-23 | PASS | Stop hoàn tất batch đang thu, commit durable prefix và close trên owner. |
| RC-24 | PASS | Mất assignment trong collection hoặc ownership trước commit ngăn commit không an toàn. Ca kiểm soát. |
| RC-25 | PASS | Broker thật trên ba partitions, đối chiếu raw bytes/hash và evidence cùng tọa độ. |
| RC-26 | PASS | Đọc committed offsets thật qua Admin API và đối chiếu SQLite. |
| RC-27 | PASS | Worker mới với cùng group và DB, bootstrap tắt, chỉ archive fixture mới. |
| RC-28 | PASS | Kiểm tra lỗi commit và log không có native details, credential hay raw evidence. |

## Tái lập

```powershell
backend/.venv/Scripts/python.exe -u scripts/verify-raw-consumer.py
```

Harness tạo topic nếu thiếu, chờ metadata và dùng group riêng. Nếu chạy lại trên topic thử còn dữ liệu, group mới replay phần thử cũ vào SQLite tạm rồi lấy số đếm trước khi ghi fixture của lượt hiện tại. Dữ liệu Kafka thử được giữ theo retention. Lượt đầu phát hiện độ trễ metadata khi topic mới được tạo. Lượt kế tiếp khắc phục dữ liệu headers mà native producer chỉ nhận dưới dạng list; hai điều chỉnh chỉ thuộc harness. Hồi quy cũng kiểm tra poll timeout nhỏ hơn hoặc bằng window với sai số biểu diễn float được chặn ngay tại tham số gọi.

## File bàn giao

- Worker: `backend/src/soc_graphrag/worker/raw_consumer.py`, `backend/src/soc_graphrag/worker/__main__.py`.
- Kafka: `backend/src/soc_graphrag/infrastructure/kafka/admin.py`, `backend/src/soc_graphrag/infrastructure/kafka/consumer.py`.
- Đọc receipt, Settings và hướng dẫn: `backend/src/soc_graphrag/modules/raw_ingestion/repository.py`, `backend/src/soc_graphrag/core/config.py`, `.env.example`, `README.md`.
- Kiểm thử: `backend/tests/test_raw_consumer.py`, `backend/tests/test_kafka.py`, `scripts/verify-raw-consumer.py` và báo cáo này.

## Kết quả Kafka thật và hồi quy

Lượt cuối `6d5db19a590d48deab2ac1f73012ff84` đọc và xác minh các receipt `0:6 ARCHIVED`, `0:7 DUPLICATE`, `0:8 QUARANTINED`, `1:3 ARCHIVED`, `2:2 QUARANTINED` và `2:3 QUARANTINED`. SQLite tăng lần lượt 2 raw records, 6 receipts, 3 quarantines và 2 PENDING states. Committed offsets thật là `{0: 9, 1: 4, 2: 4}`. Restart với bootstrap tắt chỉ archive thêm `1:4`, offsets thành `{0: 9, 1: 5, 2: 4}`. Integrity và foreign-key check của DB thử đều đạt. Harness đã dọn DB tạm và owner threads.

- **336/336 pytest PASS**, gồm 313 ca trước đó và 23 ca mới. Một cảnh báo deprecation Starlette/HTTPX đã biết. Lệnh `backend/.venv/Scripts/python.exe -m pytest backend -q --basetemp backend/.pytest_cache/int04b-final --tb=short`.
- Ruff, `uv lock --check` offline với cache workspace, và Git whitespace gồm file untracked đều đạt. Chưa stage hoặc commit.
- SHA-256 của migration 0001, 0002 và DB SOC khớp trước/sau. Bốn bảng raw trong DB SOC đều rỗng. Kiểm thử sử dụng DB tạm.
- Latest offsets của production topic vẫn `{0: 0, 1: 0, 2: 0}`. Admin API trả `OFFSET_INVALID (-1001)` cho cả ba partition của production group trước và sau, tức chưa có committed offset. Kafka 4.3.2 và Neo4j 5.26.34 đều healthy.

INT.04B đạt **28/28 RC** trong phạm vi kiểm thử trên. Production worker chưa được chạy trong lượt xác minh này và cần hai ID đã đối chiếu cùng quyết định bootstrap của người vận hành. C-E3 và C-E4 cần kiểm chứng native fault ở INT.04C. HTTP-to-archive đầy đủ thuộc INT.04D.
