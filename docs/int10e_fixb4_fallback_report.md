# INT.10E-FIX.B.4 — Fallback dựa trên kết quả Backend

## Thay đổi

- Query tạo Finding riêng cho từng cặp `stage, objective_id` dựa trên `coverage` và `objective_results`. Số đếm chính xác, nhóm, kết quả tồn tại và danh sách bằng chứng tiếp tục nằm trong dữ liệu có cấu trúc. Văn bản chỉ tóm tắt kết quả và chỉ đến phần phân nhóm khi có. Danh sách HTTP giữ các hàng hiện có qua `http_activities`.
- Investigation giữ nguyên `hypotheses` và `assessments`. Finding tóm tắt trạng thái và số điều kiện chưa xác định, rồi dẫn riêng bằng chứng hỗ trợ và phản bác theo `hypothesis_id`. Chi tiết từng điều kiện và mục bằng chứng thiếu nằm trong Assessment.
- ResponseService sở hữu bộ cấp citation dùng chung cho Objective, bảng HTTP và fallback. Citation đã có trong context giữ mã cũ. Khi bằng chứng bị lược khỏi context, fallback dùng mã cục bộ cho các ref Assessment đã xác minh. Mỗi Finding giữ giới hạn 12 mã theo model hiện hành và các ref đầy đủ vẫn nằm trong Assessment.
- Fallback phân biệt kết quả rỗng đã xác minh, kết quả chưa có căn cứ, lỗi Gemini, câu trả lời Gemini không hợp lệ và context vượt ngân sách. Truy xuất một phần được thông báo riêng, kể cả khi đồng thời có lỗi Gemini. Luồng chặn FAILED/BLOCKED và hướng dẫn CLARIFICATION tiếp tục đi qua guard hiện có.
- Thay đổi giới hạn ở dữ liệu trình bày cục bộ. Prompt, schema, API, Frontend và số lượt gọi provider giữ nguyên.

## Ví dụ đầu ra

Trích các Finding từ fixture, với mã citation minh họa.

| Trường hợp | Phần hiển thị | Dữ liệu được giữ |
| --- | --- | --- |
| Query nhóm và danh sách trong cùng lượt | “Giai đoạn 1, mục tiêu first. Số đếm chính xác trong phạm vi là 7. Xem phân nhóm trong kết quả có cấu trúc.” Hai Objective `alert` và `flow` mỗi mục có Finding riêng dẫn đến bằng chứng của mình. | `coverage.exact_count = 7`, `groups` giữ phân nhóm gốc, `objective_results` giữ citation của từng mục tiêu. |
| Investigation vượt ngân sách context | “H01: CONTRADICTED. Điều kiện chưa xác định: 1.” Finding “Bằng chứng hỗ trợ cho H01.” dẫn tới stage 1. Finding “Bằng chứng phản bác cho H01.” dẫn tới stage 2. | Hypothesis, Assessment và các ref gốc được giữ. Citation cục bộ phân biệt hai stage ngay cả khi chúng có cùng evidence key. |

## Dòng thay đổi

Số dòng Python tính từ working tree trước B.4.

| File | Thêm | Xóa | Ròng |
| --- | ---: | ---: | ---: |
| `backend/src/soc_graphrag/modules/response_generation/service.py` | 92 | 64 | +28 |
| `backend/src/soc_graphrag/modules/response_generation/result_formatter.py` | 8 | 22 | −14 |
| `backend/tests/test_int10e_response_generation.py` | 200 | 1 | +199 |
| **Tổng** | **300** | **87** | **+213** |

## Kiểm thử

- **130 PASS** qua `test_int10e_response_generation.py`, `test_int10f_fix01.py`, `test_int10f_fix02.py`, `test_int10f_graphrag_integration.py` và `test_int11g_graphrag_workspace.py`.
- Các ca mới bao phủ hai Objective cùng loại, nhóm và kết quả EXISTS, provenance-only, citation theo hai stage khi context bị cắt hoặc vượt ngân sách, và lượt FAILED/BLOCKED.
- Ruff và kiểm tra khoảng trắng đạt. Kiểm thử dùng fixture và provider mock. Gemini Live chưa chạy.
