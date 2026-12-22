# INT.10F – Báo cáo kiểm chứng

**Offline PASS. Runtime Integration PASS. Gemini live NOT_RUN.** INT.10F ghép INT.10A–E qua CLI Python. Lượt runtime dùng SQLite và Neo4j Development thật ở chế độ chỉ đọc, với provider mock cho cả interpretation và diễn giải.

| Case | Kết quả nghiệp vụ đối chiếu | Citation | Latency pipeline |
| --- | --- | ---: | ---: |
| F01 | Đếm chính xác 6 cảnh báo trong sensor scope đã chọn | 1 | 68 ms |
| F02 | Khớp tập 72 HTTP Event trong host scope | 6 | 361 ms |
| F03 | Khớp tập 6 cặp Alert–Flow EC.01 | 6 | 242 ms |
| F04 | 3 Alert, 3 cặp EC.01, H01 SUPPORTED | 6 | 226 ms |
| F05 | 3 SSH Event đích, 9 Event sau khảo sát, không kích hoạt giả thuyết | 6 | 136 ms |

SQLite và Neo4j giữ nguyên trạng thái qua kiểm tra trước/sau. Liệt kê context thành công, gồm 1 environment, 1 target, 20 nguồn active và 24 scope đã biết. Lượt runtime dùng 10 lần gọi mock, 0 lượt Gemini thật. Token usage và latency Gemini chưa có. Latency trong bảng chỉ đo pipeline tại lượt mock, không dùng làm số đo Gemini live.

## Kiểm thử và thay đổi

- 21 ca tích hợp INT.10F offline đạt, gồm resolution, authority, lỗi provider, clarification, fallback, citation và giới hạn gọi.
- Regression tập trung INT.09–INT.10F đạt 481 ca, gồm đủ 460 ca baseline INT.10E. Frontend INT.09E đạt 5 ca. Ruff check, Ruff format và kiểm tra whitespace đạt.
- `backend/src/soc_graphrag/modules/graphrag/` thêm contract, resolver, runtime bootstrap, orchestration service và public interface.
- `backend/src/soc_graphrag/modules/response_generation/prompts.py` tinh chỉnh cách diễn đạt tiếng Việt và giới hạn nhân quả. Schema, validator và citation mapping giữ nguyên.
- `backend/tests/test_int10f_graphrag_integration.py`, `scripts/run-graphrag.py` và `scripts/verify-int10f-graphrag.py` cung cấp unit test, CLI và verifier.
- `docs/int10f_graphrag_integration.md`, báo cáo này và `docs/int10f_graphrag_integration_verification.json` ghi contract, lệnh và kết quả.

INT.10A–D dùng lại luồng hiện có. Cấu trúc graph, pipeline ingestion và dữ liệu vận hành giữ nguyên. Scope của các ca dựa trên quyền sensor và host riêng. Đánh giá H01 vẫn là đối chiếu heuristic. Cần bật live tường minh và review riêng chất lượng diễn đạt, độ chính xác ngữ nghĩa và mức độ phù hợp của citation.

[Contract và lệnh PowerShell](int10f_graphrag_integration.md).
