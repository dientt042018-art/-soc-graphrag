# INT.03D – Acquisition Verification

## Workspace và cách ly kiểm thử

- Workspace `D:\soc-graphrag`, nhánh `main`, HEAD `5236b817771607b1b0e71113c53e31ec8a0bdfe6`. Index trống. Checksum của thay đổi INT.03A–C và `.gitignore copy` được đối chiếu trước và sau. INT.03D bổ sung harness và báo cáo, chưa stage hay commit.
- Python 3.12.16 từ venv của backend, Kafka 4.3.2 trên `127.0.0.1:9092`, Neo4j Community 5.26.34 trong cùng Compose project. Uvicorn chạy trong subprocess của harness, với cổng TCP loopback do OS cấp. HTTP client gửi qua socket thật.
- Harness dùng migration 0001 và provisioning thật trên SQLite tạm, áp dụng cấu hình development cho Suricata, OpenSSH và Ansible. Một credential thử được cấp bằng Source Registry Service. Credential chỉ được truyền qua bộ nhớ và Bearer header, nằm ngoài command-line, log và báo cáo.
- Trước mọi POST, parent đối chiếu PID/launcher, cổng, đường dẫn SQLite đang mở và Kafka topic mà runtime thực sự dùng. Cả database và Kafka topic được override bằng Settings truyền tường minh. File `.env` nghiệp vụ giữ nguyên.
- Kafka test topic `soc.test.int03d.v1` được tạo nếu thiếu, có 3 partitions và replication factor 1. Consumer của harness dùng group riêng theo run ID và đọc trực tiếp theo receipt. Kết quả được giữ theo retention hiện có của topic thử.

## Phương pháp đối chiếu

Mọi response 202 trong harness được đọc lại trên Kafka tại chính xác topic, partition và offset. So sánh message ID, environment, client, source, binding, credential ID, external source ID, hints, source config, partition key canonical, timestamps UTC, raw bytes, độ dài và SHA-256. `received_at` và `authorized_at` nằm trong khoảng xử lý HTTP và theo thứ tự mong đợi. Harness xác nhận không có trường event time hoặc record ID downstream. Receipt 202 xác nhận Kafka delivery. Raw archive và xử lý downstream thuộc các bước sau.

Các ca từ chối kiểm tra status, mã lỗi, `delivery_outcome` và đối chiếu latest offsets của test topic trước/sau. Harness kiểm tra phản hồi và envelope thử để phát hiện lộ key, secret, digest hoặc payload ngoài trường được phép. Với retry cùng ID và fields, hai delivery có receipt khác nhau. Hai ID khác nhau dùng cùng raw bytes cũng được broker xác nhận độc lập.

AV-17 dùng Uvicorn và Kafka thật, với HTTP admission override bằng 1. Một kết nối localhost giữ body chưa hoàn tất, request tiếp theo nhận 503 `not_enqueued`, rồi slot được dùng lại sau khi kết nối chậm đóng. Latest offsets đứng yên. Đây là kiểm tra HTTP admission.

## Tái lập

Chạy từ root repository bằng PowerShell với Docker Compose và backend venv hiện có. Harness chặn cấu hình broker/raw topic không khớp. Chế độ mặc định giữ Kafka hoạt động.

```powershell
backend/.venv/Scripts/python.exe -u scripts/verify-http-acquisition.py
```

Chế độ gián đoạn yêu cầu quyền tạm dừng broker và không có workload khác. Harness xác minh Docker context cục bộ, Kafka bind loopback, mạng Compose, consumer group và TCP connections trước khi dừng. `finally` khôi phục Kafka bằng Compose và kiểm tra lại cluster, container, volume, Neo4j và raw offsets.

```powershell
backend/.venv/Scripts/python.exe -u scripts/verify-http-acquisition.py --interrupt
```

Mã thoát của script là `0` khi đủ 26 PASS, `1` nếu có FAIL hoặc audit cuối thất bại, `2` khi thiếu ca do BLOCKED hoặc NOT TESTED. Dùng `$LASTEXITCODE` để đọc trong PowerShell. Cấu hình test giữ native delivery timeout 10 giây và dùng caller timeout 2,5 giây riêng cho server gián đoạn. Server bình thường giữ capacity 32 và caller timeout 12 giây.

## Các chỉnh sửa trong quá trình kiểm thử

Lần chạy đầu tạo topic nhưng dừng ở bước xác minh listener vì venv Windows chạy interpreter qua launcher có PID khác. Harness được sửa để xác minh PID trực tiếp hoặc PID cha, đồng thời vẫn kiểm tra cấu hình runtime và xác nhận đóng listener. Lần chạy lại qua startup và đọc lại receipt thành công. Kafka consumer kiểm chứng cũng dùng socket timeout 3 giây để tránh cảnh báo cấu hình khi health probe của test dùng deadline ngắn. Thay đổi nằm trong harness, không có chỉnh sửa mã nguồn sản phẩm.

Lượt `1ff26694feae4d92a3f025c567bfc658` dừng fault test ở preflight do bước lấy trạng thái group chưa đủ căn cứ để xác nhận an toàn. Broker vẫn chạy. Hai truy vấn chỉ đọc sau đó bằng librdkafka và CLI của broker đều thấy 11 group cũ ở trạng thái Empty, không có thành viên. Harness được bổ sung một metadata request trước khi lấy danh sách group, deadline dành riêng cho danh sách và chẩn đoán lỗi hoặc trạng thái cụ thể. Lượt cuối hoàn tất preflight và fault test.

## Kết quả từng acceptance case

Lượt không gián đoạn `76ee07072dd24bf98abe68877314d269` đạt 21 PASS và ghi AV-20–AV-24 là NOT TESTED. Lượt đầy đủ `9232d00b7a1041bbb7feed0641d8223b` đạt **26/26 PASS**, mã thoát 0. Tất cả tọa độ dưới đây thuộc topic thử.

| ID | Kết quả | Quan sát lượt đầy đủ |
|---|---|---|
| AV-01 | PASS | Uvicorn localhost, acquisition readiness HTTP 200. |
| AV-02 | PASS | Suricata JSON, HTTP 202, partition/offset `0:52`, 43 byte. |
| AV-03 | PASS | OpenSSH text, HTTP 202, `0:53`, 43 byte. |
| AV-04 | PASS | Ansible inventory JSON, HTTP 202, `0:54`, 46 byte. |
| AV-05 | PASS | Binary gồm byte ngoài UTF-8 và NUL, HTTP 202, `0:55`, 6 byte. |
| AV-06 | PASS | JSON khai báo nhưng raw JSON sai, HTTP 202, `0:56`, 21 byte. |
| AV-07 | PASS | Raw 262.144 byte, HTTP 202, `0:57`, đọc lại đúng bytes. |
| AV-08 | PASS | Đọc lại cả sáu receipt và đối chiếu đầy đủ metadata, key, timestamps, bytes và SHA-256. |
| AV-09 | PASS | Thiếu và sai Bearer credential đều trả HTTP 401. |
| AV-10 | PASS | Source chưa bind trả HTTP 403. |
| AV-11 | PASS | JSON hỏng và duplicate keys đều trả HTTP 400. |
| AV-12 | PASS | ID nội bộ do client khai, version sai và Base64 khác chuẩn đều trả HTTP 422. |
| AV-13 | PASS | HTTP body hoặc raw payload vượt cap đều trả HTTP 413. |
| AV-14 | PASS | Content-Type và Content-Encoding không hỗ trợ đều trả HTTP 415. |
| AV-15 | PASS | Latest offsets của test topic trước/sau nhóm bị từ chối đều là `{0: 58, 1: 0, 2: 0}`. |
| AV-16 | PASS | 16 POST đồng thời đều trả HTTP 202, đọc lại đúng 16 receipt tại partition 0, offsets 58–73. |
| AV-17 | PASS | Backpressure với HTTP admission capacity 1. Request thứ hai trả 503 `not_enqueued`, offsets không tăng. |
| AV-18 | PASS | Retry cùng ID và immutable fields trả HTTP 202 hai lần, `0:74` và `0:75`. |
| AV-19 | PASS | Hai message ID khác nhau dùng cùng bytes, HTTP 202 cả hai, `0:76` và `0:77`. |
| AV-20 | PASS | Khi Kafka dừng, readiness trả 503 và POST trả 504 sau 2,516 giây với outcome `unknown`. |
| AV-21 | PASS | Caller timeout 2,5 giây đối chiếu với native delivery timeout 10 giây. Response `caller_timeout_outcome_unknown`. |
| AV-22 | PASS | Sau khôi phục, đọc record `0:78` có đúng message ID của POST nhận 504 và đúng raw bytes/hash. |
| AV-23 | PASS | Readiness phục hồi HTTP 200, POST mới trả 202, đọc lại receipt `0:79`, 32 byte. |
| AV-24 | PASS | Foundation live trả HTTP 200 khi POST còn pending. |
| AV-25 | PASS | Lifespan đóng admission và owner thread thoát, queued/pending đều về 0. |
| AV-26 | PASS | Uvicorn subprocess thoát, các cổng test đóng và thư mục chạy được dọn. |

## Gián đoạn và khôi phục Kafka

Trước khi dừng, harness xác nhận Kafka chỉ bind loopback, không có container khác ngoài Neo4j trên mạng Kafka, 11 consumer group đều không hoạt động và 2 kết nối Kafka từ Windows đều thuộc chính harness. Kafka container `8a9797960a77`, Cluster ID `iUyD7dyN3UOAXB2QC3B_QA` và volume `soc-graphrag-dev_kafka-data` khớp trước và sau. Neo4j container `e5fa695e283e` giữ trạng thái healthy và thời điểm khởi chạy. Chỉ Kafka được dừng và khởi động lại.

Timed-out message `9232d00b7a1041bbb7feed0641d8223b-outage` được POST một lần duy nhất khi Kafka không khả dụng. Sau khôi phục, trước khi gửi request mới, test topic tăng từ `{0: 78, 1: 0, 2: 0}` lên `{0: 79, 1: 0, 2: 0}`. Record mới tại `0:78` khớp message ID và payload của request đã trả 504. HTTP 504 `unknown` vì thế có thể đi cùng một record đã đến broker. Harness không gửi lại request đó.

## Lifecycle, hồi quy và trạng thái dữ liệu

Lượt cuối dùng ba Uvicorn subprocess trên cổng localhost 61651, 61686 và 61696 cho luồng bình thường, admission và broker fault. Từng subprocess kiểm tra admission đã đóng và coordinator đã stopped với queued/pending bằng 0 trước khi tự thoát. Parent kiểm tra listener không còn nhận kết nối, SQLite tạm và marker của lượt thử được dọn. Shutdown khi còn pending được kiểm tra bằng test INT.03B/C trong bộ hồi quy, còn shutdown Kafka thật diễn ra sau khi hoàn tất phán định delivery.

| Kiểm tra | Kết quả |
|---|---|
| `backend/.venv/Scripts/python.exe -m pytest backend -q --basetemp backend/.pytest_cache/int03d-regression --tb=short` | PASS, 268 ca hiện có, một cảnh báo Starlette TestClient/HTTPX đã biết. |
| `backend/.venv/Scripts/ruff.exe check backend scripts` | PASS. |
| `uv --no-config --offline lock --check --project backend --managed-python --no-python-downloads` | PASS, dùng cache trong workspace. |
| `git diff --check`, index và whitespace các file untracked thuộc INT.03 | PASS. |
| DB SOC và migration 0001 | PASS. SHA-256 của DB, WAL, SHM và SQL migration khớp trước/sau. Trên snapshot SQLite trong bộ nhớ với WAL rỗng, thấy đúng 1 environment, 1 client, 3 sources, 3 bindings, 0 credentials, migration version 1. Registry tạm cũng có dump giống trước và sau các POST. |
| Kafka raw topic | PASS. Latest offsets trước và sau bằng `{0: 0, 1: 0, 2: 0}`. |
| Kafka readiness và Neo4j connectivity | PASS. Readiness và POST mới đạt sau khôi phục. Neo4j Community 5.26.34 thực thi `RETURN 1 AS ok`. |

## File bàn giao và điều kiện nghiệm thu

- [Harness HTTP-to-Kafka](../scripts/verify-http-acquisition.py).
- Báo cáo này.

INT.03A–D đã đủ bằng chứng để nghiệm thu phạm vi Acquisition. HEAD và index vẫn ở checkpoint trước, các thay đổi chờ checkpoint khi được yêu cầu. Kết quả bao gồm delivery Kafka, chưa bao gồm raw archive hoặc xử lý end-to-end. C-E3 và C-E4 tiếp tục thuộc INT.04.
