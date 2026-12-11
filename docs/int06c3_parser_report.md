# INT.06C-3 – Reusable Structured & Text Parsers

## Interface và thuật toán

`ParserRegistry.defaults()` đăng ký `structured.generic` và `text.generic` version `1.0.0`. `ParserService(registry, config_registry)` dùng `requires_config` khi resolve route cho cả parse và preflight. Handler đăng ký tường minh vẫn có thể nhận `None` nếu hỗ trợ chạy không config. `ParsedRecord` giữ implementation reference, config reference, raw provenance và upstream issues.

| Handler | Hành vi |
| --- | --- |
| Structured | Đọc JSON Pointer hiện có. Kiểm tra điều kiện kiểu và scalar bằng AND, phân biệt missing/null, bool/int và int/float trong equality. Giữ toàn bộ cấu trúc JSON nguồn. |
| Text | Dùng fullmatch trên toàn bộ text. Đếm pattern khớp cú pháp trước khi trích capture. Required group thiếu bị từ chối, optional group vắng được bỏ qua, constants chỉ thêm cho rule duy nhất đã khớp. String giữ nguyên ký tự. Integer nhận dấu tùy chọn, tối đa 19 chữ số ASCII và miền signed 64-bit. |

Hai handler lấy record kind từ config và chỉ phát original event type từ rule đã khớp. Evidence lưu rule ID cùng JSON pointers hoặc tên capture group. Lỗi dữ liệu trả mã cố định, gồm `AMBIGUOUS_PARSE_RULE`, `INVALID_CAPTURE_VALUE`, `TEXT_TOO_LARGE` và `PARSE_TIMEOUT`. Kết quả thất bại không chứa record một phần.

## Dependency và giới hạn regex

`regex==2026.11.30` được thêm qua uv và khóa trong `backend/uv.lock`. Wheel CPython 3.12 Windows x64 đã cài và chạy với Python 3.12.16. Config dùng cùng engine ở `VERSION0` để kiểm và compile một lần. Parsing dùng lại compiled pattern từ snapshot. [Wheel và API timeout](https://pypi.org/project/regex/2026.11.30/)

Text tối đa 16.384 ký tự. Ngân sách matching là 100 ms cho cả record. Mỗi pattern nhận phần thời gian còn lại theo monotonic clock, với timeout native của engine. Watchdog chạy riêng trong test để phát hiện regressions bị treo. Config quản trị vẫn là ranh giới tin cậy của pattern.

`uv sync` gặp launcher API đang chạy khóa tệp cài đặt project. Dependency đã khóa được cài riêng bằng `uv pip install --no-deps`. API không cần dừng và `uv lock --check --offline` đạt.

## Kiểm thử

| Kiểm tra | Kết quả |
| --- | --- |
| Structured Parser | 26/26 PASS. |
| Text Parser | 19/19 PASS, gồm native timeout với watchdog, ngân sách chung, giới hạn input và parse từ snapshot không I/O. |
| Baseline INT.06 | 283/283 PASS. |
| Tổng | 328 PASS, 0 FAIL, 0 BLOCKED. |
| Ruff và uv lock check | PASS. |

Các ca C-3 dùng config fixture và payload tổng hợp. Baseline gồm SQLite tạm và mẫu B-3 đọc cục bộ. Ba production profile chưa có parser config chính thức. Không chạy full backend regression ngoài các bộ INT.06 được yêu cầu.

## Tệp và blocker

Thêm `normalization/parsers/handlers/{__init__,structured_parser,text_parser}.py`, `backend/tests/test_structured_parser.py`, `backend/tests/test_text_parser.py` và báo cáo này. Cập nhật `config_models.py`, `models.py`, `registry.py`, `service.py`, manifest và lockfile backend, cùng `docs/int06_design.md`.

Không có blocker còn lại. C-3 kết thúc ở ParsedRecord. Preflight theo config production, MappingInput Builder, Mapping Engine và Worker thuộc các bước sau.
