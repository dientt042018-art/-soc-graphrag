# INT.06C-2 – Parser Configuration Models, Loader & Registry

## Interface thực tế

- `load_parser_config(path, validators=None)` đọc JSON UTF-8 strict và trả `LoadedParserConfig` với config đã xác thực cùng `ParserConfigReference` từ bytes gốc. `ConfigValidators.register(family, model)` mở rộng schema qua lớp con của `ParserConfig`.
- `ParserConfigRegistry.from_directory(directory, validators=None)` kiểm tra toàn bộ file trước khi trả snapshot bất biến. Registry từ chối config ID trùng kể cả khác version. Các lookup sau đó dùng bộ nhớ.
- `ParserService(registry, config_registry=None).parse(adapted)` tìm handler, kiểm kind, resolve config ID và kiểm family. Handler nhận config đã xác thực qua `parse(payload, *, config)`. Route không cấu hình nhận `None`. `ParsedRecord` giữ đúng config reference đã dùng. Handler phải trả record kind khớp config.
- `ParserService.preflight(profiles)` trả danh sách vấn đề theo profile. Fixture bao phủ family chưa đăng ký, config thiếu, config sai family và kind không tương thích, gồm ca JSON chiếu thành TEXT trước khi parse.

## Schema và validation

Common envelope dùng `schema_version=1`, `config_id`, `version`, `family`, `record_kind` và `rules`. Version, ID và JSON Pointer theo quy tắc Source Profile. Loader từ chối JSON sai, khóa trùng, số không hữu hạn và field ngoài schema. `PARSER_CONFIG_NOT_FOUND` và `PARSER_CONFIG_FAMILY_MISMATCH` trả `CONFIGURATION_ERROR` trước dispatch.

| Family | Quy tắc đã kiểm tra |
| --- | --- |
| Structured | Kiểu JSON tại pointer bắt buộc, scalar equality, pointer trùng, mâu thuẫn kiểu và event type phải có ít nhất một điều kiện làm căn cứ. |
| Text | Pattern Python hợp lệ, named groups đối chiếu đúng với declarations, required groups nằm trong captures, capture kiểu string/integer và constants scalar. Tên output trùng trong một rule bị từ chối. |

Giới hạn gồm 128 config mỗi directory, 65.536 byte mỗi file, 64 điều kiện structured và pointer tối đa 512 ký tự. Text giới hạn 32 rules, 32 captures và 32 constants mỗi rule, pattern tối đa 1.024 ký tự. C-2 chỉ biên dịch pattern từ cấu hình quản trị để kiểm cú pháp. C-3 còn phải kiểm soát độ dài input và chi phí matching, gồm backtracking.

## Kiểm thử

| Kiểm tra | Kết quả |
| --- | --- |
| Parser Config | 62/62 PASS. |
| Các bộ INT.06A/B/C-1 | 221/221 PASS, gồm 29 ca Parser Foundation. |
| Tổng | 283 PASS, 0 FAIL, 0 BLOCKED trên Python 3.12.16. |
| Ruff | Lint và format check PASS trên 10 file Python liên quan. |

C-2 dùng JSON tạm và fixture handler trong tiến trình. Kiểm thử xác nhận bổ sung family mới qua đăng ký validator và handler, giữ định danh và provenance, và parse sau khi xóa file config đã nạp. Bộ baseline chạy lại các ca SQLite tạm và mẫu B-3 ở chế độ chỉ đọc.

## File, sai lệch và giới hạn

Thêm `normalization/parsers/{config_models,config_loader,config_registry}.py` và `backend/tests/test_parser_config.py`. Cập nhật `normalization/parsers/{__init__,base,models,service}.py`, fixture C-1 và `docs/int06_design.md`.

Không có blocker. C-2 dùng handler fixture và chưa chạy regex trên log thật. Production profiles chưa bật preflight bắt buộc. Thuật toán parser và config sản phẩm thuộc C-3 hoặc các bước sau.
