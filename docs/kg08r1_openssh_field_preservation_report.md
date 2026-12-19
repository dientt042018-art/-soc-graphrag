# KG.08R.1 — OpenSSH field preservation

**Kết luận.** Hai trường mới đạt **29/29** từ Raw đến Graph Handoff và hai verifier đều xử lý đủ 266 record. Kết quả chung **PARTIAL** vì hồi quy đầy đủ còn lỗi và các pin Graph Extraction, producer approval chưa theo phiên bản mới.

## Bản vá và preflight

Đã tìm thấy ZIP tại `C:\Users\Anthony\Downloads\KG08R1_OpenSSH_Field_Fix.zip`. SHA-256 là `d328c6f84505f89c07ab447e6bd05821bb87f86c760a632dd9713ec0d3298cb5`. Hai config trong working tree khớp từng byte với hai config trong ZIP. Phép thử dùng working tree đã có bản vá.

| Config | Version đang nạp | SHA-256 | Kết quả |
|---|---|---|---|
| `openssh.auth.accepted` | 1.0.1 | `a955704e99f76a558685f7d3865e59a6eb23be1649b8b3e4bac5b2458db46cb7` | Parser preflight nhận 7 config và không báo lỗi route. |
| `linux_auth.ssh_login_accepted` | 0.1.3 | `665c38b790317d0a35dab9df69f0d4e2c20d2729f6b6d1177ec31b62aff70780` | Mapping preflight nạp 9 mapping có draft opt-in. PreparedMapping resolve đúng reference, từ chối digest sai và reference phiên bản cũ trong snapshot này. |

Hai phụ thuộc vẫn dùng pin cũ. `knowledge_graph/extraction/profiles.py` resolve OpenSSH mapping lịch sử `0.1.2` nhưng trả `None` cho reference `0.1.3`. Vì vậy 29 Handoff item đã có hai trường mới nhưng phiên bản mapping hiện chưa được Graph Extraction chấp nhận. `normalization/mapping_input/source_context.py` còn yêu cầu parser `1.0.0` trên đường duyệt producer theo policy cũ. Phép gọi trực tiếp `approval_channel()` từ chối `1.0.1`. Hai phát hiện không làm thay đổi kết quả Graph Handoff của FIX.05E. Chúng giới hạn việc dùng patch qua các đường phụ thuộc pin.

## Bảo toàn trường và dữ liệu thật

Chạy độc lập `verify-fix05e.py` và audit KG.08 với Development Dataset và trusted OpenSSH time pack ghép theo SHA-256. Mỗi lượt dùng SQLite tạm và Toolkit CLI thật. Cả hai đạt **266 READY, 266 STORED, 266 HANDOFF** và 266 lần lưu lại theo cùng identity trả `ALREADY_STORED`. SQLite integrity và foreign keys đạt.

| Trường | Raw | Parsed | Candidate | Toolkit | SQLite | Graph Handoff |
|---|---:|---:|---:|---:|---:|---:|
| `unmapped.openssh_sshd_pid` | 29/29 | 29/29 | 29/29 | 29/29 | 29/29 | 29/29 |
| `unmapped.openssh_observed_hostname` | 29/29 | 29/29 | 29/29 | 29/29 | 29/29 | 29/29 |

PID được chuyển từ chữ số sang số nguyên và so đúng giá trị ở mọi tầng. Hostname khớp chuỗi gốc. Cả 29 OpenSSH là `VALID`. Với 237 record ngoài OpenSSH, số lượt qua mỗi stage và trạng thái Toolkit theo nhóm khớp baseline KG.08. Tập ID và mã của 10 cảnh báo DNS cũng khớp. **0 cảnh báo OCSF mới**. Phép đối chiếu 237 record dùng kết quả theo nhóm, danh sách cảnh báo và kiểm integrity từng lượt. Baseline KG.08 không lưu payload từng event để so byte trực tiếp giữa hai lượt.

Kiểm 18 ca tổng hợp qua Decoder và ParserService thực tế, chia đều cho `password` và `publickey`. PID dương thông thường và `9223372036854775807` parse thành số nguyên. PID rỗng, 0, âm, có chữ hoặc khoảng trắng trả `UNSUPPORTED_RECORD_TYPE`. Giá trị vượt int64 hoặc dài hơn 19 chữ số trả `INVALID_CAPTURE_VALUE`. Không có partial parsed record trong các ca bị từ chối.

Audit verifier đọc PID từ `unmapped.openssh_sshd_pid` cho SSH và đọc hostname quan sát từ `unmapped.openssh_observed_hostname`. Hostname này ở accessor riêng với host đã xác minh. EC.03 vẫn BLOCKED khi thiếu host scope và account namespace đã xác minh, đúng với phạm vi KG.08R.1.

## Hồi quy

Lượt sandbox đầu dừng khi `TestClient` khởi tạo `asyncio.socketpair` của Windows và chờ ở `socket.accept`. Lượt có quyền loopback đã chạy tới 100%. Kết quả toàn bộ backend là **1.234 PASS, 68 FAIL, 61 ERROR, 13 SKIP**, cùng **803 subtests PASS**. Pytest trả exit code 1. Neo4j và các fixture archive tùy chọn nằm trong các ca skip.

Chạy lại đúng 129 node ID lỗi bằng hai config trước bản vá từ HEAD, thay thế luồng đọc hai file trong process. Các phần khác của working tree giữ nguyên. **122 ca vẫn lỗi**, gồm 61 FAIL và 61 ERROR. Ví dụ fixture storage còn kỳ vọng catalog migration 0001–0008 và verifier Development cũ còn kỳ vọng `NO_MATCH` cho các nhóm hiện đã có mapping.

**7 ca pass với config cũ và fail với patch** được phân loại như sau.

| Số ca | Tầng | Khác biệt đã xác minh |
|---:|---|---|
| 3 | Parser integration | Assert toàn bộ `ParsedRecord.data` theo cấu trúc cũ. Tám trường cũ khớp, output có thêm `pid: 1`. |
| 2 | Mapping integration | Assert danh sách unmapped chỉ có auth method. Output có thêm PID và hostname theo patch. |
| 1 | Event Builder integration | Candidate khớp các thuộc tính cũ. Assertion cho `unmapped` thiếu hai key mới. |
| 1 | CDM Mapping Runtime | Fixture gọi Mapper trực tiếp với ParsedRecord cũ thiếu PID/hostname. Hai allowlist rule mới tạo thêm hai diagnostic `INPUT_MISSING`, làm sai assertion về danh sách issue. Lỗi enum ban đầu vẫn được phát hiện. Đây là thay đổi hành vi diagnostic với caller dùng input cũ. |

Ngoài các test đã chạy, `scripts/verify-parsers.py` vẫn có assertion tập key OpenSSH theo cấu trúc cũ. Chưa chạy verifier này với pack lịch sử. Chi tiết 129 node ID và 7 ca thay đổi được ghi trong JSON.

Ruff check và format check cho audit verifier đạt. Ruff trên `backend/src backend/tests` báo 13 lỗi ở `normalized_storage/service.py`, `test_fix05c1_mapping_extensions.py` và `test_fix05d_validation_simplification.py`. Chúng nằm ngoài hai config đã đối chiếu. Git whitespace check đạt.

Thay đổi của lượt nghiệm thu gồm accessor trong `scripts/verify-kg08-correlation-fields.py`, báo cáo và JSON này.
