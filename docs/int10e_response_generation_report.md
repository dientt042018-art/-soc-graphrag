# INT.10E – Báo cáo kiểm chứng

**Offline PASS. Gemini live NOT_RUN.** Lượt này không bật `--live`. Có 0 lượt gọi Gemini thật, nên chưa có token usage, latency hoặc kết quả review ngữ nghĩa live.

## Kết quả

| Phạm vi | Kết quả |
| --- | --- |
| INT.10E offline | 28 ca PASS. Bao phủ hai mode, authority và stage của citation, số đếm, hypothesis, giới hạn byte, dữ liệu log cài chỉ dẫn, clarification và fallback. |
| Wire Gemini | SDK thật qua HTTP mock. Xác minh một request structured JSON dùng `store=false`, không gửi graph ID trong payload. |
| Regression INT.09–INT.10E | 460 ca PASS, gồm 432 ca baseline INT.10D và 28 ca INT.10E. |
| Frontend INT.09E | 5 ca PASS. |
| Chất lượng mã | Ruff check, format và kiểm tra whitespace đạt. |

Lượt regression của INT.10E dùng bộ tập trung. Số liệu full backend của INT.10D vẫn là baseline lịch sử. Dữ liệu vận hành, schema, SQLite, Neo4j, Docker và Kafka nằm ngoài luồng kiểm thử INT.10E.

## File bàn giao

- `backend/src/soc_graphrag/modules/response_generation/` gồm `models.py`, `context_builder.py`, `prompts.py`, `validator.py`, `service.py` và `__init__.py`. Module dùng lại adapter INT.10A và model bàn giao INT.10C/D. Các file INT.10A–D hiện có được bảo toàn.
- `backend/tests/test_int10e_response_generation.py` kiểm chứng contract và fallback. `scripts/verify-int10e-response-generation.py` chạy offline hoặc trình bày kết quả tối đa năm câu live khi bật rõ ràng.
- `docs/int10e_response_generation.md`, báo cáo này và `docs/int10e_response_generation_verification.json` ghi contract, kết quả và phạm vi chưa kiểm chứng.

## Giới hạn

Context gửi Cloud giảm chi tiết nhận dạng và văn bản tự do. Với câu hỏi cần giá trị đã lược, giao diện sau này có thể resolve citation trong evidence store đã được cấp quyền. Trạng thái hypothesis, coverage và số liệu chính thức nằm trong trường backend. Kiểm tra JSON và citation không thể xác minh toàn bộ phát biểu trong văn bản do model sinh. Năm ca Gemini live dùng fixture tổng hợp. Cần review riêng diễn đạt và mức độ bám bằng chứng sau khi chạy.

[Lệnh kiểm chứng và tiêu chí review PowerShell](int10e_response_generation.md).
