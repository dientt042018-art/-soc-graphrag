# INT.01B – Báo cáo tích hợp Kafka client

Đã xác minh Python trên Windows giao tiếp qua giao thức Kafka thật với broker tại `127.0.0.1:9092`. Adapter thực hiện metadata, produce với delivery callback, consume byte nguyên vẹn và commit offset tường minh. API và Worker Foundation chưa khởi tạo Kafka client và semantics của health endpoints giữ nguyên.

## Môi trường và dependency

| Thành phần | Phiên bản thực tế |
|---|---|
| Python | CPython `3.12.16` Windows AMD64 do uv quản lý |
| uv | `0.13.12` |
| confluent-kafka | `2.16.2` |
| librdkafka | `2.16.0` |
| Broker | Apache Kafka `4.3.2`, single-node KRaft, broker ID `1` |

Wheel `confluent_kafka-2.16.2-cp312-cp312-win_amd64.whl` có SHA-256 `62e4f21e05340b10bb36fbf10e2a5ebc068a60de8cbe66739ba8d6b543b88ba3`, khớp `uv.lock`. So sánh lockfile với Foundation HEAD xác nhận chỉ thêm `confluent-kafka` và cập nhật dependency list của project. Mọi phiên bản package đang có đều giữ nguyên. [Wheel trên PyPI](https://pypi.org/project/confluent-kafka/2.16.2/#files)

## File bàn giao và cấu hình

| File | Thay đổi |
|---|---|
| [backend/pyproject.toml](../backend/pyproject.toml), [backend/uv.lock](../backend/uv.lock) | Pin `confluent-kafka==2.16.2` và khóa wheel. |
| [core/config.py](../backend/src/soc_graphrag/core/config.py), [.env.example](../.env.example) | Sáu biến `SOC_KAFKA_*` và validation giá trị. |
| [infrastructure/kafka/](../backend/src/soc_graphrag/infrastructure/kafka/) | `__init__.py`, `admin.py`, `producer.py`, `consumer.py`, `errors.py`. |
| [backend/tests/test_kafka.py](../backend/tests/test_kafka.py) | 14 ca unit test và mock client. |
| [scripts/verify-kafka.py](../scripts/verify-kafka.py) | Smoke test có thể chạy lại qua broker thật. |
| `docs/int01b_kafka_client_report.md` | Báo cáo và hướng dẫn tái lập. |

| Biến | Mặc định |
|---|---|
| `SOC_KAFKA_BOOTSTRAP_SERVERS` | `127.0.0.1:9092` |
| `SOC_KAFKA_RAW_TOPIC` | `soc.raw.logs.v1` |
| `SOC_KAFKA_PRODUCER_CLIENT_ID` | `soc-graphrag-producer` |
| `SOC_KAFKA_CONSUMER_GROUP_ID` | `soc-graphrag-raw` |
| `SOC_KAFKA_DELIVERY_TIMEOUT_MS` | `10000` |
| `SOC_KAFKA_METADATA_TIMEOUT_S` | `3.0` |

## Interfaces, vòng đời và timeout

- **Admin.** `KafkaAdmin(settings).broker_metadata()` trả `BrokerMetadata(cluster_id, broker_ids)`, còn `topic_partition_count(topic)` trả số partition. Metadata gọi trên cluster với deadline cấu hình và tra topic trong kết quả, tránh tra trực tiếp một tên chưa tồn tại. `BrokerUnavailable`, `TopicUnavailable` và `KafkaTimeout` biểu diễn lỗi transport/broker, thiếu topic và timeout riêng. Client do caller tạo khi cần, không có thao tác provision hay lifecycle được gắn vào API.
- **Producer.** `KafkaProducer(settings).enqueue(topic, key, value, headers=...)` nhận key/value là `bytes`, trả `Delivery` sau khi local queue nhận. `poll(timeout_s)` chạy native callback. `wait_for_delivery(delivery, timeout_s=None)` poll đến deadline và chỉ trả `DeliveryMetadata(topic, partition, offset)` sau callback thành công với `acks=all` và idempotence bật. `KafkaBufferFull` nghĩa là message chưa enqueue. `KafkaDeliveryError` mang lỗi callback, còn `KafkaDeliveryTimeout` lúc caller hết thời gian chờ để ngỏ kết quả giao. Có thể đợi lại chính `Delivery` đó để nhận một callback đến muộn. Adapter không tự gửi lại payload và không `flush` mỗi lần gửi.
- **Producer shutdown.** `close(timeout_s=None)` gọi `flush` một lần với ngân sách hữu hạn. Nếu còn message pending, `KafkaShutdownTimeout.pending` cho biết số lượng và producer ngừng nhận enqueue mới. Caller có thể poll và gọi `close` lại để tiếp tục drain. Mặc định ngân sách chờ và drain lấy từ delivery timeout. Adapter đồng bộ dành cho một caller thao tác tại một thời điểm.
- **Consumer.** `KafkaConsumer(settings, group_id=...)` hỗ trợ `subscribe(topics)` hoặc `assign(topic, partition, offset)` với offset tuyệt đối. `poll(timeout_s)` trả `None` khi hết thời gian chờ hoặc `KafkaRecord` chứa topic, partition, offset, key, value và headers. Giữ byte, tombstone, thứ tự và tên header trùng. Hai chế độ auto commit và auto offset store đều tắt. `auto.offset.reset=error` đưa offset thiếu hoặc ngoài phạm vi ra cho caller qua `KafkaOffsetUnavailable`. Khi chưa có offset hợp lệ, caller có thể chỉ định offset bằng `assign`. `close()` đóng client mà không tự commit.
- **Commit.** `commit(record)` gửi đồng bộ offset **`record.offset + 1`** và trả offset đã được xác nhận cho đúng partition. Caller chịu trách nhiệm chỉ commit sau khi đã xử lý, và giữ tiến độ theo từng partition để tránh bỏ qua offset thấp hơn còn chưa xử lý. Adapter kiểm tra cả lỗi native và lỗi từng partition. Socket request timeout lấy từ metadata timeout, còn thời gian tổng của commit/close đồng bộ phụ thuộc retry và vòng đời của client native.

## Kết quả kiểm thử

| Kiểm tra | Kết quả | Quan sát |
|---|---|---|
| Wheel và import | PASS | `2.16.2` nạp thành công trong Python 3.12.16 trên Windows AMD64, librdkafka `2.16.0`. |
| Unit test và mock | PASS | 14 ca Kafka. Kiểm Settings, metadata không tự tạo topic, phân loại lỗi, enqueue/delivery, late callback, buffer full, shutdown, byte/header và explicit commit. |
| Metadata Kafka thật từ host | PASS | Cluster `iUyD7dyN3UOAXB2QC3B_QA`, broker `(1,)`. `soc.raw.logs.v1` có 3 partition. |
| Produce, delivery callback và consume từ host | PASS | Run `d9a6edb9bac347428bad15771c8bddb0` trên `soc.test.int01b.v1` dùng group riêng `soc-int01b-d9a6edb9bac347428bad15771c8bddb0`. Hai callback xác nhận partition `0`, offset `4` và `5`. Đọc lại đúng key/value, UTF-8 và byte không hợp lệ theo UTF-8, cùng headers trùng tên và giá trị null. |
| Offset commit và đóng client trên broker thật | PASS | Broker xác nhận offset tiếp theo `5` và `6`. `consumer.close()` và `producer.close()` trả về thành công. |
| Broker không khả dụng | PASS | Địa chỉ loopback được giữ bằng socket không listen, không dừng broker. Metadata request với timeout 1 giây trả `BrokerUnavailable` sau khoảng `1.00s`. |
| Raw topic và hạ tầng INT.01A | PASS | Latest offset của cả ba partition raw vẫn bằng `0`. Compose, listener và volume giữ nguyên. Kafka và Neo4j đang healthy. |
| Foundation pytest và Ruff | PASS | 19/19 bài pytest, gồm 5 bài Foundation và 14 bài Kafka. `ruff check backend scripts` đạt. |
| Lockfile và dependency consistency | PASS | `uv lock --check`, đồng bộ `--locked` trong venv kiểm thử riêng và `uv pip check` đều đạt. Đối chiếu TOML xác nhận không nâng dependency khác. |
| Neo4j | PASS | Driver thật trả `Neo4j 5.26.34 community`, `RETURN 1 AS ok` trả `1`. |
| Làm mới entry point ở `backend/.venv` | BLOCKED | Full `uv sync` gặp lỗi Windows 32 vì `soc-graphrag-api.exe` bị khóa. Đã đồng bộ cài đủ client vào venv chuẩn bằng `--inexact --no-install-project`, kiểm import và `uv pip check` đạt. Full lock sync và test suite chạy thành công trong venv thay thế trong workspace. |
| Fault injection nâng cao | NOT TESTED | Chờ INT.01C. |

Lượt smoke đầu tiên ghi nhận native client thử lại khi coordinator đang nạp trạng thái và vẫn nhận delivery callback thành công. Các lượt chạy xác minh đều viết vào topic test với run ID và group mới. Topic và dữ liệu test được giữ lại. Kafka và Neo4j tiếp tục chạy trong container hiện có, không qua restart trong INT.01B.

## Tái lập trên Windows PowerShell

Từ root workspace, khởi chạy Kafka theo [hướng dẫn INT.01A](../infra/kafka/README.md) nếu service đang dừng. Tạo topic smoke một lần hoặc chạy lại lệnh idempotent sau.

```powershell
docker compose -p soc-graphrag-dev exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:29092 --create --if-not-exists --topic soc.test.int01b.v1 --partitions 1 --replication-factor 1
```

Các lệnh sau tái lập trong venv kiểm thử độc lập. Biến PowerShell chỉ áp dụng trong phiên đang chạy lệnh.

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path (Get-Location).Path 'data/.dev-check/int01b-venv'
uv lock --check --project backend --managed-python --no-python-downloads
uv sync --locked --project backend --managed-python --no-python-downloads
$int01bBin = Join-Path $env:UV_PROJECT_ENVIRONMENT 'Scripts'
$int01bPython = Join-Path $int01bBin 'python.exe'
uv pip check --python $int01bPython
& (Join-Path $int01bBin 'ruff.exe') check backend scripts
& $int01bPython -m pytest backend -vv
& $int01bPython scripts/verify-kafka.py
& $int01bPython scripts/verify-neo4j.py
```

Nếu dùng venv mặc định khi launcher API không bị khóa, bỏ thiết lập `UV_PROJECT_ENVIRONMENT` và dùng `$int01bBin = Join-Path (Get-Location).Path 'backend/.venv/Scripts'`. Smoke script kiểm tra raw topic bằng metadata trước khi gửi vào `soc.test.int01b.v1`.

## Phạm vi INT.01C và Git

INT.01C cần chứng minh hành vi khi broker dừng trong lúc gửi, khi callback đến sau deadline, khi queue đầy, khi commit offset thất bại, và khi consumer gặp offset ngoài phạm vi hoặc rebalance trên broker thật. Cần kiểm retry, khả năng đọc lại và tách rõ các trường hợp delivery chưa biết kết quả. INT.01B đã kiểm endpoint cô lập và các nhánh tương ứng trong mock.

HEAD vẫn là `f8c34d75fd13d6fffa51bb17fece03075de95c68`, index sạch. Giữ các thay đổi chưa commit của INT.01A và file `.gitignore copy` có sẵn. Milestone hoàn thành với venv kiểm thử cô lập. Điểm hạn chế còn lại là làm mới launcher của venv mặc định khi executable được Windows giải phóng.
