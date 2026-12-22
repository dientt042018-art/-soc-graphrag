# INT.10D-R1 — Hypothesis & Fact Representation

## Thay đổi kiến trúc

Trước R1, catalog gọi bốn mẫu H01–H04 là `Hypothesis`. Selector trả ID mẫu đã kích hoạt và orchestrator chuyển ID thẳng sang evaluator để tạo `Assessment`. Vì vậy, kết quả điều tra có trạng thái đánh giá nhưng thiếu mệnh đề cần kiểm chứng, Objective làm căn cứ và bằng chứng đã kích hoạt giả thuyết.

R1 phân biệt `HypothesisTemplate` trong catalog với `Hypothesis` của một lượt điều tra. Áp dụng nguyên tắc Forensics Requirements nêu trong đặc tả R1, mỗi giả thuyết được gắn với các Fact mà Backend có thể kiểm chứng. `ReasoningResult.hypotheses` giữ giả thuyết và `ReasoningResult.assessments` giữ kết quả. `Condition` đọc mã từ định nghĩa Fact của cùng mẫu. Nghĩa, thứ tự và kết quả của các Condition được giữ nguyên.

`Hypothesis` chứa `hypothesis_id`, `statement`, `anchor_objective_id`, `activation_reason`, `basis_evidence` và `facts`. Model nhận ID dạng chuỗi. Catalog R1 cấp H01–H04, mỗi ID xuất hiện tối đa một lần trong một lượt. `Fact` chứa `predicate` và `expected`, với `expected=true` cho mọi mẫu R1. Subject, nguồn, scope, giới hạn thời gian và payload vẫn thuộc Objective hoặc RetrievalStage.

| Mẫu | Fact cần kiểm chứng | Căn cứ kích hoạt OBSERVED |
| --- | --- | --- |
| H01 | `APPROVED_ALERT_SIGNATURE`, `EC01_MATCHING_FLOW` | Các alert trong inventory đã xác minh khớp chữ ký được duyệt. |
| H02 | `DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW` | Hai HTTP Event trả 404 đại diện cho hai request path khác nhau, đủ cho tín hiệu kích hoạt. Evaluator tiếp tục dùng ngưỡng trong catalog để xác nhận Fact. |
| H03 | `INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW` | Các `user_auth` thất bại phù hợp với Objective, subject và phạm vi đã xác minh. |
| H04 | `H03_FAILURE_CHAIN`, `LINKED_LATER_SUCCESS` | Bằng chứng hỗ trợ của đánh giá H03 ban đầu khi H03 là `SUPPORTED`. Lượt truy xuất bổ sung có thể cung cấp Event thành công để đánh giá H04. |

`REQUESTED` được hình thành sau khi chọn Objective gốc và có thể chưa có basis. Khi trùng tín hiệu quan sát, lý do vẫn là `REQUESTED` và basis được bổ sung từ inventory. Khi truy xuất ban đầu thất bại, giả thuyết được yêu cầu rõ vẫn tồn tại với basis rỗng. Khi bước bổ sung thất bại hoặc phát hiện bằng chứng xung đột, các giả thuyết đã hình thành được giữ lại. Các nhánh thất bại trả assessment rỗng. QUERY trả `hypotheses=()`.

## Ví dụ từ ReasoningResult

Trích từ test H04 với hai retrieval stage. Năm bản ghi thất bại kích hoạt H04 ở stage 1. Bản ghi thành công `event-6` chỉ xuất hiện trong supporting evidence của Assessment sau stage 2.

```json
{
  "playbook": "PB.02",
  "hypotheses": [{
    "hypothesis_id": "H04",
    "statement": "Có chuỗi xác thực thất bại được tiếp nối bởi xác thực thành công trong cùng ngữ cảnh xác thực.",
    "anchor_objective_id": "seed",
    "activation_reason": "OBSERVED",
    "basis_evidence": [
      {"kind": "events", "key": "event-1", "stage": 1},
      {"kind": "events", "key": "event-2", "stage": 1},
      {"kind": "events", "key": "event-3", "stage": 1},
      {"kind": "events", "key": "event-4", "stage": 1},
      {"kind": "events", "key": "event-5", "stage": 1}
    ],
    "facts": [
      {"predicate": "H03_FAILURE_CHAIN", "expected": true},
      {"predicate": "LINKED_LATER_SUCCESS", "expected": true}
    ]
  }],
  "tool_calls": 2,
  "additional_llm_calls": 0
}
```

Trích đoạn trên lược H03 và các trường còn lại của result. H04 có Assessment `SUPPORTED`, hai Condition `met=true` và coverage `LIMITED` trong fixture. Hành vi này giữ nguyên cách evaluator phân biệt một chuỗi phù hợp đã quan sát với mức độ đầy đủ của truy xuất.

## File và số dòng

Đối chiếu snapshot working tree trước R1 với bản hoàn thành. Cặp dòng trong vùng thay đổi được tính là một dòng sửa. Các dòng dư được tính là thêm hoặc xóa.

| File | Lý do | Thêm | Sửa | Xóa |
| --- | --- | ---: | ---: | ---: |
| `evidence_reasoning/models.py` | Thêm model nội bộ và trường `hypotheses` | 34 | 1 | 0 |
| `evidence_reasoning/playbooks.py` | Đổi tên template, khai báo statement và Fact ngoài JSON | 29 | 4 | 0 |
| `evidence_reasoning/selector.py` | Trả evidence refs cho các tín hiệu hiện có | 7 | 28 | 6 |
| `evidence_reasoning/evaluator.py` | Dùng mã Fact khi lập Condition, giữ nguyên kiểm tra nghiệp vụ | 9 | 10 | 16 |
| `evidence_reasoning/orchestrator.py` | Tạo giả thuyết trước đánh giá cuối và giữ qua lỗi | 36 | 6 | 0 |
| **Tổng mã nguồn** | | **115** | **49** | **22** |
| `backend/tests/test_int10d_evidence_reasoning.py` | Kiểm thử contract, thứ tự, scope, nhánh lỗi và ngân sách | 214 | 10 | 4 |

Thay đổi nằm trong năm module dự kiến, bộ test INT.10D và báo cáo này. Catalog JSON và public API GraphRAG vẫn dùng contract hiện hành. Workspace API dựng response tường minh từ các trường đang có, còn trường mới được giữ bên trong `ReasoningResult`. INT.10E-FIX.A tiếp tục nhận Assessment cùng evidence như trước.

## Kiểm chứng và phạm vi còn lại

- **49 test INT.10D PASS**, nằm trong **147 test hồi quy PASS** của INT.10D, INT.10E, INT.10F và INT.11G. Fixture H01 kiểm tra thứ tự hình thành và ngân sách 1 hoặc 3 lượt đọc. Fixture H04 dùng hai lượt đọc, giữ basis ở stage 1 và ghép thành công ở stage 2.
- **25/25 Assessment giống nhau trước và sau R1** khi chạy hai phiên bản evaluator trên cùng đầu vào. So sánh toàn bộ JSON của Assessment, gồm trạng thái, Condition, coverage, supporting evidence và thiếu hụt. Các ca gồm điều kiện đủ, sai scope, sai thời gian, trùng danh tính bằng chứng và truy xuất thiếu.
- **5/5 ca runtime INT.10F trên Development PASS** với SQLite và Neo4j thật ở chế độ chỉ đọc và provider mock. Ca F04 tạo H01 có anchor và basis truy vết được. Verifier xác nhận trạng thái dữ liệu được bảo toàn. Gemini có 0 lượt gọi.
- Ruff, Ruff format check và `git diff --check` đạt.

R1 chỉ đánh giá kỳ vọng đúng cho các Fact của H01–H04. Các hướng dành cho R2–R4 gồm giả thuyết mới hoặc cạnh tranh, thay đổi cách lập kế hoạch thu thập bằng chứng và các cơ chế đánh giá mở rộng. Đặc tả R1 chưa phân bổ chi tiết từng hướng vào R2, R3 hoặc R4.
