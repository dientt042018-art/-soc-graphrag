# INT.10A — Báo cáo nghiệm thu Query Understanding

**Nghiệm thu kỹ thuật PASS. Đánh giá live Gemini NOT_RUN.** Backend chuyển câu hỏi SOC thành objective có kiểu dữ liệu và dependency đã kiểm tra cho cả QUERY và INVESTIGATION. Lượt này không gửi request tới Gemini. Workspace và môi trường tiến trình không có cấu hình API key, và chế độ live chưa được bật.

## Triển khai

| File | Vai trò |
| --- | --- |
| `modules/query_understanding/models.py` | Contract `soc.query-understanding.v1`, trusted context, literals, tham chiếu objective và kết quả |
| `modules/query_understanding/prompts.py` | Prompt, danh mục INT.09 và JSON Schema Structured Outputs |
| `modules/query_understanding/validator.py` | Kiểm tra cấu trúc, DAG qua `graphlib`, nguồn/scope, thời gian, capability và correlation |
| `modules/query_understanding/service.py` | Parse, điều phối một lần gọi mặc định, tối đa một repair tùy chọn và bảo toàn request |
| `core/llm_config.py`, `infrastructure/llm.py` | Settings, adapter Gemini Interactions v1, giới hạn byte/token, timeout và lỗi đã sanitize |
| `backend/tests/test_int10a_query_understanding.py` | Unit tests dùng fake client và SDK thật qua `httpx.MockTransport` |
| `scripts/verify-int10a-query-understanding.py` | CLI mock mặc định, live opt-in, chấm smoke 5 câu hoặc toàn bộ 50 câu |
| `resources/query_understanding/evaluation.json` | 50 câu SOC tổng hợp có tiêu chí, chia đều 5 nhóm |
| `docs/int10a_query_understanding.md` | Thiết kế, cách cấu hình và chạy lại bằng PowerShell |

Các đường dẫn module ở đầu bảng nằm dưới `backend/src/soc_graphrag`. Đã cập nhật `backend/pyproject.toml`, `backend/uv.lock` và `.env.example`. Google Gen AI SDK **3.11.1** được pin cùng dependency bắc cầu. So sánh lockfile xác nhận không đổi phiên bản nào đã khóa trước đó. File `.env` hiện tại được giữ nguyên.

Adapter tắt lưu interaction, continuation, tool và transport retry. MockTransport ban đầu phát hiện SDK nâng lỗi HTTP/transport thành các lớp lỗi riêng của Interactions. Adapter đã được sửa theo đúng lớp lỗi và test chạy lại đạt. Request và response không được ghi log. [Interactions API](https://ai.google.dev/gemini-api/docs/interactions) · [Structured Outputs](https://ai.google.dev/gemini-api/docs/structured-output)

## Kết quả thực tế

| Kiểm thử | Kết quả |
| --- | --- |
| INT.10A pytest | 47/47 PASS |
| INT.09A–E | 105/105 pytest và 5/5 Node test PASS |
| Focused regression | 449/449 PASS |
| Full backend | 1.743 PASS, 61 FAIL, 61 ERROR, 13 SKIP và 803 subtest PASS |
| CLI mặc định | Mock READY, một DNS objective, exit 0 |
| Bộ 50 câu | 50/50 tiêu chí tương thích với fixture offline |
| Ruff, `git diff --check`, `git diff --cached --check`, `uv lock --check` | PASS |

Full backend trả exit 1. Cả **122/122** lỗi khớp node ID và trạng thái baseline. Không có lỗi mới, lỗi biến mất hoặc đổi trạng thái. Fixture ghi dữ liệu dùng kho riêng. Các mục cần Neo4j test container vẫn SKIP.

Snapshot SQLite và Neo4j trước/sau khớp INT.09E. SQLite giữ 266 raw và 266 normalized event. Neo4j giữ 266 Event, 66 Entity, 437 relationship, 266 ACK và 0 pending. Logical digest, membership, migration, catalog v2.1, fingerprint, runtime policy và 13 module pin được bảo toàn. Không chạy retrieval trong INT.10A, không replay, migrate hoặc sửa INT.09.

## Giới hạn và chạy lại

Kết quả offline kiểm chứng hợp đồng và rubric. Chưa có số đo thực tế về độ chính xác intent, bảo toàn constraint, chất lượng phân rã, latency hoặc token Gemini. Smoke opt-in giới hạn tối đa 5 request. Bộ 50 câu cần chọn `--full`; lượt đánh giá dừng khi gặp lỗi hạn mức hoặc truy cập theo chính sách CLI. Free Tier chỉ nên dùng câu hỏi tổng hợp hoặc dữ liệu công khai đã rà soát. [Điều khoản Gemini API](https://ai.google.dev/gemini-api/terms)

```powershell
$py = 'backend\.venv\Scripts\python.exe'
& $py scripts/verify-int10a-query-understanding.py
& $py -m pytest backend/tests/test_int10a_query_understanding.py -q
# Chỉ thực hiện khi đã cấu hình API key và chủ động bật live.
& $py scripts/verify-int10a-query-understanding.py --live --evaluate
```

Không commit, push hoặc bắt đầu INT.10B.

[Thiết kế và hướng dẫn](int10a_query_understanding.md) · [JSON nghiệm thu](int10a_query_understanding_verification.json)
