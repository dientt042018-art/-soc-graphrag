# FIX.06C — Nghiệm thu Scoped Identity Matching

**PASS trên 266 bản ghi DS.02 thật.** Toàn bộ 461 candidate occurrence có quyết định, và 3.294 kết quả cặp sự kiện giữ nguyên.

## Source audit và policy

Đã đọc tài liệu triển khai, đối chiếu bốn file trong ZIP. Resolver và tài liệu khớp từng byte. File test chỉ bỏ import thừa. Verifier bổ sung kiểm tra provenance, trạng thái mặc định, nguồn producer và chênh lệch từng cặp nếu có. Harness thêm `--identity-resolution-output` vào phiên bản hiện tại, giữ cả ba tùy chọn trước. Lượt kiểm chứng gọi ba hook báo cáo trên cùng `ReplayScopeReader` trước khi đóng SQLite tạm.

`schema_v21.py` và `mapping_v21.py` khớp SHA-256 của FIX.06A/B. DDL v2.1 và compiled OCSF cũng khớp hash đã nghiệm thu. Schema v1/v2.1, mapping, Data Pipeline, projection và synchronization giữ nguyên.

`ObservationPolicy.DISABLED` là mặc định. Verifier chọn tường minh `DS02_OBSERVED_LABEL` với policy `replay-identity-1.0.0` cho DS.02 replay. Cả 266 input chạy lại với policy mặc định đều giữ toàn bộ occurrence, trả fallback và không cấp ID. Với opt-in, kế hoạch vẫn `writable=False`. Không sinh namespace có thẩm quyền.

## Tích hợp và quyết định theo occurrence

Dùng 266 raw record DS.02 thật, 17 nguồn và binding đã provision, archived Source Snapshot, SQLite tạm và OCSF Toolkit v0.9.0. Cả 266 event READY, STORED, HANDOFF và VERIFIED_REPLAY_SCOPE. Replay storage trả 266 ALREADY_STORED. SQLite integrity và foreign-key checks PASS. 10 cảnh báo DNS khớp baseline và OpenSSH PID/hostname vẫn đạt 29/29.

266 Event ID khớp KG.08R.4. Từng occurrence khớp FIX.06B theo record, tổng 461 gồm 437 PENDING_RESOLUTION và 24 FALLBACK_ONLY. Verifier đối chiếu role, JSON Pointer, qualifier, canonical value và khóa SHA-256. Kiểm thử tập trung tách partition, environment, provenance, sensor/host và observed/authoritative. Replay resolver trên cả 266 input cho preview giống hệt.

Lượt tích hợp đầu có 265 READY. Một Suricata Flow (`gather/intranet_server/logs/suricata/eve.json:34015`) nhận RETRY vì `TOOLKIT_TIMEOUT`, nên harness dừng trước các hook. Lượt chạy lại sau khi full pytest kết thúc đạt 266/266 với cấu hình Toolkit và validation giữ nguyên. Cả ba đầu ra R.4, B và C đều được tạo từ cùng SQLite tạm ở lượt này.

## Thống kê đồ thị dự kiến

| Chỉ số | Quan sát |
|---|---:|
| Event | 266 |
| Entity duy nhất | 66 |
| Relationship | 437 |
| Entity được nhiều Event dùng chung | 54 |
| Entity liên kết nhiều source ID | 4 |
| Entity liên kết nhiều producer | 4 |
| Event không có cạnh | 9 |
| Thành phần liên thông yếu | 31 |
| Thành phần lớn nhất, gồm cả Event và Entity | 84 |

| Nhóm | Loại hoặc role | Số lượng |
|---|---|---:|
| Entity | `Account` | 16 |
| Entity | `IPAddress` | 33 |
| Entity | `Domain` | 12 |
| Entity | `Device` | 5 |
| Identity semantics | `OBSERVED_LABEL` | 66 |
| Relationship role | `HAS_ACCOUNT` | 87 |
| Relationship role | `SOURCE_IP` | 211 |
| Relationship role | `DESTINATION_IP` | 75 |
| Relationship role | `TARGET_DOMAIN` | 9 |
| Relationship role | `OBSERVED_ON` | 29 |
| Relationship role | `QUERIES_DOMAIN` | 15 |
| Relationship role | `DNS_ANSWER_DOMAIN` | 2 |
| Relationship role | `DNS_ANSWER_IP` | 9 |

| Lý do fallback | Occurrence |
|---|---:|
| `SPECIAL_IP_SCOPE_REQUIRED` | 17 |
| `invalid DNS name for candidate` | 7 |

Audit JSON ghi từng fallback theo record ID, JSON Pointer, role và lý do. Các occurrence FALLBACK_ONLY từ FIX.06B không được cấp Entity ID hay Relationship ID. Số Entity và cạnh là số quan sát từ preview. Thành phần liên thông tính trên các Event và Entity của kế hoạch, bao gồm cả Event cô lập. Việc dùng chung Entity theo nhãn quan sát không xác minh danh tính hay quan hệ nhân quả.

## Correlation parity và hồi quy

3.294/3.294 kết quả cặp sự kiện giống nhau giữa normalized payload gốc và view từ resolution preview. Tập record ID thu hồi khớp chính xác với KG.08R.4 và FIX.06B. Ground Truth chỉ được đọc sau khi tạo prediction.

| Quy tắc | Số cặp được so | Recovered | Missed / additional / unverifiable |
|---|---:|---:|---|
| EC.01 Alert–Flow | 468 | 9/9 | 0 / 0 / 0 |
| EC.02 DNS–Flow | 1.144 | 22/22 | 0 / 0 / 0 |
| EC.03-O OpenSSH–Audit | 1.682 | 6/6 ứng viên quan sát | 0 / 0 / 0 |

EC.03 vẫn BLOCKED vì thiếu account namespace có thẩm quyền. EC.04 và EC.05 vẫn BLOCKED vì thiếu network scope đã xác minh và endpoint máy chủ tương ứng.

- **33/33 FIX.06C, 59/59 FIX.06B và 70/70 FIX.06A PASS.** Ruff PASS trên ba file Python mới. `git diff --check` PASS.
- Full pytest **1.459 PASS, 61 FAIL, 61 ERROR, 13 SKIP và 803 subtest PASS**. Cả 122 lỗi baseline khớp node ID và trạng thái. Không có lỗi mới.

Không ghi Neo4j hoặc database chính. Policy production chưa được kích hoạt và projection vẫn ngoài phạm vi.

[JSON kiểm chứng](fix06c_scoped_identity_matching_verification.json) · [Audit từng occurrence, fallback và shared Entity](fix06c_resolution_preview_audit.json)
