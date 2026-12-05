# INT.03B – Producer Coordination

## Git và workspace

Workspace `D:\soc-graphrag`, nhánh `main`, HEAD `5236b817771607b1b0e71113c53e31ec8a0bdfe6` (`feat: implement and verify source registry`). Index trống. Trước khi triển khai, working tree gồm năm file INT.03A chưa track và `.gitignore copy`. Đã đối chiếu SHA-256 của năm file INT.03A trước và sau. Checkpoint, năm file này và `.gitignore copy` được giữ lại. INT.03B có bốn file đã track được sửa và sáu file mới, tính cả báo cáo. Chưa stage, commit hoặc push.

## Coordinator và quyền sở hữu thread

`ProducerCoordinator(settings).start()` tạo một owner thread. Thread này khởi tạo một `KafkaProducer`, lấy request theo FIFO, gọi `enqueue`, `poll`, đọc kết quả callback và gọi `close` của adapter. Nó có thể giữ nhiều `Delivery` đồng thời. Poll chạy định kỳ khi có hoặc không có request. `KafkaProducer.delivery_result` đọc kết quả không chặn, kiểm tra owner của handle và giữ hành vi cũ của `wait_for_delivery`. Coordinator chỉ dùng `close` của adapter để flush khi kết thúc vòng đời.

`submit(topic, key, value)` kiểm tra kiểu, trạng thái và số slot rồi trả một `Submission`. Một `Condition` đồng bộ thay đổi trạng thái và báo completion. Caller chờ theo deadline riêng qua `Submission.wait()`, nhả lock trong lúc chờ và nhận `DeliveryMetadata(topic, partition, offset)` sau callback xác nhận. Request chỉ giữ topic, key, value và handle. Coordinator không cần Source Registry, SQLite hay FastAPI.

| Tham số `Settings` | Mặc định | Ý nghĩa |
|---|---:|---|
| `kafka_producer_outstanding_capacity` | 32 | Tổng queued, đang gọi enqueue và pending callback. Khi đầy, từ chối submission mới. |
| `kafka_producer_in_flight_capacity` | 16 | Tối đa số request đang gọi enqueue hoặc chờ callback. Phải nhỏ hơn hoặc bằng outstanding. |
| `kafka_producer_poll_interval_s` | 0,02 s | Timeout mỗi lần poll, giảm theo thời gian shutdown còn lại. |
| `kafka_producer_caller_wait_timeout_s` | 12 s | Ngân sách chờ startup hoặc chờ kết quả của từng caller theo mặc định. |
| `kafka_producer_shutdown_budget_s` | 15 s | Ngân sách drain, close adapter và join owner. |

Hai tham số capacity phải là số nguyên dương. Thời gian phải dương, hữu hạn, tối đa 1 giây cho poll và 300 giây cho caller wait hoặc shutdown. Có thể override bằng `Settings` hoặc biến `SOC_KAFKA_PRODUCER_*` trong [template](../.env.example). Native delivery timeout vẫn là 10.000 ms với `acks=all` và idempotence bật.

## Delivery, timeout và shutdown

| Quan sát | Kết quả công khai |
|---|---|
| Coordinator chưa chạy, đang drain, đã dừng hoặc gặp lỗi | `coordinator_unavailable`. Request bị từ chối trước queue. |
| Đã dùng hết outstanding slots | `outstanding_capacity_reached`. Request bị từ chối trước queue. |
| Submission được nhận | Trạng thái `queued`, rồi `enqueueing` và `enqueued` khi adapter trả handle. |
| Native queue đầy | `native_buffer_full_not_enqueued`. Slot được trả và coordinator tiếp tục xử lý request kế tiếp. Retry do caller quyết định. |
| Enqueue có lỗi chưa xác định kết quả | `enqueue_outcome_unknown`. |
| Callback xác nhận | `DeliveryMetadata` và trạng thái `delivered`. |
| Callback báo lỗi | `delivery_callback_error`. Kết quả broker có thể vẫn chưa xác định. |
| Hết deadline chờ của caller | `caller_timeout_outcome_unknown`. Delivery vẫn được poll, có thể chờ lại trên cùng handle và không tự resend. |
| Hết ngân sách hoặc worker lỗi trước khi lấy request khỏi queue | `accepted_but_not_enqueued`. |
| Worker lỗi hoặc shutdown còn delivery chưa có kết quả | `worker_failure_outcome_unknown` hoặc `shutdown_outcome_unknown` cho request đang enqueue hoặc chờ callback. |

Slot được trả đúng một lần khi request có receipt, lỗi terminal, hoặc khi worker đóng và trả trạng thái cuối cho caller. Deadline dùng monotonic clock. `close()` đóng nhận submission mới trước khi chờ, ưu tiên xử lý các request đã nhận, và truyền ngân sách còn lại vào adapter. `health()` cho biết trạng thái, số queued, số pending gồm cả đang enqueue, và `thread_alive`. Nếu close hết hạn, `ShutdownIncomplete.health` chứa số đếm lúc trả về hoặc lúc owner bỏ dở phần việc chưa xác nhận. `stopped` chỉ xuất hiện khi owner đã thoát. Khi lỗi nghiêm trọng, worker đánh thức waiter trước khi best-effort close producer. Owner duy nhất thực hiện công việc dọn dẹp.

## Acquisition Service

`AcquisitionService(settings, registry, producer).ingest(message, credential, received_at=...)` nhận `ExternalMessage` đã validate và trả `DeliveryMetadata`. Service gọi `authorize_ingestion` tới khi transaction SQLite kết thúc, dựng envelope bằng context đã authorize, dựng partition key và serialize, sau đó submit tới `settings.kafka_raw_topic` và chờ callback. `received_at` là UTC timestamp do bên gọi cung cấp. Lỗi xác thực, phân quyền, context mismatch, contract hoặc serialization kết thúc trước submit. Credential gốc, digest và proof nằm ngoài request gửi Kafka. Service truyền đúng `credential_id` phục vụ truy vết.

## Acceptance cases

| ID | Kết quả | Bằng chứng |
|---|---|---|
| PC-01 | PASS | Start và submit nhận receipt. Submit trước startup bị từ chối. |
| PC-02 | PASS | Sáu caller fake nhận đúng receipt dù callback về khác thứ tự. |
| PC-03 | PASS | Constructor, enqueue, poll, đọc kết quả và close gọi trên cùng một owner thread. |
| PC-04 | PASS | Ba delivery fake cùng pending. Close chỉ gọi khi shutdown. |
| PC-05 | PASS | Request pending và queued đều chiếm outstanding slot. |
| PC-06 | PASS | Completion trả đúng một slot cho request mới. |
| PC-07 | PASS | Submission vượt giới hạn bị từ chối rõ ràng và không vào adapter. |
| PC-08 | PASS | Native buffer full trả kết quả chưa enqueue sau một lần thử và giải phóng slot. |
| PC-09 | PASS | Callback thành công trả đúng topic, partition và offset. |
| PC-10 | PASS | Callback lỗi trả lỗi terminal, không có receipt. |
| PC-11 | PASS | Timeout trả kết quả chưa xác định cho cả queued và enqueued. |
| PC-12 | PASS | Chờ lại cùng handle nhận callback muộn. Enqueue chỉ chạy một lần. |
| PC-13 | PASS | Producer tiếp tục poll khi không có submission mới. |
| PC-14 | PASS | Submit trong lúc drain bị từ chối. |
| PC-15 | PASS | Close đang chạy vẫn hoàn tất request queued và pending đã nhận. |
| PC-16 | PASS | Close hết hạn báo đúng 1 queued, 1 pending, cùng trạng thái thread đang sống. Sau khi owner thoát, số đếm vẫn được ghi nhận và trạng thái là failed. |
| PC-17 | PASS | Lỗi poll đánh thức queued và pending với kết quả khác nhau. Startup lỗi hoặc quá hạn giữ đóng nhận submission. |
| PC-18 | PASS | Credential sai và source chưa bind đều không gọi submit. |
| PC-19 | PASS | Wire và key đúng contract. Kiểm tra SQLite connection đã đóng khi submit và khi đợi receipt. |
| PC-20 | PASS | ID có khoảng trắng bị từ chối sau tra cứu Registry, chưa gọi submit. |
| PC-21 | PASS | Args của submit, lỗi và log kiểm thử không có API key, secret, digest hay proof. |
| PC-22 | PASS | Kafka thật xác nhận và đọc lại đúng envelope. |
| PC-23 | PASS | Kafka thật xác nhận và đọc lại raw payload đúng giới hạn 262.144 byte. |
| PC-24 | PASS | Sáu request đồng thời có receipt riêng và đọc lại đúng bytes tại từng receipt. |

PC-01–PC-17 dùng fake producer xác định được callback. PC-18–PC-21 dùng Registry thật với migration và credential thử trên SQLite file tạm, cùng coordinator mock để kiểm tra đúng ranh giới gọi. PC-22–PC-24 dùng Kafka adapter và broker thật, dựng context tổng hợp cho fixture.

## Kafka thật

`backend/.venv/Scripts/python.exe -u scripts/verify-acquisition-producer.py` dùng broker Kafka 4.3.2 trên localhost. Lượt đầu tạo riêng `soc.test.int03b.v1`, 3 partitions, replication factor 1. Lượt sau dùng lại đúng topic. Consumer group cấu hình `soc-int03b-<run-id>` riêng, assign trực tiếp theo receipt và chỉ đọc. Harness đối chiếu topic, partition, offset, key, UTF-8 envelope, raw bytes, SHA-256 và source metadata. Fixture thử được giữ trên topic test theo retention hiện có.

| Run ID | PC-22 | PC-23 | PC-24 theo thứ tự caller |
|---|---|---|---|
| `28fc6c769372402fb45309101f4938cd` | `1:0`, 13 byte | `1:1`, 262.144 byte | `1:2`, `2:0`, `1:3`, `2:1`, `1:4`, `2:2` |
| `88a8e67a4d3e421ca96b5a720235b1a8` | `0:0`, 13 byte | `0:1`, 262.144 byte | `0:2`, `1:5`, `0:3`, `1:6`, `0:4`, `1:7` |

Cả hai lượt có latest offsets của `soc.raw.logs.v1` bằng `{0: 0, 1: 0, 2: 0}` trước và sau. Kafka và Neo4j đều healthy. Không có fault injection, thay đổi retention hoặc restart broker trong lượt kiểm tra.

## Regression và bảo toàn dữ liệu

| Kiểm tra | Kết quả |
|---|---|
| `backend/.venv/Scripts/python.exe -m pytest backend -q --basetemp backend/.pytest_cache/int03b-final --tb=short` | PASS 209/209, gồm 183 ca có sẵn và 26 ca mới. Có một cảnh báo deprecation Starlette/HTTPX đã biết. |
| `backend/.venv/Scripts/ruff.exe check backend scripts` | PASS. |
| `uv --no-config --offline lock --check --project backend --managed-python --no-python-downloads` | PASS với cache trong workspace. |
| `git diff --check`, `git diff --cached --check` và `git -c core.autocrlf=false diff --no-index --check -- /dev/null <file>` | PASS, gồm toàn bộ file INT.03B mới và các file INT.03A đang untracked. |
| So sánh SHA-256 trước/sau | PASS cho DB SOC, WAL, SHM, SQL migration 0001 và năm file INT.03A. |

## File bàn giao

- [Settings](../backend/src/soc_graphrag/core/config.py) và [`.env.example`](../.env.example).
- [KafkaProducer accessor](../backend/src/soc_graphrag/infrastructure/kafka/producer.py) và [Producer Coordinator](../backend/src/soc_graphrag/infrastructure/kafka/coordinator.py).
- [Acquisition Service](../backend/src/soc_graphrag/modules/acquisition/service.py).
- [Coordinator test](../backend/tests/test_producer_coordinator.py), [service test](../backend/tests/test_acquisition_service.py) và [adapter regression](../backend/tests/test_kafka.py).
- [Script smoke test](../scripts/verify-acquisition-producer.py) và báo cáo này.

## Điều kiện chuyển sang INT.03C

Không còn blocker trong INT.03B. Khi được giao INT.03C, gateway có thể dùng `AcquisitionService` và quản lý startup, shutdown của coordinator trong lifespan. Gateway cần áp giới hạn body khi đọc stream, chạy phần đồng bộ ngoài event loop và ánh xạ lỗi theo ngữ nghĩa delivery, nhất là các trường hợp outcome chưa xác định. Fault injection Acquisition thuộc INT.03D. C-E3 và C-E4 tiếp tục thuộc INT.04.
