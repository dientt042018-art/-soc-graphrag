# INT.10A-FIX.03 — Semantic Prompt Refinement

**Nghiệm thu offline PASS 50/50. Gemini live của FIX.03: NOT_RUN.**

## Phân tích Live Smoke FIX.02

Artifact `smoke-fix02.json` khớp SHA-256 của system prompt, response schema và fixture trước khi sửa. Lượt smoke dùng Gemini `gemini-3.5-flash-lite` với API `v1beta`. Trong năm câu dự kiến, hai câu hoàn tất với lỗi ngữ nghĩa. Lần gọi thứ ba tại U34 nhận HTTP 503, nên U34 chưa được chấm và U41/U50 chưa được gọi.

| Ca | Kết quả quan sát | Đối chiếu với prompt trước sửa |
|---|---|---|
| U04 | NEEDS_CLARIFICATION / TIME_REQUIRED. C01 FAIL, C02 PASS | Nguồn đã chọn, câu hỏi đếm không yêu cầu thời gian và `trusted_bounds` là null. Prompt cũ hướng dẫn xử lý thời gian không rõ nhưng thiếu nhánh diễn giải rõ cho truy vấn không có bộ lọc thời gian. Mục tiêu hợp lệ là COUNT trong phạm vi nguồn đã cấp, với hai cận thời gian để trống. |
| U07 | NEEDS_CLARIFICATION / AMBIGUOUS_REQUEST. C01 FAIL, C02 PASS | Scope và hai cận thời gian đã có. Prompt cũ trình bày một ví dụ gọi rule EC.01 trực tiếp nhưng chưa mô tả cách hiểu WHY về căn cứ tương quan. Tập Alert có thể tìm theo ngữ cảnh. Objective CORRELATIONS nhận tập này bằng tham chiếu EVENTS có kiểu và dùng EC.01 để yêu cầu căn cứ. |

Cả hai phản hồi được validator chấp nhận về cấu trúc. Đây là sai khác ngữ nghĩa quan sát được. Các điểm thiếu trong prompt là căn cứ cho bản sửa; artifact không ghi lý do nội bộ của model.

## Thay đổi

System prompt nói rõ thời gian là ràng buộc tùy theo câu hỏi. Câu hỏi không yêu cầu thời gian có thể truy xuất dữ liệu đã được cấp quyền với các filter còn lại. Prompt yêu cầu giữ mọi cận thời gian đã cấp, kể cả khoảng một phía, và chỉ yêu cầu làm rõ nếu cần giải quyết một điều kiện thời gian thực sự.

Với câu WHY hỏi căn cứ của một tương quan được hỗ trợ, prompt yêu cầu tìm tập seed xác định được, rồi biểu diễn mục tiêu truy xuất căn cứ theo rule đã có. Tham chiếu EVENTS, `depends_on`, điều kiện nguồn/scope và thời gian được giữ. Goal nêu khóa so khớp, thời điểm, scope hoặc giới hạn cần xem xét. Một Event cụ thể chưa xác định vẫn cần `SEED_REQUIRED`; observed Event thiếu nguồn/scope vẫn cần `SCOPE_REQUIRED`.

Ví dụ dùng DNS, địa chỉ TEST-NET và tình huống bàn giao ca tổng hợp. Kiểm thử đối chiếu nguyên văn câu hỏi từ cả hai bộ đánh giá để tránh đưa câu hỏi hoặc oracle vào system prompt. Response schema, validator, evaluator, hai fixture đánh giá, review ledger và Graph Schema giữ nguyên SHA-256.

## Kiểm chứng

| Hạng mục | Kết quả |
|---|---|
| Oracle nghiệp vụ qua service production với client mock | 50/50 REPRESENTABLE và 50/50 PASS, 0 PENDING_REVIEW, 0 CONTRACT_GAP |
| INT.10A và FIX.01–03 | 148/148 pytest PASS, gồm 9 test FIX.03 mới |
| Technical Evaluation offline | 50/50 oracle replay PASS qua scorer hiện có |
| INT.09A–E | 105/105 pytest và 5/5 Node test PASS |
| Ruff check và format, uv lock check, Git whitespace | PASS |

Hai trạng thái lỗi smoke lịch sử được phát lại bằng mock và vẫn bị evaluator đánh FAIL. Các oracle hợp lệ được phát lại qua validator và đạt offline. Kết quả này kiểm chứng đường đưa prompt vào service, phương án biểu diễn và guard hiện có. Chưa có phép đo cho thấy Gemini sẽ chọn phương án mới trong lượt live.

## PowerShell

```powershell
$py = ".\backend\.venv\Scripts\python.exe"
& $py -B .\scripts\verify-int10a-soc-business.py --offline --review-file .\docs\int10a_fix02_oracle_reviews.json --json offline-fix03.json
```

Khi người vận hành chủ động chạy smoke với Gemini đã cấu hình, lưu kết quả vào file mới để giữ bằng chứng FIX.02.

```powershell
& $py -B .\scripts\verify-int10a-soc-business.py --live --smoke --reviewer analyst01 --json smoke-fix03.json --markdown smoke-fix03.md
```

Bộ bàn giao gồm production prompt, test FIX.03, báo cáo này và JSON kiểm chứng. Dữ liệu, cấu hình provider và kiến trúc runtime giữ nguyên.
