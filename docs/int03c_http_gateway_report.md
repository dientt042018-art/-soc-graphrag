# INT.03C – HTTP Gateway Integration

## Git và workspace

Workspace `D:\soc-graphrag`, nhánh `main`, HEAD `5236b817771607b1b0e71113c53e31ec8a0bdfe6`, index trống. Giữ các thay đổi chưa commit của INT.03A và INT.03B cùng `.gitignore copy`. INT.03C bổ sung settings vào file cấu hình có sẵn, thêm loại lỗi phân biệt JSON ở parser hiện có, và thêm gateway cùng kiểm thử. Không stage, commit hoặc push.

## Routes và contracts

| Route | Hành vi |
|---|---|
| `POST /api/v1/logs` | Loopback, một `ExternalMessage` v1.0, xác thực `Authorization: Bearer <API_KEY>`, `Content-Type: application/json` với UTF-8. Gateway sử dụng `AcquisitionService`; topic lấy từ `SOC_KAFKA_RAW_TOPIC`. |
| `GET /health/acquisition` | Loopback. `200` và `{"status":"ready"}` nếu admission mở, coordinator running và Kafka có metadata cho topic đã cấu hình. `503` và `{"status":"not_ready"}` nếu chưa khả dụng. |

`POST` ghi `received_at` UTC khi vào handler, trước khi đọc body. Gateway truyền `ExternalMessage`, credential được bọc bằng `SecretStr` và timestamp cho service. SQLite authorization kết thúc trước submit theo luồng INT.03B. `202` yêu cầu `DeliveryMetadata` từ callback Kafka và trả `status: accepted`, `message_id`, `delivery.topic`, `delivery.partition` và `delivery.offset`. Receipt xác nhận Kafka delivery. Archive, normalization và graph update thuộc các bước sau. Gateway giữ payload dưới dạng dữ liệu opaque và không sinh event time hay record ID.

Swagger dùng schema Pydantic của External Contract hiện có, Bearer security scheme và các response DTO cho receipt và lỗi. Gateway đọc `Request.stream()` một lần. `parse_external_json` giữ quy tắc strict JSON, kể cả cấm duplicate keys ở mọi cấp. Subclass `InvalidExternalJson` giúp chọn 400, vẫn giữ mã `invalid_contract` cho caller INT.03A. Schema và wire format External/Internal v1.0 giữ nguyên.

## Bảo vệ body, admission và cancellation

- Admission trước khi đọc body. Giới hạn mặc định 32 request trên mỗi API process, có thể override bằng `SOC_ACQUISITION_REQUEST_CAPACITY`. Nếu hết slot, gateway trả `503` mà chưa đọc stream hoặc submit. Gateway dùng worker pool có limiter riêng cho công việc ingestion, bao gồm parse, SQLite và chờ Kafka, để các lời gọi này không chiếm worker mặc định của Foundation.
- Giới hạn body 524.288 byte áp dụng với mọi request. Header `Content-Length` nếu có phải là một giá trị thập phân duy nhất và nằm trong giới hạn. Mỗi chunk được kiểm tra trước khi tích lũy, kể cả khi header vắng hoặc khai thấp. Nếu đọc xong và kích thước khai báo vẫn lệch thì trả `400`. Giới hạn raw 262.144 byte, envelope 786.432 byte và source config 65.536 byte dùng từ INT.03A.
- Body deadline mặc định 10 giây và có thể override bằng `SOC_ACQUISITION_BODY_TIMEOUT_S`. Nếu nhận disconnect trước khi đọc đủ, gateway bỏ request. Nếu đường truyền còn cho phép phản hồi, hết deadline trả `408` và body bị ngắt trả `400`. Header xác thực trùng hoặc mơ hồ bị từ chối. Content-Encoding chỉ hỗ trợ vắng hoặc một giá trị `identity`.
- Handler giữ slot trong giai đoạn đọc. Sau khi bắt đầu worker, task được shield khỏi cancellation do HTTP caller và tự trả slot khi xong. Nếu caller ngừng chờ hoặc socket đóng sau giai đoạn đọc body, công việc đồng bộ có thể tiếp tục. Gateway không xem cancellation là tín hiệu Kafka delivery đã bị hủy. Client retry giữ nguyên `message_id` và các trường external bất biến. Gateway không tự resend.

## HTTP error mapping

Response lỗi có `status`, `error.code`, `error.message` và `error.delivery_outcome`. `rejected` đi với `not_enqueued`, `unconfirmed` đi với `unknown`. Route trả thông báo cố định, tránh native exception message, credential, digest, payload và cấu hình nguồn.

| HTTP | Điều kiện | Delivery outcome |
|---:|---|---|
| 400 | JSON hỏng, UTF-8 sai, key trùng, `Content-Length` không hợp lệ hoặc body gián đoạn. | `not_enqueued` |
| 401 | Thiếu, sai, mơ hồ, revoked hoặc expired Bearer credential. Kèm `WWW-Authenticate: Bearer realm="soc-graphrag"`. | `not_enqueued` |
| 403 | Kết nối không phải loopback, source không được authorize hoặc context mismatch. | `not_enqueued` |
| 408 | Deadline đọc body. | `not_enqueued` |
| 413 | Body hoặc raw payload vượt giới hạn. | `not_enqueued` |
| 415 | HTTP Content-Type hoặc Content-Encoding không hỗ trợ. | `not_enqueued` |
| 422 | External contract, version hoặc Base64 không hợp lệ, kể cả payload rỗng. | `not_enqueued` |
| 500 | Lỗi nội bộ khi dựng envelope, serialization hoặc lỗi bất ngờ xảy ra trước service. | `not_enqueued` |
| 500 | Lỗi bất ngờ sau khi bắt đầu gọi service và chưa biết đã gửi hay chưa. | `unknown` |
| 503 | SQLite unavailable, HTTP admission đầy, coordinator unavailable hoặc đầy, native buffer đầy hoặc yêu cầu được xác nhận chưa enqueue. | `not_enqueued` |
| 503 | Callback báo lỗi hoặc trạng thái enqueue, worker hay shutdown chưa xác định. | `unknown` |
| 504 | Hết thời gian chờ xác nhận delivery. | `unknown` |

## Lifespan và health

Một coordinator, Source Registry service, Acquisition Service và Kafka Admin được tạo trong lifespan. Gateway không tạo producer khi import. Factory có thể thay thế trong kiểm thử. Foundation setup, coordinator start/close và Kafka metadata lookup được offload khỏi event loop. Shutdown đóng admission trước khi gọi `ProducerCoordinator.close()` với budget Settings mặc định 15 giây. Startup hoặc shutdown thất bại được báo bằng lỗi đã sanitize. Khi shutdown chưa hoàn tất, lỗi gồm số queued, pending và `owner_alive`.

Health yêu cầu topic có partition qua Kafka Admin metadata, dùng timeout `SOC_KAFKA_METADATA_TIMEOUT_S` mặc định 3 giây. Các GET đồng thời dùng chung một probe đang chạy. Đây là kiểm tra trạng thái hiện tại. Hai Foundation health routes giữ nguyên. Entry point development chỉ bind localhost và không dùng forwarded headers để xác định peer.

## Acceptance cases

| ID | Kết quả | Bằng chứng |
|---|---|---|
| GW-01 | PASS | Route POST đăng ký trên app và xuất hiện trong OpenAPI. |
| GW-02 | PASS | Message hợp lệ nhận 202 và đúng topic, partition, offset. |
| GW-03 | PASS | Request còn pending khi confirmation gate của fake chưa mở. |
| GW-04 | PASS | Thiếu, sai hoặc trùng Bearer trả 401 và challenge. |
| GW-05 | PASS | Source chưa bind hoặc context mismatch trả 403. |
| GW-06 | PASS | Registry thật từ chối credential revoked và expired. |
| GW-07 | PASS | JSON lỗi hoặc UTF-8 hỏng trả 400. |
| GW-08 | PASS | Sai schema, version và canonical Base64 trả 422. |
| GW-09 | PASS | Object có key trùng trả 400 trước submit. |
| GW-10 | PASS | Multipart, charset và content encoding không hỗ trợ trả 415. |
| GW-11 | PASS | Content-Length quá lớn trả 413 ngay cả khi hàm receive sẽ fail nếu bị gọi. |
| GW-12 | PASS | Stream thiếu Content-Length bị từ chối khi vượt cap. |
| GW-13 | PASS | Khai thấp Content-Length vẫn bị chặn tại ASGI ở chunk vượt cap. |
| GW-14 | PASS | Raw payload 262.144 byte nhận 202. Vượt một byte trả 413. |
| GW-15 | PASS | Timeout và disconnect khi body chưa đầy đều không submit, slot được dùng lại. |
| GW-16 | PASS | HTTP admission đầy từ chối trước khi đọc body. Coordinator đầy trả 503 `not_enqueued`. |
| GW-17 | PASS | Native buffer full trả 503 `not_enqueued`. |
| GW-18 | PASS | Caller timeout trả 504 `unknown`. |
| GW-19 | PASS | Callback lỗi trả 503 `unknown`, không có receipt. |
| GW-20 | PASS | Bảng credential bị thiếu trong DB tạm gây lỗi SQLite thật và trả 503 an toàn. |
| GW-21 | PASS | Bốn HTTP request đồng thời nhận receipt riêng, đối chiếu envelope theo offset. |
| GW-22 | PASS | Foundation live trả 200 trong khi ingestion vẫn đợi xác nhận. |
| GW-23 | PASS | Hủy task HTTP đang chờ giữ slot đến lúc công việc đồng bộ kết thúc. |
| GW-24 | PASS | Lifespan gọi start và close một lần ngoài event loop, đóng admission khi thoát. |
| GW-25 | PASS | Close chưa hoàn tất báo 1 queued, 2 pending và thread còn sống. |
| GW-26 | PASS | Health đổi đúng giữa ready và unavailable theo coordinator và metadata. Probe chạy ngoài event loop. |
| GW-27 | PASS | Không thấy key, secret, digest, raw bytes hoặc Base64 payload trong response và captured logs. Chi tiết lỗi bất ngờ được sanitize. |
| GW-28 | PASS | Swagger tải và OpenAPI khai báo Bearer, request body, receipt cùng các lỗi. |
| GW-29 | PASS | SQLite dump tạm khớp sau ingest. Test dùng coordinator fake và không ghi lên Kafka hoặc Neo4j. |
| GW-30 | PASS | Foundation health và Registry Read API đạt hồi quy. |

59 ca mới sử dụng FastAPI TestClient, HTTPX ASGITransport hoặc ASGI scope trực tiếp. Auth thực thi Registry với SQLite file tạm và credential thử. Coordinator và Kafka metadata là controlled fake hoặc mock. Fault injection và POST qua Kafka thật chưa chạy trong milestone này.

## Regression và trạng thái dữ liệu

| Kiểm tra | Kết quả |
|---|---|
| `backend/.venv/Scripts/python.exe -m pytest backend -q --basetemp backend/.pytest_cache/int03c-final --tb=short` | PASS 268/268, gồm 209 ca hồi quy và 59 ca mới. PRV-21 đổi kỳ vọng từ 404 sang 401 cho route mới thiếu credential và vẫn kiểm tra Registry chỉ đọc cùng SQLite snapshot. Một cảnh báo deprecation Starlette/HTTPX đã biết. |
| `backend/.venv/Scripts/ruff.exe check backend scripts` | PASS. |
| `uv --no-config --offline lock --check --project backend --managed-python --no-python-downloads` | PASS với cache trong workspace. |
| `git diff --check` và kiểm tra diff từ `/dev/null` cho file untracked trong phạm vi milestone | PASS. |
| Migration 0001 và DB SOC | PASS. SHA-256 của SQL, DB, WAL và SHM khớp trước/sau. Kiểm tra snapshot trong bộ nhớ sau khi xác nhận WAL rỗng thấy migration version 1 và đúng 1 Environment, 1 Client, 3 Sources, 3 Bindings, 0 credentials. |
| Kafka raw topic và Compose | PASS. Latest offsets trước/sau `{0: 0, 1: 0, 2: 0}`. Kafka 4.3.2 và Neo4j 5.26.34 healthy. Không tạo topic hoặc thay đổi cấu hình broker. |
| Readiness với dependency thật | PASS. Ba ASGI GET qua lifespan thật trả `200` gồm Foundation live, Foundation ready với SQLite tạm và Neo4j thật, và Acquisition ready với Kafka metadata thật. Không chạy HTTP POST hoặc ghi fixture trong kiểm tra này. |

## File bàn giao

- [Acquisition router, DTO và error mapping](../backend/src/soc_graphrag/api/acquisition.py).
- [Acquisition runtime](../backend/src/soc_graphrag/api/acquisition_runtime.py) và [FastAPI entry point](../backend/src/soc_graphrag/main.py).
- [Settings](../backend/src/soc_graphrag/core/config.py) và [`.env.example`](../.env.example).
- [External JSON parser](../backend/src/soc_graphrag/modules/acquisition/contracts.py) với subtype lỗi đọc JSON; không đổi schema.
- [Gateway integration tests](../backend/tests/test_acquisition_gateway.py) và [assertion hồi quy PRV-21](../backend/tests/test_source_provisioning.py).
- [README](../README.md) và báo cáo này.

## Điều kiện chuyển sang INT.03D

Không còn blocker trong phạm vi INT.03C. Khi được giao, INT.03D sẽ xác minh HTTP-to-Kafka trên topic riêng bằng credential thử trong SQLite tạm, đọc lại theo receipt và kiểm tra các kịch bản lỗi acquisition. Lần chạy INT.03C xác nhận semantics HTTP bằng fake và readiness thật. C-E3 và C-E4 tiếp tục thuộc INT.04.
