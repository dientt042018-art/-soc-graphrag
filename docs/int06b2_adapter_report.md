# INT.06B-2 – Generic Adapter & AdaptResult

## Interface thực tế

- `SourceAdapterService(registry).adapt(decoded: DecodeResult) -> AdaptResult` gọi ProfileSelector, đối chiếu đầy đủ reference trong cùng snapshot và gọi GenericAdapter mặc định.
- `Adapter.adapt(decoded, selected, evidence)` nhận profile đã chọn và chỉ áp dụng `adaptation.payload_pointer` cùng `output_kind`. Có thể inject Adapter qua tham số `adapter` để kiểm thử bước điều phối.
- `AdaptedRecord` giữ đối tượng decode và raw record gốc, ID, profile reference, pointer, producer candidate, parser route, selection evidence và warning từ decoder. Payload JSON là bản sao sâu. Thất bại trả stage cùng mã lỗi và không chứa record một phần.

## Ví dụ

| Input đã decode | Pointer và output kind | Kết quả |
| --- | --- | --- |
| `{"event":{"items":[1]},"wrapper":"fixture"}` | `/event`, `JSON_OBJECT` | `{"items":[1]}` |
| `{"line":"  Tiếng Việt\r\n"}` | `/line`, `TEXT` | Giữ nguyên hai dấu cách đầu và CRLF. |
| `{"event":null}` | `/event`, `JSON_OBJECT` | `ADAPTATION/PAYLOAD_KIND_MISMATCH`. |
| `{"other":{}}` | `/event`, `JSON_OBJECT` | `ADAPTATION/PAYLOAD_PATH_NOT_FOUND`. |

## Kiểm thử

| Bộ kiểm thử | Kết quả |
| --- | --- |
| `test_source_adapter.py` | 31/31 PASS. |
| `test_source_profiles.py` | 74/74 PASS. |
| `test_payload_decoder.py` | 84/84 PASS. |
| Ruff | Lint và format check PASS trên 20 file Python liên quan. |

Tổng 189/189 ca trên Python 3.12.16. Adapter được kiểm bằng fixture tổng hợp. Bộ Decoder hiện có gồm hai ca dùng SQLite tạm. Các ca B-2 xác minh tách bản sao, xác nhận reference gồm version và SHA-256, xử lý lỗi theo stage và chạy không cần đọc lại file profile sau startup.

## File, giới hạn và blocker

- Thêm `source_adapter/{base,generic_adapter,service}.py` và `backend/tests/test_source_adapter.py`.
- Cập nhật `source_adapter/{__init__,models}.py` và `docs/int06_design.md`. Thêm báo cáo này.
- P0 chỉ chiếu JSON object hoặc text hợp lệ theo một pointer. Producer là candidate. Parser, Mapping, Worker và profile sản phẩm thuộc các bước sau.
- Không phát hiện blocker hoặc sai lệch.
