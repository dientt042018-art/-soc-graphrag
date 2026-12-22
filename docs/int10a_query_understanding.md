# INT.10A — Query Understanding và Objective Representation

INT.10A vận dụng task decomposition của Plan-on-Graph cho câu hỏi SOC. Nó biểu diễn objective chưa thực thi và thứ tự phụ thuộc, rồi dừng ở đầu vào cho INT.10B.

## Contract `soc.query-understanding.v2`

- `QueryRequest` giữ nguyên câu hỏi, `TrustedContext` bất biến và khoảng thời gian có thể cung cấp bằng Unix milliseconds. Ứng dụng phải cấp mode (`QUERY` hoặc `INVESTIGATION`), environment, graph target, nguồn được phép, scope được xác minh và capability. Một context phải xác định rõ quyền dùng mọi nguồn trong environment hoặc danh sách nguồn được duyệt. Mọi quyền chi tiết hơn vẫn thuộc ứng dụng.
- `Interpretation` là schema duy nhất mà Gemini sinh. Nó gồm trạng thái, danh sách objective và mã lý do nếu chưa sẵn sàng. Schema không có trường sửa mode, target, environment hoặc quyền truy cập. Prompt chỉ gửi câu hỏi, mode, các cờ chọn nguồn/scope, thời gian đã cấp và danh mục capability. Nó không gửi target/environment ID, allowlist, evidence hoặc dữ liệu Neo4j/SQLite.
- Mỗi `Objective` có `objective_id`, `goal`, `subjects`, `constraints`, `depends_on` và `expected_output`. `LITERAL` sao chép nguyên giá trị có trong câu hỏi. Một Event ID phải là UUIDv5 canonical và Entity ID phải là digest hex 64 ký tự. Subject `OBJECTIVE` trỏ đến kết quả EVENTS hoặc ENTITIES của mục tiêu tạo dữ liệu đầu vào. Provider có thể bỏ qua hoặc để trống `depends_on`. Backend điền từ các tham chiếu có kiểu và yêu cầu danh sách không rỗng được khai báo phải khớp tập ID tham chiếu.
- Output hỗ trợ EVENTS, ENTITIES, OBSERVATIONS, CORRELATIONS, COUNT, GROUPED_COUNTS, EXISTS và EVIDENCE_DETAILS. Một truy vấn đơn giản có thể dùng một objective.
- `QueryResult` giữ request ban đầu, mode, tập objective được duyệt, thứ tự xử lý, các lần gọi kèm latency/token nếu có, và trạng thái READY, NEEDS_CLARIFICATION, UNSUPPORTED hoặc INVALID_OUTPUT. Lỗi provider có `provider_error` và `status=null`.

Ứng dụng chọn Mode cho mỗi lượt. QUERY truy xuất các bằng chứng được yêu cầu cụ thể và không kích hoạt Playbook. Khi yêu cầu chỉ có thể thực hiện bằng Playbook, lý do `INVESTIGATION_MODE_REQUIRED` hướng dẫn người dùng chọn Investigation. INVESTIGATION có thể khởi chạy Playbook khi tìm được đối tượng phù hợp. Backend không đổi Mode giữa lượt.

## Luồng và giới hạn

`QueryUnderstandingService` dựng prompt, gọi `StructuredClient`, parse JSON, kiểm tra bằng Pydantic rồi kiểm tra DAG và domain. JSON có key trùng, số không hữu hạn, kiểu sai, field dư và output vượt giới hạn đều bị từ chối. Mỗi response có tối đa 8 objective. Validator chuẩn hóa tham chiếu lặp, kiểm ID đích, kiểu kết quả và khai báo phụ thuộc mâu thuẫn. `TopologicalSorter` phát hiện chu trình và xác lập thứ tự. `READY` cho biết cách biểu diễn hợp lệ. Planner chọn operation và kiểm quyền thực thi operation trong `TrustedContext.capabilities`.

Validator dùng danh mục Event, Entity và quan hệ từ schema v2.1. Nó kiểm tra các bound thời gian inclusive, từ chối phạm vi không được duyệt, bảo toàn lựa chọn nguồn/scope và thời gian đã cấp. Với thời gian trong văn bản, bản P0 hỗ trợ timestamps ISO 8601 có timezone và nhận diện một số cụm thời gian tương đối tiếng Anh/Việt để yêu cầu làm rõ khi chưa có bound. Domain checks là guard xác định, còn mức độ hiểu đầy đủ câu hỏi tự nhiên thuộc đánh giá chất lượng.

EventFilter hỗ trợ tìm trực tiếp theo observed IP và account trong dữ liệu được cấp quyền. Source và scope là bộ lọc tùy chọn. FindEntities biểu diễn tìm Entity đã ghi nhận theo loại và một giá trị định danh tương ứng. Kết quả giữ riêng Entity ID, identity scope và provenance ngay cả khi giá trị hiển thị trùng nhau. Mục tiêu Event phụ thuộc dùng tham chiếu có kiểu ENTITIES và mở rộng theo từng Entity ID. Cửa sổ thời gian do UI cung cấp áp dụng cho các mục tiêu Event. Mốc trong câu hỏi gắn với mục tiêu mà điều kiện đó đề cập. Nếu chỉ có ENTITIES và một cửa sổ thời gian đã cấp, service yêu cầu làm rõ mục tiêu Event để tránh bỏ mất thời gian. EC.01 áp dụng cho Alert, EC.02 cho DNS và EC.03-O cho ứng viên quan sát OpenSSH–Audit. EC.03/04/05 giữ BLOCKED.

FindEntities yêu cầu quyền trên toàn bộ nguồn trong environment và không có nguồn được chọn vì reader hiện tại thiếu lọc Entity theo nguồn. Nếu đã chọn identity scope, dùng đúng scope đó. Nếu chỉ có allowlist các scope, giữ allowlist trong TrustedContext và thực hiện từng lookup theo scope chính xác tại ranh giới thực thi. Khi không có allowlist hay scope được chọn, có thể tìm trong environment và target đã được cấp quyền. Reader kiểm scope và provenance của mỗi Entity. Event traversal phải áp lại quyền nguồn/scope và các bộ lọc Event. Quyết định quyền thuộc ứng dụng tin cậy.

Danh mục tối đa gồm bảy capability của INT.09. Tóm tắt Event dùng FindEvents, tìm Entity dùng FindEntities, đọc chi tiết dùng GetEvent, one-hop từ Entity dùng ExpandEntity, tương quan dùng CorrelateEvent, đếm chính xác có giới hạn dùng AggregateEvents và kiểm tra bằng chứng dùng InspectEvidence. Việc lập kế hoạch chọn và gọi tool, lọc lại quyền đọc theo provenance, exact IDs, phân trang 1–50, ngân sách 1.000 event cho aggregate và các điều kiện ACK/target binding sẽ được giữ ở ranh giới thực thi sau INT.10A. Validator không thực thi capability, SQL, Cypher hoặc gọi dịch vụ ngoài qua tool.

## Gemini

Google Gen AI SDK `3.11.1` đã pin với uv. Adapter dùng Interactions với `SOC_LLM_API_VERSION=v1beta` mặc định, `response_format` JSON Schema, `store=False`, không có previous interaction, tool, continuation hay retry transport. Cấu hình cho phép chọn `v1` để đối chiếu. Schema gửi Gemini bỏ cận mảng và số để giảm độ phức tạp của bộ giải mã. Pydantic vẫn áp dụng các cận này cục bộ. Dùng một request theo mặc định và có thể bật đúng một request sửa lỗi cấu trúc/phụ thuộc có thể sửa. Lỗi quota, từ chối, timeout hoặc lỗi quyền truy cập không kích hoạt repair. Chẩn đoán trả mã lỗi, giai đoạn và thông báo đã lọc, không ghi request/response của provider. [Structured Outputs](https://ai.google.dev/gemini-api/docs/structured-output) · [Interactions](https://ai.google.dev/gemini-api/docs/interactions) · [Python SDK](https://pypi.org/project/google-genai/3.11.1/)

Model mặc định là `gemini-3.5-flash-lite`; cấu hình qua `SOC_LLM_MODEL`, `SOC_LLM_TIMEOUT_SECONDS`, `SOC_LLM_INPUT_BYTES`, `SOC_LLM_OUTPUT_BYTES`, `SOC_LLM_OUTPUT_TOKENS`. Secret được nạp từ `GEMINI_API_KEY` hoặc `SOC_GEMINI_API_KEY` theo convention `.env`. `store=False` kiểm soát khả năng lưu để truy xuất interaction. Với Free Tier, chỉ dùng câu hỏi tổng hợp hoặc dữ liệu công khai đã rà soát. [Gemini API terms](https://ai.google.dev/gemini-api/terms)

## Chạy từ PowerShell ở project root

```powershell
uv sync --project backend --locked
$py = 'backend\.venv\Scripts\python.exe'
& $py scripts/verify-int10a-query-understanding.py
& $py -m pytest backend/tests/test_int10a_query_understanding.py -q
```

CLI mặc định chạy mock với câu DNS mẫu. Với câu hỏi khác, dùng `--question`, `--mode` và `--mock-response` trỏ đến JSON phản hồi giả lập. Các flag `--allowed-source`, `--selected-source`, `--allowed-scope`, `--selected-scope`, `--start-ms` và `--end-ms` dựng trusted context cục bộ. Lượt live một câu yêu cầu `--live`, `--question`, `--environment-id`, `--target-id` và quyền nguồn tường minh (`--allow-all-sources` hoặc `--allowed-source`). Dùng câu tổng hợp khi kiểm chứng.

```powershell
# Chỉ chạy khi đã thiết lập API key và chủ động chấp nhận hạn mức.
& $py scripts/verify-int10a-query-understanding.py --live --evaluate
# Đánh giá đủ 50 câu khi hạn mức cho phép.
& $py scripts/verify-int10a-query-understanding.py --live --evaluate --full
```

Smoke có tối đa 5 câu, chọn một câu từ mỗi nhóm trong `resources/query_understanding/evaluation.json`. Bộ đầy đủ gồm 50 câu tổng hợp và tiêu chí về trạng thái, constraint, objective và dependency. CLI báo pass theo tiêu chí, latency và token đã được provider cung cấp. Chương trình trả exit 0 khi READY hoặc evaluation PASS, 2 khi không đạt tiêu chí hoặc cần làm rõ, và 3 khi provider lỗi hoặc evaluation BLOCKED/PARTIAL.

Nếu smoke bị BLOCKED, xem [quy trình chẩn đoán INT.10A-FIX.01](int10a_fix01_gemini_live_report.md). Mỗi lệnh `--live --probe` chỉ gửi một câu tổng hợp.
