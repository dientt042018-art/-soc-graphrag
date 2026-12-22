# INT.10D-R4 — Assessment & Orchestration

## Luồng Investigation

Luồng cũ chọn H01–H04 bằng từ khóa và tín hiệu, rồi evaluator đánh giá theo ID mẫu. R4 dùng playbook để khảo sát ban đầu. Khi đã xác minh Objective gốc và subject, Investigation chạy INT.10A → truy xuất stage 1 → R2 sinh giả thuyết → R3 lập kế hoạch → stage 2 nếu còn nhu cầu và ngân sách → đánh giá Fact → INT.10E trả lời. QUERY giữ hai bước provider cũ và không đi qua R2.

Mỗi lượt có tối đa hai retrieval stage. Hypothesis Generation gọi provider tối đa một lần. R2 trả danh sách rỗng thì giữ phần quan sát. Lỗi provider hoặc schema trả trạng thái `PARTIAL` kèm diagnostic và giữ evidence stage 1. R3 thiếu ngân sách hoặc không thể lập một phần kế hoạch vẫn cho đánh giá các Fact mà evidence đã đủ. Các nhánh target thay đổi, xung đột evidence hoặc stage 2 thất bại không tạo Assessment.

R2 và R3 nhận bằng chứng của Objective gốc và các Objective khảo sát do chính lượt điều tra gắn vào anchor. Objective độc lập vẫn có mặt trong kết quả truy xuất để trả lời người dùng. Bằng chứng của chúng không tự tham gia Hypothesis Generation hoặc Assessment. Alias và basis vẫn phân biệt stage cùng Objective. Workspace ưu tiên các tham chiếu ủng hộ và mâu thuẫn khi lập danh sách evidence.

R4 không xác nhận `REQUESTED` bằng từ khóa. Workspace hiện chưa có tín hiệu Backend riêng để xác nhận một giả thuyết do người dùng nêu tường minh, nên tích hợp runtime chỉ cấp lý do `OBSERVED` có basis hợp lệ. R2 vẫn hỗ trợ `REQUESTED` khi caller tin cậy có thể xác nhận nguồn yêu cầu.

## Condition và Assessment

`Condition` dùng `requirement: FactCode`, `expected: bool`, `observed: bool | None` và `met: bool | None`. Cả `observed` và `met` do Backend xác định. Schema Gemini dùng để sinh giả thuyết chỉ có kỳ vọng và căn cứ đề xuất.

| Expected | Observed | Met |
| --- | --- | --- |
| true | true | true |
| true | false | false |
| false | false | true |
| false | true | false |
| true hoặc false | null | null |

Evaluator tính từng predicate trên inventory cùng phạm vi. Khi có bằng chứng dương hợp lệ, một predicate tồn tại vẫn có thể xác nhận dù `retrieval_coverage=LIMITED`. Phủ định chỉ có giá trị khi tập truy xuất cần thiết hoàn chỉnh và thuộc tính đủ kiểm tra. Với EC.01, seed của alert có chữ ký đã duyệt phải được kiểm tra đầy đủ trước khi kết luận không có match. Trong xác thực, bằng chứng của chuỗi và thành công liên kết dùng cùng cửa sổ, cùng account/host/source/service scope và các raw reference độc lập.

`Assessment` hỗ trợ ID động và phân loại ref thành `supporting_evidence` hoặc `contradicting_evidence` theo kỳ vọng. Kết quả vắng mặt dựa trên coverage không tạo ref giả. `missing_evidence` chỉ chứa predicate có `observed=null`. Trạng thái `CONTRADICTED` có ưu tiên khi có ít nhất một `met=false`. Nếu tất cả điều kiện đáp ứng thì `SUPPORTED`. Nếu đã đáp ứng một phần và phần còn lại chưa xác định thì `PARTIALLY_SUPPORTED`. Nếu toàn bộ chưa xác định thì `INSUFFICIENT_EVIDENCE`. R4 bỏ `NOT_OBSERVED` khỏi trạng thái runtime và kiểu Workspace.

### Đối chiếu baseline về nghiệp vụ

Các fixture cũ vẫn dùng chữ ký, quy tắc EC.01, số lần, cửa sổ thời gian và kiểm tra độc lập raw đã có. Các trường hợp đủ evidence vẫn `SUPPORTED`. Khi truy xuất đầy đủ mà không đạt ngưỡng, kết quả chuyển sang `CONTRADICTED` cho kỳ vọng `true`. Một vài Event cùng loại chưa đủ xác nhận predicate, nên thiếu timestamp hoặc scope dẫn đến `INSUFFICIENT_EVIDENCE` nếu chưa có Fact nào xác nhận. Alert khớp chữ ký với seed EC.01 chưa kiểm tra vẫn chỉ hỗ trợ một phần. Các thay đổi này đến từ ngữ nghĩa Assessment mới, không đổi ngưỡng hoặc thuật toán tương quan.

## Ví dụ và hai giả thuyết đối lập

Ca Development F04 tạo `hypothesis-1` với `APPROVED_ALERT_SIGNATURE=true` và `EC01_MATCHING_FLOW=true`. R3 giữ alert thuộc phạm vi, tạo FindEvents làm seed cùng CorrelateEvent EC.01 trong stage 2. Verifier đối chiếu đúng 3 cặp Alert–Flow. Assessment là `SUPPORTED`, citation truy vết được ở cả stage 1 và stage 2.

Các fixture xác thực giữ cùng chuỗi thất bại và thay đổi kỳ vọng đối với `LINKED_LATER_SUCCESS`.

| Kết quả xác minh | Kỳ vọng true | Kỳ vọng false |
| --- | --- | --- |
| Có thành công liên kết hợp lệ | SUPPORTED | CONTRADICTED |
| Tập đã kiểm tra đầy đủ và không có thành công liên kết | CONTRADICTED | SUPPORTED |
| Chưa đủ dữ liệu xác minh liên kết | PARTIALLY_SUPPORTED | PARTIALLY_SUPPORTED |

Ví dụ thứ nhất dùng chung ref của Event thành công ở stage 2 với hai vai trò đối lập. Ví dụ thứ hai xác nhận vắng mặt dựa trên coverage.

## TIME_REQUIRED và giới hạn

Validator INT.10A kiểm tra mọi mốc thời gian được nêu trong câu hỏi gốc. Kế hoạch nội bộ của R3 cho một anchor có thể thiếu các mốc thuộc Objective độc lập, khiến Validator trả `TIME_REQUIRED`. R4 giữ diagnostic và phần chưa đủ dưới dạng UNKNOWN khi evidence chưa đáp ứng. R4 giữ nguyên câu hỏi, các mốc và Validator. Coverage của kế hoạch bổ sung chưa có cơ chế tiếp tục trang hoặc seed ngoài contract R3.

INT.10E gửi statement qua bộ lọc secret/graph ID đang có, giữ ngân sách FIX.A và dùng enum ID từ context đã dựng. Workspace nhận các trường Condition mới, nhãn `CONTRADICTED` và ref mâu thuẫn. INT.10E-FIX.B và FIX.C còn phần trình bày câu trả lời, diễn giải hạn chế của nguồn và các cải thiện UI nằm ngoài tương thích contract hiện tại.

## File và số dòng

Số dòng bên dưới là snapshot vật lý trước/sau R4 của các file Backend sản phẩm. Các file INT.10D–F đang ở working tree chưa theo dõi tại thời điểm bắt đầu, nên snapshot đủ để kiểm tra chênh lệch ròng. Lượt này không có phân tách chính xác từng dòng thêm, sửa và xóa cho các file đó.

| File dưới `backend/src/soc_graphrag/` | Thay đổi | Trước → Sau |
| --- | --- | ---: |
| `modules/evidence_reasoning/models.py` | Condition, Assessment, stage scope, attempt | 119 → 176 |
| `modules/evidence_reasoning/evaluator.py` | Quan sát theo Fact, phân loại bằng chứng theo kỳ vọng | 384 → 455 |
| `modules/evidence_reasoning/orchestrator.py` | Thay nhánh kích hoạt mẫu bằng R2/R3 | 297 → 270 |
| `modules/evidence_reasoning/hypothesis_prompts.py` | R2 nhận phần khảo sát thuộc anchor | 224 → 224 |
| `modules/evidence_reasoning/objective_builder.py` | R3 kiểm chứng basis thuộc khảo sát phù hợp | 430 → 435 |
| `modules/graphrag/service.py`, `models.py` | Ghép provider và tổng hợp lượt gọi/token/latency | 147 → 168, 60 → 61 |
| `modules/response_generation/context_builder.py`, `prompts.py` | Chiếu assessment và schema theo ID của lượt | 577 → 591, 105 → 117 |
| `modules/response_generation/models.py`, `validator.py`, `service.py` | ID động, kiểm tra ID và citation fallback | 106 → 106, 155 → 155, 260 → 264 |
| `api/graphrag.py` | Ưu tiên ref mâu thuẫn trong Workspace | 338 → 341 |

Tổng mã nguồn Backend tăng ròng **161 dòng**. Các nhánh tạo giả thuyết từ keyword, thăm dò H03 để kích hoạt H04 và follow-up riêng theo ID mẫu đã được gỡ khỏi orchestrator. Logic phân nhóm phạm vi, temporal window, raw independence, chữ ký và hàm tương quan hiện có được tái sử dụng.

Các file kiểm thử đã cập nhật gồm `test_int10d_evidence_reasoning.py`, `test_int10d_hypothesis_generation.py`, `test_int10e_response_generation.py`, `test_int10f_fix01.py`, `test_int10f_graphrag_integration.py` và `test_int11g_graphrag_workspace.py`. `test_int10f_fix01.py` cần cập nhật assertion enum cố định. Các verifier `verify-int10d-evidence-reasoning.py`, `verify-int10e-response-generation.py` và `verify-int10f-graphrag.py` được đồng bộ fixture, lượt gọi và kỳ vọng ID. Hai file TypeScript `graphragTypes.ts` và `HypothesisAssessment.tsx` cập nhật contract và hiển thị ref mâu thuẫn trong khung có sẵn.

## Kiểm thử

- **202 test backend PASS** cho INT.10D-R1/R2/R3/R4, INT.10E, INT.10F và INT.11G. Ca mock đi qua đầy đủ hai stage với Retrieval Executor hiện có, R2/R3 và Response Generation. Có kiểm tra lỗi provider, schema lỗi, rỗng hợp lệ, thiếu ngân sách, xung đột dữ liệu, FALSE/UNKNOWN, ID hợp lệ và citation từ hai stage.
- **5/5 ca Development PASS** trên SQLite và Neo4j thật ở chế độ chỉ đọc với provider mock. Verifier xác nhận trạng thái SQLite và Neo4j được bảo toàn. Ba ca QUERY có hai lượt gọi. Hai ca INVESTIGATION có ba lượt gọi, trong đó F04 có citation từ cả hai stage.
- Ruff, Ruff format check, `git diff --check`, frontend typecheck, ESLint và production build đạt. Vite vẫn báo cảnh báo kích thước bundle.
- **Gemini Live chưa chạy.** API key chưa được cấu hình và Cloud Approval đang tắt. Chất lượng giả thuyết và nội dung trả lời từ Gemini thực tế chưa được nghiệm thu.
