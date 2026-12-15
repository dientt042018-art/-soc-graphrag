# DS.02 – Research Dataset Construction

## Kết quả

**PASS.** Script trích xuất và kiểm chứng hai bộ dữ liệu từ `D:\CDM5\russellmitchell_no-pcaps.zip` theo SHA-256 đã đối chiếu với DS.01. Mỗi dòng được kiểm chứng lại theo member, số dòng gốc 1-based, byte offset trong file đích và SHA-256 của bytes nguyên vẹn, kể cả ký tự kết thúc dòng.

| Bộ dữ liệu | Đường dẫn | Raw records | Byte raw | File raw | Dòng có Ground Truth |
|---|---|---:|---:|---:|---:|
| Research | `D:\SOC-Datasets\russellmitchell_research` | 730.082 | 365.645.533 | 73 | 7.699 |
| Development | `D:\SOC-Datasets\russellmitchell_development` | 266 | 82.298 | 36 | 45 |

| Nhóm sự kiện | Mức | Research records | Research byte raw | Development records | Development byte raw |
|---|---|---:|---:|---:|---:|
| `suricata/flow` | P0 | 413.473 | 220.114.252 | 52 | 26.571 |
| `suricata/alert` | P0 | 10.457 | 9.418.642 | 9 | 8.638 |
| `suricata/dns` | P1 | 194.426 | 107.185.800 | 22 | 11.118 |
| `openssh/login_success` | P0 | 66 | 31.919 | 29 | 4.612 |
| `linux_audit/user_auth` | P0 | 2.566 | 614.455 | 7 | 1.622 |
| `linux_audit/user_acct` | P1 | 4.474 | 976.709 | 28 | 5.591 |
| `linux_audit/user_start` | P1 | 1.915 | 349.322 | 23 | 4.184 |
| `apache_access/http_request` | P0 | 102.705 | 26.954.434 | 96 | 19.962 |

- **P0.** Research 529.267 records (257.133.702 byte), Development 193 records (61.405 byte).
- **P1.** Research 200.815 records (108.511.831 byte), Development 73 records (20.893 byte).

## Đối chiếu và giới hạn

- Research khớp các số đếm DS.01 sau khi áp dụng đúng phạm vi. Apache gồm 102.705 HTTP request trực tiếp, loại 632 dòng Apache có request `-` và giữ Horde Combined ngoài phạm vi vì producer chưa được xác minh.
- OpenSSH giữ 29 dòng trực tiếp và 37 dòng JSON chỉ có tại collector. Ba bản sao xác minh được theo host, PID, đồng hồ syslog và nội dung xác thực được ghi riêng trong `collector_aliases.json`, kèm tham chiếu bản chính và SHA-256 của dòng collector. Dòng JSON collector-only giữ nguyên vỏ gốc. Timestamp trong provenance giữ cách viết gốc, gồm cả timestamp collector khi có. Không bổ sung snapshot Ansible.
- Ground Truth lưu trong `ground_truth/labels.jsonl`, giữ object nhãn, tên sidecar và số dòng sidecar/dòng log gốc. Research giữ 7.699 trong 61.862 tham chiếu của archive sau khi lọc nhóm sự kiện. Tập đối chứng có các quan sát ngoài cửa sổ gắn nhãn, không dùng việc thiếu nhãn để xác nhận một dòng là lành tính.
- Development phủ đủ 8 nhóm và mọi bản ghi đều là tập con nguyên byte của Research. Tập chọn ưu tiên bằng chứng web/IDS ngày 24/01, đăng nhập và các bước Audit đi kèm, DNS và mẫu đối chứng có nhiều loại giao thức/kết quả xác thực. Script kiểm chứng 9 cặp Alert–Flow và 22 cặp DNS–Flow cùng sensor/ID/khoảng thời gian/tuple, 6 cặp OpenSSH–Audit, 6 cặp OpenSSH–Flow và 3 cặp Apache–Flow. Các phép nối Apache–Flow và SSH–Flow chỉ tạo ứng viên theo endpoint và thời gian. File `ground_truth/relationships.json` ghi riêng loại phép nối và các raw references.
- Chạy trích xuất và kiểm chứng trên archive thật. File xác minh có số đếm và byte theo host, source, Event Type và P0/P1. Script qua Ruff check và format check. Lượt đầu dừng khi kiểm tra trường Audit lồng trong thông điệp có dấu nháy. Sau khi sửa cách trích trường, sáu cặp OpenSSH–Audit được đối chiếu với archive trước khi chạy lại toàn bộ.

## Thực thi lại

Chạy từ repository với một thư mục ngoài repository và một đường dẫn xác minh mới. Script kiểm tra pin SHA-256, đọc ZIP theo luồng và từ chối ghi đè đích đang có.

```powershell
backend/.venv/Scripts/python.exe -X utf8 -B scripts/build-russellmitchell-datasets.py --archive D:\CDM5\russellmitchell_no-pcaps.zip --destination D:\SOC-Datasets\ds02-rebuild --verification docs/ds02_rebuild_verification.json
```

[Script trích xuất và kiểm chứng](../scripts/build-russellmitchell-datasets.py) · [Kết quả xác minh](ds02_verification.json)
