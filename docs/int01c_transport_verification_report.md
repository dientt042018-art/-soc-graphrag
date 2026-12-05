# INT.01C – Xác minh Kafka transport

## Môi trường và xử lý vướng mắc INT.01B

Workspace `D:\soc-graphrag`, nhánh `main`, HEAD `f8c34d75fd13d6fffa51bb17fece03075de95c68`. Giữ các thay đổi chưa commit của INT.01A và INT.01B. Kiểm tra bằng CPython `3.12.16` Windows AMD64, `confluent-kafka 2.16.2`, `librdkafka 2.16.0`, uv `0.13.12` và Apache Kafka `4.3.2` tại `127.0.0.1:9092`.

| Kiểm tra | Kết quả | Quan sát |
|---|---|---|
| Xác định và giải phóng launcher | PASS | Xác định `backend/.venv/Scripts/soc-graphrag-api.exe` PID `35376`, với hai Python con `37748` và `32936`. Người dùng cho phép dừng cây API. Dừng leaf `32936`, các launcher thoát và uv thay được entry point. API được để ở trạng thái đã dừng. |
| Venv mặc định | PASS | `UV_PROJECT_ENVIRONMENT` không được thiết lập trong phiên thực thi. Full `uv sync --locked` cập nhật lại editable backend trong `.venv` hiện có. `sys.executable` xác nhận `D:\soc-graphrag\backend\.venv\Scripts\python.exe`. |
| Consumer group mặc định | PASS | `Settings`, `.env.example` và giá trị hiệu lực cùng dùng `soc-raw-ingestion-v1`. Kiểm tra theo tên biến xác nhận `.env` và phạm vi Process/User/Machine không có override. Không xuất nội dung secrets. |

## Phương pháp kiểm thử

Topic thử `soc.test.int01c.v1` có 3 partition và replication factor 1. Harness chỉ produce vào topic này và tính UUID riêng cho từng lượt. Mỗi ca consumer dùng group `soc-int01c-<run-id>-<case>`. Offset đầu được seed tường minh qua native Consumer và xác minh bằng OffsetFetch. Các consumer adapter thử nghiệm giữ `auto.offset.reset=error`, tắt auto commit và auto offset store như trong Foundation client.

`--interrupt` chỉ chạy sau khi kiểm tra trạng thái group, các container cùng mạng Compose, kết nối TCP Windows tới cổng 9092 và raw offsets. Không quan sát thấy workload nghiệp vụ đang dùng broker lúc thử. Nhánh này dừng riêng `kafka`, sau đó khôi phục bằng `up --no-deps --no-recreate --wait` trong `finally`. Harness giữ cùng container, named volume và Cluster ID. Metadata request, poll, delivery wait, shutdown và các lệnh Compose đều có ngân sách thời gian. Subprocess của ca commit trong lúc mất broker có deadline 20 giây để tách thời gian chờ của native client khỏi giới hạn của harness.

Mọi ca transport bên dưới gọi Kafka thật. Ca queue đầy thay đúng tham số queue của native producer qua factory patch và vẫn dùng librdkafka cùng Docker broker thật. Fixture tạo record ở partition tường minh bằng native Producer. Pytest tách riêng các unit test/mock của INT.01B và regression Foundation.

## Kết quả producer và consumer

Lượt harness đầy đủ cuối cùng `5f2bd3bbf5544846a839acbdf1ab0fad` thoát mã `0`. Raw topic có latest offset `{0: 0, 1: 0, 2: 0}` trước và sau. Các số offset trong bảng thuộc topic kiểm thử.

| ID | Điều kiện ban đầu và mong đợi | Kết quả | Quan sát thực tế |
|---|---|---|---|
| P-01 | Broker healthy. Enqueue ba giá trị cùng key, đọc lại theo metadata xác nhận. | PASS | Callback xác nhận partition `1`, offset `6..8`. Đúng thứ tự, bytes UTF-8 và nhị phân, key có byte không hợp lệ UTF-8, header trùng tên và giá trị null. |
| P-02 | Dừng Kafka trước enqueue. Deadline caller 0,15 giây phải để kết quả chưa xác định. | PASS | Enqueue thành công rồi `KafkaDeliveryTimeout`. Cùng `Delivery` vẫn pending. P-05 xác nhận sau đó record thực sự tới broker. |
| P-03 | Broker dừng, producer thật có queue capacity 1 và đã có một message pending. | PASS | Enqueue thứ hai bị `KafkaBufferFull` trước khi vào queue. Sau phục hồi, latest offsets chỉ tăng đúng một record thuộc P-05. |
| P-04 | Producer riêng dùng delivery timeout 1 giây khi broker dừng. | PASS | Callback lỗi terminal `_MSG_TIMED_OUT`, adapter trả `KafkaDeliveryError`. Record này không xuất hiện trong phần log tăng thêm của lần thử. |
| P-05 | Gọi `close(0.05)` khi producer còn pending, khôi phục broker trong ngân sách retry 90 giây rồi chờ cùng `Delivery`. | PASS | `KafkaShutdownTimeout.pending=1`. Sau phục hồi, cùng `Delivery` xác nhận partition `2`, offset `11`; lần close tiếp theo hoàn tất. Đọc lại đúng record, chỉ record này làm tăng offset trong khoảng thử. |
| C-A | Seed offset `{0: 8, 1: 9, 2: 5}` cho group mới. Đọc, đóng, rồi subscribe lại với cùng group. | PASS | Cả hai consumer đọc đúng cùng các record đầu. Offset đã commit không đổi sau poll và close. |
| C-B | Sau khi commit record ở partition `1`, tạo consumer mới trong cùng group. | PASS | Đọc đầu ở `{0: 8, 1: 10, 2: 5}`, đúng với committed offsets. |
| C-C | Đọc ở cả ba partition và chỉ gọi `commit` cho partition `1`. | PASS | Broker đổi `{0: 8, 1: 9, 2: 5}` thành `{0: 8, 1: 10, 2: 5}`. |
| C-D1 | Group mới, subscribe khi chưa có offset. | PASS | Adapter trả `KafkaOffsetUnavailable` từ `_AUTO_OFFSET_RESET`. Không đọc record fallback. |
| C-D2 | Assign partition `0` tại latest offset cộng 10.000. | PASS | Adapter trả `KafkaOffsetUnavailable` từ `_AUTO_OFFSET_RESET`. Không tự reset. |
| C-E1 | Broker healthy, commit vào partition `99` không tồn tại của topic test, với group có ba offset đã seed. | PASS | Broker trả `UNKNOWN_TOPIC_OR_PART`, adapter ném `TopicUnavailable`. Ba offset hợp lệ vẫn `{0: 10, 1: 11, 2: 7}`. |
| C-E2 | Khởi chạy commit tường minh khi broker đã dừng. Đối chiếu offset của group sau phục hồi. | PASS cho kiểm soát deadline và đối chiếu offset | Subprocess không nhận xác nhận trước 20 giây. Harness kết thúc tiến trình kiểm thử và xem kết quả là chưa xác định cho tới lúc đọc lại. Broker giữ `{0: 13, 1: 14, 2: 10}` sau phục hồi. |
| C-E3 | Chờ callback/kết quả lỗi native của commit trong outage dài hơn deadline của harness. | BLOCKED | Commit đồng bộ của librdkafka không trả kết quả trong 20 giây dù socket timeout đã cấu hình. Không kết luận về mã lỗi cuối hoặc bound của API native từ lần này. |
| C-E4 | Broker đã ghi commit rồi phản hồi bị mất trên đường về. | NOT TESTED | Lần gián đoạn dừng broker trước khi gửi commit. Chưa tạo tình huống broker ghi offset thành công nhưng client mất phản hồi. |
| C-F | Consumer đầu đã đọc các head mà chưa commit, consumer thứ hai join cùng group. | PASS | Broker chuyển assignment `[0,1,2]` thành `[[0,1],[2]]`. Consumer thứ hai đọc lại head chưa commit ở partition `2`. Committed offsets giữ nguyên. |

Lần chạy thử đầu phát hiện AdminClient giữ metadata cũ sau restart và `ListOffsets` trả `FENCED_LEADER_EPOCH`. Harness hiện tạo AdminClient mới sau khi service healthy. Lượt cuối xác minh recovery với cùng Kafka container `8a9797960a77`, volume `soc-graphrag-dev_kafka-data` và Cluster ID `iUyD7dyN3UOAXB2QC3B_QA`. Không cần đổi Kafka adapter để xử lý cache của chính harness.

## Ngữ nghĩa bàn giao

- Enqueue xác nhận local queue đã nhận. Delivery metadata chỉ có sau callback thành công. `KafkaBufferFull` báo record chưa enqueue, còn caller deadline có thể hết trước khi broker xác nhận một record đã enqueue. Lần xác minh đọc được record từ cùng handle sau phục hồi mà không resend. Kết quả terminal của ca hết delivery timeout chỉ xác nhận những gì quan sát được trên broker của lượt thử.
- Commit là offset tiếp theo và theo từng partition. Khi triển khai worker, chỉ commit qua prefix offset đã xử lý xong liên tục trên partition đó. Commit offset cao hơn khi offset thấp hơn còn chưa xử lý sẽ bỏ qua record thấp hơn trong lần resume. Khi commit thiếu xác nhận, kiểm tra broker offset trước khi suy luận trạng thái.
- Replay/rebalance được xác minh ở lớp Kafka transport. Chưa có bằng chứng về xử lý nghiệp vụ exactly-once, chống mất log end-to-end hoặc phối hợp commit Kafka với lưu raw.

## File thay đổi

- [`backend/src/soc_graphrag/core/config.py`](../backend/src/soc_graphrag/core/config.py) và [`.env.example`](../.env.example) dùng group mặc định theo Baseline v1.1.
- [`backend/tests/test_kafka.py`](../backend/tests/test_kafka.py) thêm unit test cho group mặc định.
- [`scripts/verify-kafka-transport.py`](../scripts/verify-kafka-transport.py) thêm harness thật để chạy lại.
- Báo cáo này. Phiên bản dependencies, lockfile, Compose, listener, CDM5, frontend và các Kafka adapter giữ theo baseline INT.01B.

## Regression và trạng thái cuối

| Kiểm tra | Trạng thái | Quan sát |
|---|---|---|
| Foundation pytest và Kafka unit tests | PASS | 20/20, gồm 5 ca Foundation và 15 ca Kafka unit/mock. |
| Ruff và `git diff --check` | PASS | Ruff đạt. Git chỉ cảnh báo line-ending theo cấu hình Windows hiện tại. |
| Lockfile, full sync và consistency | PASS | `uv lock --check`, `uv sync --locked` và `uv pip check` trong `backend/.venv`, 30 package tương thích. |
| Smoke INT.01B | PASS | Dùng venv mặc định, đọc metadata của broker, nhận callback và đọc lại hai record byte trên `soc.test.int01b.v1`, partition `0` offsets `6` và `7`; commit `7` và `8`. Cổng cô lập trả `BrokerUnavailable` sau khoảng 1,01 giây. |
| Kafka và raw topic | PASS | Kafka healthy sau lần restart cuối. Container ID, Cluster ID và volume Kafka giữ nguyên. Latest offsets raw vẫn `0,0,0`. |
| Neo4j | PASS | `5.26.34 community` healthy, `RETURN 1 AS ok` trả `1`. ID container, thời điểm khởi chạy và volume giữ nguyên qua hai lần gián đoạn Kafka. |

API launcher vẫn dừng sau lần cập nhật được cho phép. Dữ liệu kiểm thử trên topic riêng vẫn tồn tại theo retention. Git index không có thay đổi staged. HEAD giữ Foundation checkpoint và không có commit hoặc push trong INT.01C.

## Tái lập trên Windows PowerShell

Chạy ở root repository với PowerShell 7 và Docker Engine đang hoạt động. Chuẩn bị venv mặc định theo [hướng dẫn INT.01B](int01b_kafka_client_report.md). Lệnh provisioning chỉ tạo topic test nếu chưa có.

```powershell
docker compose -p soc-graphrag-dev exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:29092 --create --if-not-exists --topic soc.test.int01c.v1 --partitions 3 --replication-factor 1
backend/.venv/Scripts/python.exe -u scripts/verify-kafka-transport.py
```

Thêm `--interrupt` khi được phép tạm gián đoạn Kafka của workspace và đã kiểm tra có thể dừng broker. Giữ volume và topic test để kiểm chứng lại. Mỗi lượt ghi fixture mới.

```powershell
backend/.venv/Scripts/python.exe -u scripts/verify-kafka-transport.py --interrupt
uv --no-config sync --locked --project backend --managed-python --no-python-downloads
uv --no-config lock --check --project backend --managed-python --no-python-downloads
uv --no-config pip check --python backend/.venv/Scripts/python.exe
backend/.venv/Scripts/ruff.exe check backend scripts
backend/.venv/Scripts/python.exe -m pytest backend -q
backend/.venv/Scripts/python.exe scripts/verify-kafka.py
backend/.venv/Scripts/python.exe scripts/verify-neo4j.py
git diff --check
```

## Checkpoint INT.01 và yêu cầu chuyển tiếp INT.04

**INT.01 hoàn thành có điều kiện.** Các kiểm tra broker, client, transport và hồi quy đã được ghi trong [INT.01A](int01a_kafka_broker_report.md), [INT.01B](int01b_kafka_client_report.md) và báo cáo này. Hai yêu cầu sau được chuyển tiếp sang INT.04 với trạng thái xác minh hiện tại.

| Ca | Trạng thái tại checkpoint | Yêu cầu kiểm chứng của INT.04 |
|---|---|---|
| C-E3 | BLOCKED | Xác minh kết quả lỗi và thời gian chờ của native synchronous commit trong tình huống broker gián đoạn quá 20 giây. Ghi riêng deadline của caller và kết quả native. Đối chiếu committed offset trên broker sau phục hồi. |
| C-E4 | NOT TESTED | Kiểm chứng tình huống broker đã ghi offset nhưng client mất phản hồi. Xác nhận offset trực tiếp trên broker, quan sát điểm resume của cùng group thử nghiệm và ghi rõ cách xử lý kết quả commit chưa xác định. |

Khi xây dựng acquisition, cần thiết lập offset ban đầu, xử lý commit thiếu xác nhận và chỉ commit sau mốc lưu trữ bền vững do worker xác định. Checkpoint này dừng trong phạm vi INT.01.
