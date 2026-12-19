# KG.08R.3 — Nghiệm thu Metadata Handoff

**PASS về chức năng và hồi quy. Ruff còn lỗi.** Cả 266 bản ghi DS.02 thật đi qua Data Pipeline, OCSF Toolkit v0.9.0 và SQLite tạm. `ReplayScopeReader` xác minh scope cho toàn bộ Graph Handoff đã lưu.

## Thiết lập và cách kiểm chứng

Hai file implementation và test của KG.08R.3 khớp từng byte với ZIP. README trong `docs/` cũng khớp với gói. Năm file triển khai, cấu hình và test của KG.08R.2 khớp với gói KG.08R.2. Cả tám test KG.08R.2 đều PASS.

`scripts/verify-fix05e.py` bổ sung tùy chọn `--scope-plan`. Ở chế độ này, harness xác minh provenance và byte range trong DS.02, provision một environment, một client, 17 source và 17 binding theo `development-ds02.json`, rồi áp dụng scope trước khi cấp authorization và tạo Ingestion Envelope. Cả 17 authorization context khớp environment ID, client ID, source ID, binding ID và external source ID trong plan. Áp dụng lại scope trả 0 cập nhật. JSON ghi đầy đủ các ID đã kiểm tra.

Pipeline dùng 266 raw record thực tế và Time Context OpenSSH gắn với SHA-256 của raw bytes. Raw archive, Decoder, Adapter, Parser, Mapping, Event Builder, Toolkit và Normalized Storage chạy bằng implementation hiện tại. Harness dùng đối tượng transport kiểm thử cục bộ và không gọi Kafka hoặc Neo4j. Kết quả pipeline dùng các normalized event được tạo và lưu bởi chính pipeline.

## Kết quả dữ liệu thật

| Chỉ số | Kết quả |
|---|---:|
| READY / STORED / HANDOFF | 266 / 266 / 266 |
| VERIFIED_REPLAY_SCOPE | 266 |
| Sensor Scope | 83 |
| Host Scope | 183 |
| Account Observation Scope | 87 |
| Account namespace / network scope giả định | 0 / 0 |
| OpenSSH PID / observed hostname đối chiếu trực tiếp raw bytes | 29/29 / 29/29 |
| Toolkit VALID / VALID_WITH_WARNINGS | 256 / 10 |
| ALREADY_STORED khi replay | 266 |

Mười cảnh báo OCSF đều nằm trên các bản ghi DNS đã biết. Record ID, mã, nội dung và số lần xuất hiện khớp lượt KG.08R.1-FIX. SQLite giữ 266 raw records, 266 normalized events và 266 raw references. Graph projection state và graph sync job items đều rỗng. `integrity_check` và `foreign_key_check` PASS. Sáu trang scope giữ nguyên các Handoff item và cursor của API đọc hiện có. Snapshot các bảng ứng dụng trước và sau đọc giống nhau.

## Ca âm và hồi quy

- Binding sai bị RawRepository từ chối với `invalid_source_context`. Khi scope plan tham chiếu binding không khớp snapshot đã lưu, reader trả `ARCHIVED_SCOPE_OR_BINDING_MISMATCH`.
- Sai source hoặc digest của raw reference trả `RAW_REFERENCE_INTEGRITY_MISMATCH`. Sai partition trả `RAW_NOT_IN_DECLARED_PARTITION`. Cùng digest xuất hiện trong hai partition bị từ chối ở cả hai với `RAW_DIGEST_AMBIGUOUS_ACROSS_PARTITIONS`.
- Snapshot thiếu metadata từ trước lúc cấp scope trả `MISSING_SCOPE` và không được backfill. Thay cấu hình registry hiện tại không đổi kết quả đọc snapshot đã lưu. Các ca âm và test contract dùng fixture riêng trên SQLite tạm.
- Pytest tập trung **19/19 PASS**, gồm 8 ca KG.08R.2 và 11 ca KG.08R.3. Toàn bộ suite đạt **1.268 PASS, 61 FAIL, 61 ERROR, 13 SKIP và 803 subtest PASS**. Cả 122 node ID baseline khớp trạng thái FAIL/ERROR, với 0 lỗi mới.
- Ruff báo 17 lỗi trong phạm vi đã chạy. Gồm 13 lỗi backend baseline, 3 lỗi sắp xếp import trong các file đi kèm KG.08R.2/R.3 và 1 `BLE001` có sẵn trong FIX.05E. Các lỗi này được ghi lại và file gói được giữ nguyên.

Account Observation Scope chỉ biểu thị phạm vi so sánh account label quan sát được trên một host partition của replay. EC.03 vẫn BLOCKED vì thiếu account namespace có thẩm quyền. Database chính và Graph Schema được giữ nguyên. Event Correlation nằm ngoài lượt nghiệm thu.

[JSON kiểm chứng, danh sách node ID và lỗi Ruff](kg08r3_metadata_handoff_verification.json)
