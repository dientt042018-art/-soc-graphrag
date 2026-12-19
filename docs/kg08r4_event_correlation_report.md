# KG.08R.4 — Nghiệm thu Event Correlation

**PASS cho EC.01 và EC.02 ở độ phân giải mili giây.** EC.03-O tìm lại 6/6 cặp tham chiếu ở mức quan sát. EC.03, EC.04 và EC.05 vẫn BLOCKED do thiếu scope hoặc endpoint cần thiết.

Đã đối chiếu README và hai file Python trong `KG08R4_Complete_Files.zip`. File test giữ nguyên. File verifier chỉ gộp điều kiện kiểm tra biểu diễn Flow ID để đạt Ruff, giữ thứ tự kiểm tra và logic.

Harness `scripts/verify-fix05e.py` giữ chế độ `--scope-plan` của KG.08R.3. Tùy chọn `--correlation-output` gọi `verify_correlations()` trên chính `ReplayScopeReader` sau khi lưu normalized events và trước khi đóng SQLite tạm. Dữ liệu nghiệm thu gồm 266 raw record DS.02, 17 nguồn đã đăng ký, OpenSSH Time Context gắn với raw digest, OCSF Toolkit v0.9.0 và Graph Handoff thật. Kết quả fixture đi kèm ZIP chỉ được đọc để đối chiếu phạm vi kiểm thử.

## Tập cặp record ID

Verifier tìm kiếm trên mọi cặp ứng viên phù hợp loại sự kiện. Ground Truth được đọc sau khi kết thúc tìm kiếm. Kết quả được đối chiếu độc lập bằng tập record ID, bao gồm coverage 266/266 ID nguồn, hiệu và giao của tập tham chiếu với các nhóm kết quả.

| Quy tắc | Cặp đã đánh giá | Recovered / tham chiếu | Missed | Additional | Unverifiable | Trạng thái |
|---|---:|---:|---:|---:|---:|---|
| EC.01 Alert–Flow | 468 | 9/9 | 0 | 0 | 0 | PASS_MS |
| EC.02 DNS–Flow | 1144 | 22/22 | 0 | 0 | 0 | PASS_MS |
| EC.03-O OpenSSH–Audit | 1682 | 6/6 | 0 | 0 | 0 | CANDIDATE_ONLY |
| EC.03 OpenSSH–Audit | — | —/6 | — | — | 6 | BLOCKED |
| EC.04 OpenSSH–Flow | — | —/6 | — | — | 6 | BLOCKED |
| EC.05 Apache–Flow | — | —/3 | — | — | 3 | BLOCKED |

JSON lưu các cặp record ID cụ thể cho từng nhóm kết quả. EC.01 và EC.02 yêu cầu đúng sensor scope, Flow ID dạng chuỗi thập phân, protocol, tuple hai chiều và thời gian trong khoảng Flow. Độ phân giải so khớp là mili giây theo payload đã lưu. EC.03-O dùng replay host scope, account observation scope, PID, tên người dùng phân biệt hoa thường, IP từ xa và ngưỡng thời gian 2 giây. Sáu cặp tìm được là ứng viên quan sát. Tập tham chiếu được chọn cho EC.03-O không đầy đủ, vì vậy không thể suy ra precision tổng thể hoặc gán nhãn sai cho một ứng viên bổ sung chỉ vì nó nằm ngoài tập tham chiếu.

EC.03 thiếu account namespace có thẩm quyền. EC.04 và EC.05 thiếu network scope đã xác minh và endpoint máy chủ SSH hoặc HTTP tương ứng. Dấu “—” chỉ phần chưa được đánh giá vì quy tắc bị chặn.

## Hồi quy và kiểm tra dữ liệu

- 266/266 READY, STORED, HANDOFF và VERIFIED_REPLAY_SCOPE, gồm 83 Sensor Scope, 183 Host Scope và 87 Account Observation Scope.
- OpenSSH PID và observed hostname khớp 29/29 với raw bytes. Toolkit trả 256 VALID và 10 VALID_WITH_WARNINGS. Mười cảnh báo DNS khớp record ID và nội dung baseline. Không phát sinh cảnh báo OCSF mới.
- Replay trả 266 ALREADY_STORED. SQLite integrity và foreign-key checks PASS. Raw, normalized event và raw reference đều có 266 hàng. Graph projection state có 0 hàng.
- Test quy tắc 29/29 PASS. Toàn bộ pytest có 1.297 PASS, 61 FAIL, 61 ERROR, 13 SKIP và 803 subtest PASS. Cả 122 lỗi khớp baseline theo node ID và trạng thái.
- Ruff PASS trên verifier và file test mới. Harness vẫn có cảnh báo `BLE001` đã ghi nhận ở KG.08R.3.

Production pipeline, Graph Schema và database chính được giữ nguyên. Lượt nghiệm thu không gọi Neo4j projection.

[JSON nghiệm thu và danh sách cặp record ID](kg08r4_event_correlation_verification.json)
