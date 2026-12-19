# INT.10A-FIX.05 — Semantic Matching & Objective Constraint Isolation

**Nghiệm thu offline PASS 50/50. Gemini live của FIX.05: NOT_RUN.**

## Chẩn đoán thực tế

Hai lượt Gemini chẩn đoán riêng trong FIX.04 cùng trả `READY`. Đầu ra đã lọc cho thấy nguyên nhân khác nhau.

| Case | Bằng chứng | Kết quả khi phát lại cấu trúc với evaluator mới |
|---|---|---|
| U07 | Nhánh seed dùng `class_uid=2004` thay cho `source_event_type=alert`. Hai mục tiêu giữ đúng tham chiếu và rule EC.01 | C04–C07 đều PASS. Chẩn đoán xác nhận hai selector cùng nghĩa. C08 còn chờ review vì goal của phản hồi thật đã được ẩn |
| U34 | Cả hai nhánh dùng `class_uid=3002` kèm status 1 hoặc 2. Nhánh thất bại còn sao chép tài khoản từ nhánh SSH thành công | C04–C07 vẫn FAIL. Chẩn đoán giữ cả sai khác về loại sự kiện và literal thừa. Hai nhánh gốc không có cạnh dependency |

Lượt phát lại trên tái dựng các trường có cấu trúc từ JSON đã lọc. Goal do Gemini sinh không có trong artifact. Đây là kiểm chứng matcher trên cấu trúc đã quan sát, không phải lượt gọi Gemini với prompt mới.

## Thay đổi

- Evaluator chuẩn hóa bộ lọc chỉ có `class_uid` sang `source_event_type` khi cặp đó duy nhất theo cả hai chiều trong catalog `SOURCE_TYPES` của Graph Schema v2.1. Các cặp hiện tại là 2004/alert, 4001/flow, 4002/http_request và 4003/dns. Class 3002 có bốn type gồm `ssh_login_accepted`, `user_auth`, `user_acct` và `user_start`. Bộ lọc status không biến 3002 thành bộ lọc type cụ thể.
- Matcher và chẩn đoán dùng cùng cách chuẩn hóa và cùng tập trường nhận diện nhánh. Chẩn đoán giữ các trường gốc trong bản xem trước, đồng thời ghi cặp selector tương đương trong phần so sánh đã validation. Literal, các filter khác, kiểu output, typed reference và dependency tiếp tục được đối chiếu cho từng objective.
- Prompt ưu tiên `source_event_type` khi người dùng nêu một loại sự kiện cụ thể. Mỗi nhánh giữ riêng tài khoản, IP và trạng thái áp dụng cho nó. Các nhánh độc lập có thể nhận cùng ngữ cảnh tin cậy mà không tự sao chép bộ lọc hoặc tạo dependency. Prompt không chứa câu hỏi hay oracle của bộ kiểm thử.

## Kiểm chứng

| Hạng mục | Kết quả |
|---|---|
| Bộ nghiệp vụ 50 ca, dùng mock và ledger hiện có | 50/50 REPRESENTABLE, 50/50 PASS, 0 PENDING_REVIEW |
| INT.10A và FIX.02–05 | 171/171 pytest PASS, gồm 13 test FIX.05 |
| Technical Evaluation offline | 50/50 replay PASS |
| INT.09A–E | 105/105 pytest và 5/5 Node test PASS |
| Ruff check/format, uv lock check, Git whitespace | PASS |

Hai bộ câu hỏi, oracle, review ledger, ngưỡng nghiệm thu, response schema, validator và Graph Schema được giữ nguyên. Các test âm vẫn phát hiện class quá rộng hoặc quá hẹp, literal thừa hoặc thiếu, và dependency sai. Dữ liệu vận hành giữ nguyên.

## PowerShell

Chạy từ thư mục gốc project. Lệnh xuất kết quả offline vào thư mục báo cáo.

```powershell
$py = ".\backend\.venv\Scripts\python.exe"
& $py -B .\scripts\verify-int10a-soc-business.py --offline --review-file .\docs\int10a_fix02_oracle_reviews.json --json .\docs\offline-fix05.json
```

Khi người vận hành chủ động kiểm chứng Gemini, có thể chạy riêng từng ca với chế độ đã lọc.

```powershell
& $py -B .\scripts\verify-int10a-soc-business.py --live --case U07 --diagnose --json .\docs\diagnose-fix05-U07.json
& $py -B .\scripts\verify-int10a-soc-business.py --live --case U34 --diagnose --json .\docs\diagnose-fix05-U34.json
```

ZIP bàn giao nằm ở `D:\SOC-GraphRAG-Deliverables`. Báo cáo Markdown và JSON nằm ở `docs/`.
