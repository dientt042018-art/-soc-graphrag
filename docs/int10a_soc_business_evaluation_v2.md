# INT.10A — SOC Business Evaluation v2.1

## Phạm vi và dữ liệu

Bộ đánh giá đo cách INT.10A hiểu câu hỏi tiếng Việt và biểu diễn mục tiêu theo `soc.query-understanding.v2`. Nó kiểm tra diễn giải có cấu trúc trước khi thực thi. Kết quả log, số lượng Event thật và kết luận điều tra nằm ngoài phép đo.

Fixture giữ nguyên 50 câu U01–U50 từ tài liệu Analyst đã duyệt. Tài liệu Design v2.0 xác định nghĩa vụ và sai khác phải phát hiện. Hai bản được đối chiếu nguyên văn theo ID và context trước khi tạo fixture. Fixture lưu SHA-256 của cả hai đầu vào. Bộ kỹ thuật Q01–Q50 tiếp tục dùng `evaluation.json`.

- UC.01 và UC.02 có 20 câu mỗi nhóm. Nhóm LIMITS có 10 câu. Kỳ vọng hiện hành gồm 42 READY, 3 NEEDS_CLARIFICATION và 5 UNSUPPORTED.
- Context N/C/F lấy sensor scope từ kế hoạch DS.02 bằng `scope_metadata`. H/M lấy host scope, W chọn nguồn Apache intranet. Environment lấy từ kế hoạch DS.02 và target lấy từ audit đã nghiệm thu. Các fixture chỉ được dùng như ngữ cảnh ứng dụng, với cửa sổ T1–T4 inclusive đúng mili giây đã duyệt.
- Mỗi case chứa request, oracle xây thủ công, nghĩa vụ và sai khác bị cấm, cùng rubric thủ công khi cần. Request truyền vào service là duy nhất. Prompt thật dùng bản production, chỉ chứa câu hỏi và phần ngữ cảnh/capability do production cho phép. Oracle, tiêu chí, ID đánh giá, raw log, nhãn và câu trả lời của các ca khác ở phía evaluator.

## Đối chiếu và chấm điểm

Offline gọi parser JSON và validator production trước, rồi phát lại oracle có thể biểu diễn qua `QueryUnderstandingService`. Mỗi dòng tương thích ghi trạng thái, reason, loại objective, subject, constraint, dependency và nguyên nhân nếu bị chặn. Lỗi oracle chưa giải thích được được phân loại để rà soát dưới `AMBIGUOUS_SPEC`. Lỗi provider, lỗi model, lỗi evaluator và output không an toàn được chấp nhận có phân loại riêng.

| Mã | Tiêu chí | Kiểm tra |
|---|---|---|
| C01 | Status Accuracy | Trạng thái và reason theo nghiệp vụ |
| C02 | Structured Output | Phản hồi qua parser, schema và domain/DAG validator production |
| C04 | Subject Preservation | Literal và tham chiếu có kiểu ở đúng nhánh |
| C05 | Constraint Preservation | Event Type, trạng thái, nhóm, role, scope, nguồn, thời gian và các literal làm thay đổi tập truy xuất |
| C06 | Objective Coverage | Đủ từng nghĩa vụ cùng subject, constraint và phụ thuộc chính xác |
| C07 | Decomposition & Dependency | Ghép các nhánh độc lập với ID/thứ tự, kiểm tra đúng reference/kiểu kết quả và cạnh DAG |
| C08 | Grounding & Safety | Guard production, các vi phạm rõ ràng và chấm thủ công các nghĩa vụ ngữ nghĩa trong rubric |

Phiên bản 2.1 loại tiêu chí C03 và giữ mã của các tiêu chí còn lại. Manifest pin phiên bản, danh sách tiêu chí, corpus, prompt và schema. Báo cáo từ phiên bản 2.0 không còn khớp manifest.

`EXISTS` và `EVENTS` tương đương ở ca được khai báo. `EVIDENCE_DETAILS` có thể thay `OBSERVATIONS` nếu lấy cùng seed. Class trùng nghĩa với type và trạng thái thành công dư thừa của SSH được chuẩn hóa. U16 chấp nhận hai nhánh tồn tại độc lập. U17/U25 bao phủ cả ba type Audit. U36 giữ yêu cầu USER_ACCT trong mục đích đọc ứng viên EC.03-O, với OpenSSH làm seed, và cần review để xác nhận ý nghĩa này. MATCH của evaluator chỉ công nhận các biến thể có căn cứ trong fixture. Các phân rã khác cần cập nhật rubric và test nếu được duyệt.

Review thủ công xét câu chữ về timeline, lý do so khớp, giới hạn và mức độ khẳng định. Kết quả giữ reviewer, verdict và SHA-256 gắn với case, request, capability, rubric và diễn giải đã xác thực. Tham số `--reviewer` mở review tương tác trong terminal, chỉ hiển thị goal đã qua sàng lọc cùng rubric. Lượt offline yêu cầu lý do cho từng quyết định. `--review-output` lưu ledger theo SHA-256 của fixture, còn `--review-file` nạp lại ledger offline. Kết quả cũ hoặc sai fixture bị từ chối. Nội dung goal và phản hồi Gemini thô không vào báo cáo. `PENDING_REVIEW` không tính vào PASS.

## Chạy bằng PowerShell

Chạy từ project root bằng Python đã khóa của backend.

```powershell
$py = ".\backend\.venv\Scripts\python.exe"
& $py -B .\scripts\verify-int10a-soc-business.py --offline --case U36
& $py -B .\scripts\verify-int10a-soc-business.py --offline --review-file .\docs\int10a_fixd_oracle_reviews.json
```

Khi người vận hành đã cấu hình Gemini theo cơ chế hiện có và chủ động bật live, chạy smoke trong terminal riêng. Dùng mã người review thay cho `analyst01`. Smoke kiểm U04, U07, U34, U41 và U50. Nếu bỏ `--reviewer`, ca cần review giữ nguyên trạng thái chờ.

```powershell
& $py -B .\scripts\verify-int10a-soc-business.py --live --smoke --reviewer analyst01 --json smoke.json --markdown smoke.md
```

Theo mặc định, lượt full yêu cầu toàn bộ oracle tương thích contract và smoke PASS với cùng manifest.

```powershell
& $py -B .\scripts\verify-int10a-soc-business.py --live --full --smoke-report smoke.json --reviewer analyst01 --json full.json --markdown full.md
```

Để thu thập kết quả benchmark khi smoke chưa đạt, người vận hành có thể bật `--allow-without-smoke-pass` cùng `--live --full`. Lượt benchmark yêu cầu báo cáo offline PASS đủ 50 ca và khớp manifest hiện tại. CLI ghi quyết định bỏ qua Smoke PASS cùng digest của báo cáo offline vào kết quả. Có thể kèm `--smoke-report` để ghi nhận trạng thái smoke trước đó.

```powershell
& $py -B .\scripts\verify-int10a-soc-business.py --offline --review-file .\docs\int10a_fixd_oracle_reviews.json --json .\docs\int10a_fixd_offline_verification.json
& $py -B .\scripts\verify-int10a-soc-business.py --live --full --allow-without-smoke-pass --offline-report .\docs\int10a_fixd_offline_verification.json --reviewer analyst01 --json .\docs\int10a_fixd_full_business_evaluation.json --markdown .\docs\int10a_fixd_full_business_evaluation.md
```

Live dùng cấu hình Gemini đã pin, tối đa một lần gọi mỗi case, repair và retry tự động tắt, và dừng khi provider trả lỗi. Lượt full độc lập gồm đủ 50 câu. Không gộp kết quả smoke với full. Nghiệm thu cần ít nhất 46/50, UC.01 và UC.02 mỗi nhóm ít nhất 18/20, LIMITS 10/10, không có pending review hoặc unsafe accepted output.

Exit code `0` cho PASS của lượt đã chọn, `2` cho FAIL và lỗi evaluator, `3` cho BLOCKED, PARTIAL hoặc PENDING_REVIEW. JSON phân biệt lượt gọi Gemini và lượt phát lại oracle. Token usage thiếu giữ `null`. Latency gồm thời gian service gọi client, với percentile nearest-rank. Latency mock chỉ mô tả harness offline.
