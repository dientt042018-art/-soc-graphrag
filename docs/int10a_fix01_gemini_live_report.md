# INT.10A-FIX.01 — Chẩn đoán Gemini Live Integration

**Live BLOCKED.** Đã sửa ranh giới tích hợp và bổ sung chẩn đoán, nhưng chưa xác nhận nguyên nhân gốc của lần Q01 lỗi trên máy chủ. Không tìm thấy API key trong môi trường tiến trình, `.env` dự án hoặc biến Windows được lưu. Lượt này không gửi request live và không chạy bộ 50 câu.

## Điều đã xác minh

Request REST do người dùng chạy thành công dùng `/v1beta/interactions`, model `gemini-3.5-flash-lite`, `store=false` và một schema đơn giản. Phản hồi `completed` có `CONNECTION_OK` và 14 token. Q01 trước sửa chỉ cung cấp `API_FAILURE`; chưa có HTTP status hoặc mã lỗi Gemini từ lần đó.

Dùng SDK **3.11.1** đang cài, chặn HTTP ở `MockTransport` để kiểm tra request thực tế SDK tạo. Các response của lượt này là fixture.

| Kiểm tra | Quan sát |
| --- | --- |
| SDK beta, schema đơn giản | `POST /v1beta/interactions`, bốn trường body `model`, `input`, `store`, `response_format`. SDK đọc text của step `model_output` thành `output_text`. |
| SDK v1, schema đơn giản | Cùng shape body và cách đọc response, khác đường dẫn `/v1/interactions`. |
| Q01 trước sửa | `POST /v1/interactions`, thêm system instruction và cấu hình tối đa 3.072 output token. Schema **3.613 byte**, có 3 `maxItems`, 3 `minimum`, 3 `maximum`, 13 `anyOf` và 7 `$ref`. |
| Q01 sau sửa | `POST /v1beta/interactions` theo mặc định. Schema **3.425 byte**, bỏ cận mảng và số ở provider. Các cận còn nguyên ở Pydantic. |

SDK truyền schema không đổi qua HTTP transport. Đường dẫn khác nhau và schema Q01 có nhiều ràng buộc hơn là hai biến cần cô lập. Google tài liệu hóa lỗi HTTP 400 khi schema vượt giới hạn độ phức tạp, nhưng chưa có phản hồi live để quy lỗi Q01 cho phiên bản API hay bộ biên dịch schema. Bằng chứng hiện tại không chỉ ra lỗi key hoặc Free Tier. [Structured Outputs](https://ai.google.dev/gemini-api/docs/structured-output) · [Google Gen AI SDK 3.11.1](https://pypi.org/project/google-genai/3.11.1/)

## Thay đổi

- `backend/src/soc_graphrag/core/llm_config.py:25` và `infrastructure/llm.py:130` dùng `v1beta` theo request REST đã xác nhận. Có thể chọn `v1` tường minh. Không đổi model, SDK, timeout, giới hạn token hoặc chính sách không retry.
- `modules/query_understanding/prompts.py:43` giảm độ phức tạp của schema gửi Gemini. Contract Objective, Pydantic validation, DAG, domain validation và quyền truy cập giữ nguyên.
- `infrastructure/llm.py:71` giữ exception class, HTTP status, provider code đã lọc, giai đoạn và thông báo an toàn. Không chuyển nguyên văn message, body, header hoặc request. `models.py` và `service.py` chuyển diagnostic vào kết quả, rồi CLI đưa vào từng case. CLI live lỗi bỏ trường chứa câu hỏi gốc.
- `scripts/verify-int10a-query-understanding.py:144` có bốn probe tổng hợp, mỗi probe gửi tối đa một request. `.env.example` và tài liệu thiết kế ghi cấu hình mới.

## Kiểm thử sau sửa

- **50/50 test INT.10A PASS.** Ca hồi quy mô phỏng Q01 nhận HTTP 400 `INVALID_ARGUMENT` và kiểm tra diagnostic đi xuyên SDK → service mà không lộ payload lỗi. Hai ca bổ sung kiểm tra cận vẫn được Pydantic cưỡng chế và request tối giản khớp shape REST. Ca 400 là tái hiện việc mất chẩn đoán, không phải phản hồi Gemini thật của Q01.
- **105/105 pytest INT.09A–E** và **5/5 Node test PASS**. CLI mock trả READY. Ruff, `git diff --check` và `git diff --cached --check` đạt. Không chạy full regression trong lượt sửa này.
- Không thay đổi kho dữ liệu, Kafka, Docker Compose hoặc INT.09. Các test dùng fixture. Không commit, push hoặc bắt đầu INT.10B.

## Kiểm chứng live từ project root

Cấu hình key ở PowerShell đang chạy hoặc trong `.env` đã được ignore. Mỗi lệnh dưới đây gửi một câu tổng hợp. Kiểm tra exit code và `provider_diagnostic` sau từng bước trước khi tiếp tục.

```powershell
$py = 'backend\.venv\Scripts\python.exe'
$cli = 'scripts/verify-int10a-query-understanding.py'
$env:SOC_LLM_API_VERSION = 'v1beta'

& $py $cli --live --probe sdk-simple
& $py $cli --live --probe adapter-simple
& $py $cli --live --probe adapter-schema
& $py $cli --live --probe q01
# Chỉ chạy smoke sau khi Q01 đạt.
& $py $cli --live --evaluate
```

Để cô lập schema, chạy thêm `& $py $cli --live --probe adapter-schema --original-schema` ở cùng phiên bản API, rồi so với probe không có `--original-schema`. Để cô lập đường dẫn, chạy lại cùng `sdk-simple` với `SOC_LLM_API_VERSION=v1` rồi đặt lại `v1beta`. Kết quả cần ghi là HTTP status, provider code và stage. Không đưa key hoặc request body vào báo cáo.

[JSON kiểm chứng](int10a_fix01_gemini_live_verification.json)
