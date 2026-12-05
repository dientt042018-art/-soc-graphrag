# INT.03A – Ingestion Contracts & Validation

## Git và workspace

- Workspace `D:\soc-graphrag`, nhánh `main`. HEAD `5236b817771607b1b0e71113c53e31ec8a0bdfe6` (`feat: implement and verify source registry`).
- Trước khi thực hiện, index trống và working tree chỉ có `.gitignore copy` chưa track. Khi bàn giao, index vẫn trống và working tree có thêm năm file INT.03A liệt kê bên dưới, đều chưa track.

## External contract v1.0

| Trường | Kiểu và quy tắc |
|---|---|
| `contract_version` | Chuỗi literal `"1.0"`. |
| `message_id`, `external_source_id` | Chuỗi có nội dung, tối đa 128 ký tự mỗi trường. Phân biệt hoa thường, giữ nguyên khoảng trắng và biểu diễn Unicode. |
| `log_type_hint` | Chuỗi tối đa 128 ký tự hoặc `null`. Có thể bỏ trường này. |
| `content_type` | Chuỗi có nội dung, tối đa 256 ký tự. |
| `payload_encoding` | Chuỗi literal `"base64"`. |
| `payload` | Chuỗi Base64 chuẩn, có padding khi cần, đại diện cho ít nhất một byte. |

`validate_external_message` nhận một object đã đọc thành `dict`. `parse_external_json` nhận UTF-8 JSON bytes đã buffer. Pydantic bật strict validation và cấm trường thừa, bao gồm ID nội bộ và metadata của Simulator. Hai tiện ích từ chối array và scalar. Các trường văn bản từ chối Unicode control (`Cc`) và surrogate (`Cs`). Chuỗi bắt buộc chỉ có khoảng trắng bị từ chối. `content_type` và `log_type_hint` chỉ mô tả dữ liệu.

## Internal envelope v1.0

| Trường | Kiểu và nguồn |
|---|---|
| `envelope_version` | Chuỗi literal `"1.0"` do SOC đặt. |
| `contract_version`, `message_id`, `external_source_id`, `log_type_hint`, `content_type`, `payload_encoding`, `payload` | Giá trị từ external contract đã validate. `build_envelope` yêu cầu `external_source_id` khớp chính xác context. |
| `environment_id`, `client_id`, `source_id`, `binding_id`, `credential_id` | UUID từ `AuthorizedSourceContext`. |
| `producer_hint`, `source_type_hint` | Chuỗi tối đa 128 ký tự hoặc `null`, lấy từ context. |
| `source_config` | JSON object lấy từ snapshot riêng của `AuthorizedSourceContext`. Các envelope có bản sao lồng nhau độc lập. |
| `received_at`, `authorized_at` | `datetime` UTC. Bên gọi cung cấp thời điểm nhận. Context cung cấp thời điểm authorize. Giữ độ chính xác microsecond. |
| `payload_size_bytes`, `payload_sha256` | Số nguyên dương và SHA-256 dạng 64 ký tự hex viết thường, đều tính trên raw bytes. |

Envelope chỉ nhận các trường trong bảng. Fixture xác nhận không sinh `event_time` hay record ID. Config chỉ dành cho metadata nguồn và bị từ chối nếu chứa tên trường credential đã nhận diện hoặc giá trị khớp định dạng API key của Registry. `credential_id` là ID phục vụ truy vết. Repr ẩn payload, cấu hình và các chuỗi metadata tự do. Lỗi `IngestionError` dùng mã cố định, không chứa giá trị input hoặc tên trường tùy ý do client gửi.

## Giới hạn và kiểm tra toàn vẹn

| Dữ liệu | Giới hạn P0 | Điểm kiểm tra |
|---|---:|---|
| Base64 | 349.528 ký tự | Trước decode, suy ra từ raw limit. |
| Raw payload | 262.144 byte | Sau `base64.b64decode(..., validate=True)`. |
| HTTP body | 524.288 byte | Trên bytes đã buffer. Giới hạn đọc stream thuộc INT.03C. |
| Serialized source config | 65.536 byte | Theo kích thước compact UTF-8 JSON. |
| Serialized envelope | 786.432 byte | Sau serialize và trước parse khi deserialize. |

So sánh Base64 với kết quả encode lại từ raw bytes để từ chối padding thừa, pad bits khác chuẩn và whitespace. `ValidatedPayload` giữ raw bytes và digest. Serializer chạy lại validation của envelope. Deserializer tính lại kích thước và SHA-256 rồi so sánh với giá trị ghi trong envelope. Payload được bảo toàn kể cả CRLF, byte null và byte ngoài UTF-8.

Các mã lỗi hỗ trợ gồm `invalid_contract`, `unsupported_version`, `invalid_base64`, `empty_payload`, `payload_too_large`, `body_too_large`, `envelope_too_large`, `source_config_too_large`, `source_context_mismatch`, `serialization_failure` và `payload_integrity_mismatch`. HTTP status mapping thuộc INT.03C.

## Wire format và Kafka partition key

`serialize_envelope` xuất compact UTF-8 JSON bytes, giữ Unicode, dùng Base64 hiện có đúng một lớp. UUID xuất dạng chuẩn chữ thường có dấu gạch nối. Timestamp UTC xuất ISO 8601 với hậu tố `Z`. Reader external và internal từ chối key JSON trùng ở mọi cấp và số không hữu hạn, kể cả giá trị overflow như `1e999`. Reader internal đọc UUID và timestamp từ chuỗi rồi kiểm tra lại schema và toàn vẹn payload.

`build_partition_key` trả bytes UTF-8 của `<environment_uuid>:<source_uuid>`, dùng hai UUID canonical. Key ổn định khi message ID hay credential đổi và độc lập với dataset, scenario hoặc replay session.

### Đối chiếu kích thước Kafka

Đã dùng `kafka-configs.sh --describe --all` ở container hiện có để đọc giới hạn broker và topic. Adapter hiện dùng `confluent-kafka` 2.16.2 với librdkafka 2.16.0 và dùng mặc định về kích thước. Mức trần envelope 786.432 byte thấp hơn cả các mức dưới đây.

| Cấu hình | Byte | Bằng chứng |
|---|---:|---|
| Broker `message.max.bytes` | 1.048.588 | Đọc broker 1. |
| Broker `socket.request.max.bytes` | 104.857.600 | Đọc broker 1. |
| Topic `soc.raw.logs.v1` `max.message.bytes` | 1.048.588 | Đọc config hiệu lực, kế thừa broker. |
| Client `message.max.bytes`, `batch.size` | 1.000.000 mỗi mục | Mặc định theo tài liệu của phiên bản cài đặt. |
| Client `fetch.message.max.bytes` | 1.048.576 | Giá trị mặc định ban đầu theo partition. |

[Tài liệu cấu hình chính thức của librdkafka 2.16.0](https://github.com/confluentinc/librdkafka/blob/v2.16.0/CONFIGURATION.md)

Kiểm tra Kafka chỉ đọc cấu hình. Delivery của envelope cỡ lớn và fault injection chưa được chạy ở INT.03A.

## Message identity và retry

Identity là `(client_id, message_id)`. Client retry phải giữ nguyên `message_id` và các giá trị external bất biến, gồm `contract_version`, `external_source_id`, `log_type_hint`, `content_type`, `payload_encoding` và raw payload. SHA-256 hỗ trợ kiểm tra nội dung. `received_at` và `authorized_at` có thể đổi khi retry. Rotation chỉ đổi `credential_id` và giữ identity khi `client_id` và `message_id` giữ nguyên. Deduplication và lưu conflict thuộc Raw Consumer và SQLite Raw Store ở INT.04.

## Acceptance cases

| ID | Kết quả | Bằng chứng |
|---|---|---|
| AC-01 | PASS | Đọc object hợp lệ, cho phép bỏ hint và giữ nguyên chuỗi ID. |
| AC-02 | PASS | Từ chối version external và internal không hỗ trợ. |
| AC-03 | PASS | Từ chối từng trường bắt buộc bị thiếu. |
| AC-04 | PASS | Từ chối ID nội bộ và metadata dataset, scenario, replay. |
| AC-05 | PASS | Từ chối sai kiểu và sai literal encoding. |
| AC-06 | PASS | Từ chối JSON array. |
| AC-07 | PASS | Từ chối alphabet, padding, pad bits và whitespace sai. |
| AC-08 | PASS | Từ chối payload rỗng. |
| AC-09 | PASS | JSON UTF-8 round-trip đúng từng byte. |
| AC-10 | PASS | Plain text với CRLF và LF round-trip đúng từng byte. |
| AC-11 | PASS | Binary có NUL và byte ngoài UTF-8 round-trip đúng từng byte. |
| AC-12 | PASS | Kích thước và SHA-256 trùng với giá trị tính trực tiếp trên raw bytes. |
| AC-13 | PASS | Chấp nhận đúng raw cap, từ chối vượt cap sau decode và chặn chuỗi quá dài trước decode. |
| AC-14 | PASS | ID và metadata đúng context, receipt đúng timestamp SOC cung cấp. |
| AC-15 | PASS | Từ chối external ID lệch hoa thường hoặc khoảng trắng. |
| AC-16 | PASS | Thay đổi list lồng trong một snapshot không ảnh hưởng snapshot khác. |
| AC-17 | PASS | Round-trip đủ tập trường, giữ Base64, text UTF-8 và thời điểm UTC. |
| AC-18 | PASS | Reader từ chối bytes vượt 786.432. Serializer được kiểm tra tại biên bằng giới hạn giảm riêng trong test. |
| AC-19 | PASS | Key canonical giữ nguyên khi đổi message và credential. |
| AC-20 | PASS | Key đổi khi thay environment hoặc source. |
| AC-21 | PASS | Repr và lỗi công khai không lộ dữ liệu thử. Config có credential bị từ chối. |
| AC-22 | PASS | Giữ payload JSON không hợp lệ dưới dạng bytes, không sinh event time hay record ID. |

Ca bổ sung kiểm tra giới hạn chuỗi, control và surrogate, body đã buffer, duplicate keys, non-finite numbers, giới hạn config tính theo byte UTF-8, timestamp UTC và envelope có payload, length hoặc hash bị sửa. Các ca INT.03A dùng fixture tổng hợp và chạy trong process, gồm typed `AuthorizedSourceContext` được tạo trực tiếp. Không ghi DB SOC hoặc gửi log qua Kafka.

## Regression

| Kiểm tra | Kết quả |
|---|---|
| `backend/.venv/Scripts/python.exe -m pytest backend/tests/test_ingestion_contracts.py -q` | PASS 68/68. |
| `backend/.venv/Scripts/python.exe -m pytest backend -q --basetemp backend/.pytest_cache/int03a-full --tb=short` | PASS 183/183, gồm 115 ca hồi quy cũ và 68 ca mới. |
| `backend/.venv/Scripts/ruff.exe check backend scripts` | PASS. |
| `uv --no-config --offline lock --check --project backend --managed-python --no-python-downloads` | PASS với `UV_CACHE_DIR` trỏ vào `.uv-cache` của workspace. |
| `git diff --check`, `git diff --cached --check`, `git -c core.autocrlf=false diff --no-index --check -- /dev/null <file>` | PASS. Lệnh cuối kiểm tra đủ năm file mới trong khi index vẫn trống. |

Pytest chạy bằng Python 3.12.16. Bộ đầy đủ đã được chạy ngoài sandbox để các ca hiện có dùng socket loopback Windows, với SQLite thử nghiệm dưới thư mục cache của backend. Một cảnh báo deprecation có sẵn từ Starlette TestClient với HTTPX. Các test Kafka dùng mock.

## File bàn giao

- [acquisition/__init__.py](../backend/src/soc_graphrag/modules/acquisition/__init__.py)
- [acquisition/contracts.py](../backend/src/soc_graphrag/modules/acquisition/contracts.py)
- [acquisition/limits.py](../backend/src/soc_graphrag/modules/acquisition/limits.py)
- [test_ingestion_contracts.py](../backend/tests/test_ingestion_contracts.py)
- Báo cáo này.

## Giới hạn và điều kiện sang INT.03B

Không còn blocker trong phạm vi INT.03A. INT.03B có thể dùng các utility khi được giao. Coordinator sẽ nhận message đã validate, dùng `SourceRegistryService.authorize_ingestion`, cung cấp `received_at` UTC, gọi `build_envelope`, `build_partition_key` và `serialize_envelope` rồi chuyển key/value vào Kafka adapter. Source Registry hiện trim external ID khi tra cứu. Acquisition giữ nguyên input và kiểm tra equality với ID context để từ chối trường hợp chỉ khớp sau trim. Bước này chưa xác minh delivery qua coordinator hoặc HTTP gateway. C-E3 và C-E4 tiếp tục thuộc INT.04.
