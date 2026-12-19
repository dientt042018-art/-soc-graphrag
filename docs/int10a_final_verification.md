# INT.10A — Kiểm chứng cuối trên nền FIX.05

**Offline PASS 50/50. Full Evaluation Gemini của lượt này: NOT_RUN.**

## Quyết định chạy benchmark

CLI có thể mở một lượt Full Business Evaluation dù Smoke Test chưa đạt 5/5, khi người vận hành chủ động dùng `--allow-without-smoke-pass`. Mặc định `--live --full` vẫn yêu cầu báo cáo Smoke PASS. Tùy chọn benchmark yêu cầu đủ 50/50 oracle tương thích với contract và bằng chứng offline PASS đủ 50 ca qua `--offline-report`. CLI kiểm tra manifest của báo cáo để ràng buộc bằng chứng với đúng phiên bản mã nguồn, prompt, schema và fixture.

Báo cáo Markdown và JSON của lượt full ghi chính sách smoke đã chọn, việc điều kiện Smoke PASS có được bỏ qua hay không, kết quả kiểm tra offline và SHA-256 của bằng chứng. Nếu cung cấp thêm `--smoke-report`, báo cáo ghi kết quả smoke đã lưu để đối chiếu. Smoke thất bại không làm thay đổi điểm của bất kỳ case nào trong lượt full.

Ngưỡng hiện tại vẫn là tối thiểu 46/50, UC.01 và UC.02 mỗi nhóm đạt ít nhất 18/20, LIMITS đạt 10/10, không có review chờ hoặc unsafe accepted output. Lượt benchmark phát một request mỗi case, giữ chính sách dừng khi provider báo lỗi. Lượt bị gián đoạn được ghi BLOCKED hoặc PARTIAL theo quy tắc hiện có.

## Kết quả kiểm thử

| Hạng mục | Kết quả |
|---|---|
| Tương thích contract | 50/50 REPRESENTABLE |
| Offline Business Evaluation | 50/50 PASS, 0 FAIL, 0 PENDING_REVIEW, 0 NOT_EVALUATED |
| Hồi quy INT.10A | 188/188 pytest PASS, gồm 17 kiểm thử bổ sung cho CLI benchmark |
| Ruff check/format, uv lock check và Git diff check | PASS |
| Full Evaluation Gemini | NOT_RUN, 0 lượt gọi |

Kiểm thử với provider giả lập xác nhận đường mặc định vẫn yêu cầu Smoke PASS, và đường override chạy đủ 50 câu khi bằng chứng offline hợp lệ dù báo cáo smoke ghi FAIL. Báo cáo offline thiếu, lỗi đọc, sai manifest, thiếu case hoặc có lỗi an toàn bị chặn trước khi tạo client. Review còn chờ giữ nguyên trạng thái PENDING_REVIEW. Mock quota trả PARTIAL và một unsafe accepted output vẫn khiến lượt full FAIL.

Model, prompt, validator, contract, fixture 50 câu, oracle, evaluator, review ledger và ngưỡng nghiệm thu được giữ nguyên. Trong lượt này, test tập trung kiểm CLI và INT.10A.

Báo cáo JSON FIX.05 từng ghi digest của module chẩn đoán trước khi định dạng mã. Byte hiện tại của module khớp ZIP FIX.05 đã bàn giao. Báo cáo offline cuối ghi digest đã xác minh lại theo mã hiện tại.

## PowerShell

Chạy từ `D:\soc-graphrag` sau khi môi trường hiện có đã cấu hình Gemini. Báo cáo offline đi kèm đã được tạo với manifest hiện tại.

```powershell
$py = ".\backend\.venv\Scripts\python.exe"
& $py -B .\scripts\verify-int10a-soc-business.py --live --full --allow-without-smoke-pass --offline-report .\docs\int10a_final_offline_verification.json --reviewer analyst01 --json .\docs\int10a_full_business_evaluation.json --markdown .\docs\int10a_full_business_evaluation.md
```

Nếu manifest thay đổi, tạo lại bằng chứng offline trước khi chạy benchmark.

```powershell
& $py -B .\scripts\verify-int10a-soc-business.py --offline --review-file .\docs\int10a_fix02_oracle_reviews.json --json .\docs\int10a_final_offline_verification.json
```

Lượt thực tế có thể dùng để xem điểm tổng thể và theo nhóm, các lỗi ngữ nghĩa hoặc an toàn quan sát được, và quyết định có chuyển sang INT.10B hay chưa.
