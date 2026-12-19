# INT.10A-FIX.04 — Semantic Output Diagnostics

**Chẩn đoán offline PASS. Gemini live của FIX.04: NOT_RUN.**

## Bằng chứng từ smoke FIX.03

Artifact `smoke-fix03.json` khớp fingerprint của production prompt và response schema. Gemini xử lý đủ năm case. U04, U41 và U50 đạt. U07 và U34 không đạt.

| Case | Bằng chứng lưu trong smoke | Điều cần quan sát ở lần chạy mới |
|---|---|---|
| U07 | `INVALID_OUTPUT` với `UNGROUNDED_LITERAL`. C01 và C02 thất bại, C04–C07 là `NOT_APPLICABLE` | Xem nhánh và vị trí literal đầu tiên bị chặn. Oracle dùng Alert EVENTS làm seed và EC.01 ở trường rule của mục tiêu tương quan, cùng tham chiếu EVENTS có kiểu. |
| U34 | `READY`. C01–C03 và C08 đạt, C04–C07 thất bại | Đối chiếu hai nhánh độc lập trên cùng host và thời gian. Oracle chỉ lọc tài khoản cho nhánh OpenSSH thành công, nhánh USER_AUTH thất bại lọc trạng thái. Một sai khác về literal có thể làm cả bốn tiêu chí thất bại dù DAG hợp lệ. |

Artifact cũ không lưu Interpretation hay objective của lượt gọi, nên chưa xác định được literal thực tế của U07 hoặc sai khác thực tế của U34. Các trường hợp mô phỏng trong JSON là ví dụ kiểm thử công cụ chẩn đoán.

## Chế độ chẩn đoán

`--diagnose` chạy cùng `--case` trên đúng một câu của bộ đánh giá. Nó ghi nhận Interpretation đã parse trước khi vào domain/DAG validator. Báo cáo gồm trạng thái, intent, objective theo thứ tự, subject, constraint và tham chiếu. Khi validator chặn literal, CLI định vị đường dẫn như `objectives[1].subjects[1].value` bằng kiểm tra literal hiện có. JSON sai hoặc không qua schema chỉ có mã lỗi và giai đoạn.

Objective được chấp nhận hiển thị các ràng buộc hiệu lực sau khi áp ngữ cảnh. Phần đối chiếu ghép từng objective với oracle theo output, nhánh, constraint, literal và tham chiếu. Mỗi thất bại C04–C07 có chỉ số dòng đối chiếu và nguyên nhân, chẳng hạn thêm literal cho nhánh độc lập, thiếu bộ lọc trạng thái, thiếu objective, hoặc sai dependency. Đây là giải thích cho kết quả của evaluator hiện có. Draft bị từ chối vẫn có bản so sánh chưa chấm nếu đã parse được và khai READY.

Tên objective được thay bằng mã thứ tự. Giá trị literal chỉ hiện nguyên văn nếu thuộc mã công khai đã kiểm soát trong catalog, chẳng hạn `EC.01`. Các giá trị khác được thay bằng mã như `REDACTED_1`, giữ tính nhất quán trong một kết quả để nhận biết literal lặp lại. Goal tự do, ID thật, scope token, thời gian ngoài fixture, credential, header và raw provider body không được xuất. Chẩn đoán không kết hợp với review tương tác hoặc xuất compatibility JSON.

## Kiểm chứng

| Hạng mục | Kết quả |
|---|---|
| INT.10A pytest | 158/158 PASS, gồm 10 test FIX.04 |
| Business Evaluation offline | 50/50 oracle REPRESENTABLE, 50/50 PASS, 0 PENDING_REVIEW |
| CLI riêng U07 và U34 | Cả hai PASS với oracle offline và ledger hiện có |
| Mock lỗi U07 | Định vị một giá trị catalog đặt sai vào literal; giữ C04–C07 ở NOT_APPLICABLE |
| Mock lỗi U34 | Phân biệt literal thừa, bộ lọc sai, objective thiếu và dependency thừa |
| Hồi quy INT.09A–E | 105/105 pytest và 5/5 Node test PASS |
| Ruff check/format, uv lock check, Git whitespace | PASS |

Prompt, response schema, validator, oracle, evaluator và tiêu chí đánh giá giữ nguyên. Lượt kiểm thử dùng oracle hoặc provider mock. Không có lượt gọi Gemini thực tế.

## PowerShell

Khi người vận hành đã cấu hình Gemini, chạy từng lệnh ở project root. Mỗi lệnh tối đa một lần gọi, không bật repair. Kết quả chẩn đoán có thể xuất ra JSON bằng `--json`. Nếu các tiêu chí tự động đạt nhưng còn review ngữ nghĩa, CLI có thể trả mã 3 cùng bản chẩn đoán.

```powershell
$py = ".\backend\.venv\Scripts\python.exe"
& $py -B .\scripts\verify-int10a-soc-business.py --live --case U07 --diagnose --json diagnose-fix04-U07.json
& $py -B .\scripts\verify-int10a-soc-business.py --live --case U34 --diagnose --json diagnose-fix04-U34.json
```

Có thể đổi `--live` thành `--offline` để phát lại oracle. Trong chế độ offline, thêm `--review-file .\docs\int10a_fix02_oracle_reviews.json` để dùng các verdict đã lưu.
