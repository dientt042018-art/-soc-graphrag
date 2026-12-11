# INT.06A – Payload Decoder

## Kết quả kiểm thử

| Kiểm tra | Kết quả |
| --- | --- |
| `test_payload_decoder.py` | 84/84 PASS trên Python 3.12.16, gồm 73 ca hiện có và 11 ca bổ sung. |
| Ruff | `check` và `format --check` PASS trên 9 file Python liên quan. |
| SQLite tạm | Hai ca dùng SQLite 3.54.1, migration 0001 và 0002 cùng đường archive/read của RawRepository. Đối chiếu raw record, delivery receipts và trạng thái `PENDING` trước và sau decode. |

Các test bao phủ UTF-8, JSON lồng nhau, duplicate keys, nonfinite, float overflow, giới hạn số và depth, content type/charset, BOM, raw size/hash, text, JSON root, nhiều JSON documents, bảo toàn source snapshot và kết quả lặp lại. Hai lỗi native được giả lập để kiểm tra giới hạn số của Python và `RecursionError`. Ca riêng xác nhận lỗi lập trình vẫn được ném ra.

Các ca bổ sung xác minh registry mặc định, đăng ký trùng, media type chưa đăng ký, registry inject và dispatch media type mới bằng fake handler. Các ca kiểm tra thứ tự xác nhận raw payload rỗng, vượt giới hạn, sai kích thước, sai SHA-256, charset ngoài P0 và UTF-8 sai đều bị chặn trước handler.

## File

- `backend/src/soc_graphrag/modules/normalization/__init__.py`
- `backend/src/soc_graphrag/modules/normalization/decoder/{__init__,models,base,registry,service}.py`
- `backend/src/soc_graphrag/modules/normalization/decoder/handlers/{__init__,json_decoder,text_decoder}.py`
- `backend/tests/test_payload_decoder.py`
- `docs/int06_design.md` và báo cáo này

## Sai lệch và giới hạn

Cấu trúc và interface khớp phạm vi refinement. Các ca kiểm tra giới hạn số và lỗi parser chỉ đổi đích monkeypatch sang module JSON handler, giữ đầy đủ assertion hiện có. Registry mặc định vẫn hỗ trợ JSON object và text UTF-8. Dữ liệu kiểm thử là fixture tổng hợp, với hai ca dùng RawRepository và SQLite thật trong thư mục tạm. Lượt kiểm thử giới hạn ở decoder.
