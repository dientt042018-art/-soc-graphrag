# INT.10D-R2 — Hypothesis Generation

## Kiến trúc

R2 dùng telemetry ban đầu cùng tri thức KG và các Fact Backend biết cách kiểm chứng. Đây là nguyên tắc thiết kế được lấy từ AUTOMA. R2 trả về giả thuyết có thể kiểm chứng để phục vụ quy trình điều tra SOC. [Bài nghiên cứu AUTOMA, DOI 10.1109/TNSM.2024.3378972](https://www.ericsson.com/en/reports-and-papers/research-papers/automated-generation-of-attack-hypotheses-and-their-variants-for-threat-hunting)

`HypothesisGenerationService` nhận `ReasoningResult`, một Objective đã xác minh và một subject của Objective đó. `project` được truyền vào khi tạo service. Kiểm thử dùng `response_generation.context_builder.build_context` làm projector. Cách ghép này tái sử dụng lọc, alias, citation và cắt context của INT.10E-FIX.A mà không tạo phụ thuộc vòng. Payload chỉ dùng kết quả stage 1 thuộc Objective gốc. Các đầu liên kết chỉ có thể được phân giải trong tập evidence đó. Khóa scope, source, ID gốc, goal văn bản tự do, raw/normalized payload và bảng alias nằm tại Backend.

Backend yêu cầu INVESTIGATION, Objective đã được chấp nhận và Cloud Approval trước khi chuẩn bị request. Câu hỏi trong payload lấy từ projector sau khi áp dụng bộ lọc hiện có. Vai trò subject và tiêu chí đã kiểm soát được gửi kèm. Backend tự gắn anchor và tạo các ID như `hypothesis-1`. Backend đổi `E1` thành `StageEvidenceRef` bằng bảng nội bộ. `REQUESTED` cần cờ xác nhận yêu cầu điều tra cụ thể từ caller tin cậy. `OBSERVED` cần ít nhất một citation hợp lệ từ payload đã gửi.

Schema sử dụng các primitive, array, enum và object của Gemini Structured Output. Enum predicate được giới hạn theo subject. Backend xác thực lại JSON, bao gồm khóa trùng, kiểu Boolean, tập predicate, refs và mâu thuẫn trong cùng draft. Hai draft khác nhau có thể đặt kỳ vọng đối lập cho cùng Fact. Kết quả có bốn trạng thái `GENERATED`, `BLOCKED`, `PROVIDER_ERROR`, `INVALID_OUTPUT`. `GENERATED` có thể có danh sách rỗng. Mỗi lần sinh gọi tối đa một lần qua `StructuredClient` và trả số lượt gọi, `Attempt` chứa latency/token usage, cùng mã chẩn đoán. Ngân sách tính byte UTF-8 của toàn bộ prompt, JSON payload và schema mà adapter nhận.

## Fact Catalog

Diễn giải dưới đây rút gọn từ `FACT_CATALOG` trong `playbooks.py`. Catalog chọn Fact theo subject và giữ policy thực thi hiện hành.

| Predicate | Subject | Ý nghĩa và giới hạn |
| --- | --- | --- |
| `APPROVED_ALERT_SIGNATURE` | IP | Alert của đối tượng có chữ ký đã duyệt. Chữ ký chưa chứng minh hành vi dò quét hoặc xâm nhập. |
| `EC01_MATCHING_FLOW` | IP | Kết quả EC.01 từ alert mang chữ ký đã duyệt tới một luồng. Tương quan chưa chứng minh nhân quả. |
| `DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW` | IP | Đủ đường dẫn khác nhau trả 404 với raw độc lập, cùng IP nguồn, nguồn log, host scope và cửa sổ chính sách. Truy cập thường và crawler cũng có thể tạo 404. |
| `INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW` | USERNAME | Đủ USER_AUTH thất bại độc lập trong cùng ngữ cảnh xác thực đã xác minh và cửa sổ chính sách. Có thể do nhập sai hoặc tự động hóa lỗi thời. |
| `H03_FAILURE_CHAIN` | USERNAME | Có một chuỗi thất bại đáp ứng điều kiện độc lập, ngữ cảnh và thời gian của H03. Nguyên nhân và ý định vẫn chưa xác định. |
| `LINKED_LATER_SUCCESS` | USERNAME | Có USER_AUTH hoặc OpenSSH thành công sau chuỗi thất bại trong cùng ngữ cảnh đã xác minh và cửa sổ liên kết, với raw độc lập. Chưa chứng minh xâm nhập hoặc ý định. |

## System Prompt cuối cùng

Văn bản thực thi là [`SYSTEM_PROMPT`](../backend/src/soc_graphrag/modules/evidence_reasoning/hypothesis_prompts.py). In nguyên văn bằng PowerShell từ project root:

```powershell
& .\backend\.venv\Scripts\python.exe -B -c "from soc_graphrag.modules.evidence_reasoning.hypothesis_prompts import SYSTEM_PROMPT; print(SYSTEM_PROMPT)"
```

## Payload và output từ fixture

Payload dưới đây lược `semantic_catalog` và `fact_catalog`. Request đầy đủ gồm **4.936 byte** theo phép đo của adapter. Hai Event có thể dùng để đặt giả thuyết. Chúng chưa đủ chứng minh chuỗi thất bại đạt ngưỡng chính sách.

```json
{
  "objective_context": {
    "question": "Điều tra chuỗi xác thực của tài khoản kiểm thử.",
    "expected_output": "EVENTS",
    "criteria": {"event_type": "user_auth"},
    "subject": {"type": "USERNAME"},
    "explicitly_requested": false
  },
  "initial_evidence": {
    "E1": {"kind": "events", "stage": 1, "record_time_ms": 1001, "status_id": 2, "event_type": "user_auth"},
    "E2": {"kind": "events", "stage": 1, "record_time_ms": 1002, "status_id": 2, "event_type": "user_auth"}
  },
  "coverage": {
    "objective_status": "COMPLETE",
    "retrieval_status": "COMPLETE",
    "retrieved_evidence": {"events": 2, "normalized": 1},
    "cloud_evidence": {"events": 2},
    "context_truncated": false,
    "limitations": ["CLOUD_PROJECTION_OMITS_IDENTIFIERS_AND_FREE_TEXT_EVIDENCE", "NO_SESSION_SNAPSHOT"]
  }
}
```

Structured Output trả bởi provider mock:

```json
{
  "hypotheses": [
    {
      "statement": "Có thể có xác thực thành công liên kết sau chuỗi thất bại.",
      "activation_reason": "OBSERVED",
      "basis_evidence": ["E1", "E2"],
      "facts": [
        {"predicate": "H03_FAILURE_CHAIN", "expected": true},
        {"predicate": "LINKED_LATER_SUCCESS", "expected": true}
      ]
    },
    {
      "statement": "Có thể có chuỗi thất bại mà không có xác thực thành công liên kết.",
      "activation_reason": "OBSERVED",
      "basis_evidence": ["E1", "E2"],
      "facts": [
        {"predicate": "H03_FAILURE_CHAIN", "expected": true},
        {"predicate": "LINKED_LATER_SUCCESS", "expected": false}
      ]
    }
  ]
}
```

Service trả `GENERATED`, một lượt gọi và 125 token do mock cung cấp. Hai giả thuyết có ID Backend riêng, cùng anchor `internal-auth-anchor`, và tham chiếu Event nội bộ thuộc stage 1. Kỳ vọng `false` được giữ trong Hypothesis R1 để dùng ở giai đoạn xử lý sau.

## File và số dòng

Đối chiếu snapshot trước R2. Một cặp dòng trong vùng thay đổi được tính là dòng sửa, các dòng dư được tính là thêm hoặc xóa.

| File | Thay đổi | Thêm | Sửa | Xóa |
| --- | --- | ---: | ---: | ---: |
| `evidence_reasoning/models.py` | Model cho JSON draft | 11 | 0 | 0 |
| `evidence_reasoning/playbooks.py` | Diễn giải sáu Fact | 36 | 0 | 0 |
| `evidence_reasoning/hypothesis_prompts.py` | Prompt, contract Gemini, chọn evidence và đóng gói request | 224 | 0 | 0 |
| `evidence_reasoning/hypothesis_generation.py` | Service, kiểm tra quyền, ánh xạ output và thống kê | 185 | 0 | 0 |
| `response_generation/context_builder.py` | Tham số tính ngân sách cho caller, mặc định giữ phép tính INT.10E | 6 | 4 | 0 |
| **Tổng mã nguồn** | | **462** | **4** | **0** |
| `backend/tests/test_int10d_hypothesis_generation.py` | Fixture, provider mock, SDK HTTP mock và các nhánh lỗi | 447 | 0 | 0 |

Báo cáo này nằm trong `docs/`. Thay đổi ở đúng các file dự kiến. Orchestrator, evaluator, selector, GraphRAG runtime, API và frontend tiếp tục chạy luồng hiện tại.

## Kiểm thử và giới hạn

- **19 ca R2** bao phủ giả thuyết hợp lệ, kết hợp Fact ngoài template, kỳ vọng đối lập, mâu thuẫn nội bộ, mẫu rỗng, lỗi provider/schema, Cloud Approval, scope, budget toàn request và cite alias bị cắt. Một ca dùng Gemini SDK thật với HTTP transport giả, xác nhận request stateless, Structured Output và một lần gửi.
- **166 test PASS** cho INT.10D, INT.10E, INT.10F và INT.11G, gồm 19 ca R2. Ruff, Ruff format check và `git diff --check` đạt.
- **Gemini Live chưa chạy.** API key chưa cấu hình và Cloud Approval hiện tắt. Kết quả mock xác nhận contract và luồng xử lý. Độ phù hợp của statement, Fact và citation do Gemini thực tế sinh vẫn chưa được đo. Lượt R2 dùng fixture, không dùng SQLite hoặc Neo4j vận hành.

R2 chỉ có predicate cho các nhóm alert–flow, HTTP 404 và chuỗi xác thực. Những giả thuyết về DNS, chuyển động ngang hoặc ý định nằm ngoài khả năng kiểm chứng của catalog hiện tại. R2 giữ `expected=false` dưới dạng kỳ vọng cần kiểm chứng. R3 sẽ lập kế hoạch truy xuất bằng Hypothesis và Fact. R4 sẽ hoàn thiện đánh giá và điều phối Investigation.
