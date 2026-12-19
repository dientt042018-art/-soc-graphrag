# KG.08R.1-FIX — Báo cáo nghiệm thu cuối

**PASS trong phạm vi bản vá, với giới hạn đã xác định.** Sau khi thay file test, toàn bộ backend pytest còn đúng 122 lỗi baseline theo cả node ID lẫn trạng thái FAIL/ERROR. `verify-parsers.py` vẫn bị chặn bởi điều kiện migration của verifier lịch sử, dù record pack tạm đã qua bước nạp.

## Bản thay thế và hồi quy

File `backend/tests/cdm_core/test_mapping_runtime.py` khớp từng byte với file trong `KG08R1_FIX_Final_Replacement.zip`. So với gói complete-files trước đó, thay đổi duy nhất là assertion tại `test_suricata_complete_flow` kỳ vọng 19 transform revisions thay vì 16. Bảy file còn lại của gói trước vẫn khớp từng byte. SHA-256 của Parser Config và Mapping Config OpenSSH khớp với lượt nghiệm thu trước.

| Kiểm tra | Kết quả |
|---|---|
| `MappingRuntimeExamples::test_suricata_complete_flow` | 1/1 PASS |
| Toàn bộ backend pytest | 1.249 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtest PASS |
| So sánh 122 node ID baseline | 122/122 khớp cả node ID và trạng thái, 0 lỗi mới |
| Ruff trên file test thay thế | PASS |
| `git diff --check` | PASS |

Bảy ca đã sửa ở KG.08R.1-FIX không xuất hiện lại trong danh sách FAIL/ERROR. Danh sách 122 node ID và số liệu của cả hai lượt được lưu trong JSON kiểm chứng.

## Record pack cho verify-parsers.py

Record pack Simulator hiện có 2.359.387 byte và chứa 100 Suricata, 29 OpenSSH, 5 Ansible. CLI từ chối ở giới hạn 2.097.152 byte. Đóng gói JSONL theo dạng compact vẫn cho cùng kích thước.

Đã kiểm tra một record pack tạm 129.236 byte. Pack giữ nguyên 129 dòng Suricata và OpenSSH, dùng thêm sáu object `lsb` và `memory_mb` cắt đúng biên byte từ ba member Ansible trong archive RussellMitchell gốc. Hàm nạp của verifier chấp nhận đủ 135 bản ghi và kiểm tra Base64 cùng SHA-256 thành công. Chi tiết byte range và digest của từng fragment có trong JSON.

CLI đi qua bước nạp pack tạm, sau đó dừng tại `open_temporary_archive()`. Điều kiện trong verifier chỉ chấp nhận migrations 0001–0009, trong khi SQLite tạm áp dụng 0001–0010. Giới hạn kích thước, verifier, archive và dataset được giữ nguyên. Pack tạm chỉ dùng để thử tương thích đầu vào và đã được dọn sau lượt chạy.

## Bằng chứng tích hợp từ lượt trước

FIX.05E và KG.08 không được chạy lại vì lần thay thế chỉ đổi assertion trong test. Các kết quả đã kiểm chứng ở lượt trước được giữ trong JSON và báo cáo [KG.08R.1](kg08r1_openssh_field_preservation_report.md).

- Graph Extraction xử lý thành công 29/29 Handoff item OpenSSH với mapping 0.1.3, xác nhận các pin 0.1.1 và 0.1.2 và từ chối digest hoặc version sai. Producer approval dùng parser 1.0.1 chỉ khi reference, digest, semantic rule và scope khớp.
- PID và observed hostname khớp 29/29 từ raw đến Handoff. Cả 266 event đều READY, STORED và HANDOFF. Replay và SQLite integrity đạt. Mười cảnh báo DNS khớp baseline và không phát sinh cảnh báo OCSF mới.
- EC.03 vẫn BLOCKED vì thiếu scope đáng tin cậy để xác minh sáu cặp OpenSSH–Audit. Đây là giới hạn đã được chấp nhận.

[JSON kiểm chứng và danh sách node ID](kg08r1_fix_verification.json)
