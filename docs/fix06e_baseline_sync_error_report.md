# FIX.06E — Phân tích 14 ERROR baseline synchronization v1

Chạy riêng `test_graph_synchronization.py` và `test_graph_sync_recovery.py` với `pytest -q -ra --full-trace --color=no`. Kết quả **1 PASS, 2 SKIP, 14 ERROR**. Cả 14 node ID và trạng thái ERROR đều đã có trong baseline FIX.06D. Hai ca opt-in yêu cầu `SOC_TEST_GRAPH_SCHEMA_NEO4J=1` và không chạy trong đợt truy vết v1 này.

[Traceback đầy đủ từ pytest](fix06e_baseline_sync_traceback.txt)

## Nguyên nhân đã tái hiện

Chuỗi chung cho cả 14 lỗi là `sync` → `prepared` tại `backend/tests/test_normalized_storage.py:55` → `open_temporary_archive()` tại `scripts/verify-source-adapter.py:111`. Helper gọi `apply_migrations(connection)` nhưng tại dòng 122 chỉ chấp nhận tuple từ 1 đến 9. Thông báo vẫn ghi 0001–0008. Catalog hiện tại thực tế trả từ 1 đến 10, nên assertion dừng fixture trước khi archive raw, gọi ValidationService, lưu normalized event hoặc chạy synchronization v1.

Probe độc lập trên SQLite tạm cho kết quả:

| Catalog ban đầu | Migration áp dụng tiếp | Integrity và foreign key |
|---|---|---|
| Trống | 0001–0010 | PASS |
| Đến 0004 | 0005–0010 | PASS |
| Đến 0006 | 0007–0010 | PASS |

**Phân loại:** 14 lỗi quan sát được là lỗi setup do fixture lệch contract migration. Probe mới cho thấy migration chạy được trên catalog thử. Các traceback dừng trước thân test nên chưa đủ bằng chứng để kết luận logic synchronization/recovery v1 có hay không có lỗi production.

## Contract bị che và file cần sửa ở lượt riêng

- `scripts/verify-source-adapter.py` và `backend/tests/test_normalized_storage.py` cần thiết lập catalog được pin rõ theo mục đích của fixture. Fixture test đường hiện hành cần nhận 0010 và kiểm tra dữ liệu sau migration. Fixture test schema lịch sử cần tự tạo row hợp lệ tại đúng schema lịch sử.
- `backend/tests/test_graph_synchronization.py:201` kỳ vọng upgrade đến 0008. `backend/tests/test_graph_sync_recovery.py:284` cũng dừng kỳ vọng ở 0008. Khi fixture chung chạy được, cần cập nhật kỳ vọng tail theo catalog đang thử hoặc pin catalog lịch sử tường minh, giữ các assertion về state, transaction và integrity.
- `test_migration_0006_preserves_confirmed_state_and_legacy_unknown_intent` hiện sao chép normalized row mới vào database v5. `0003_normalized_persistence.sql` chỉ chấp nhận `SATISFIED`; normalized row mới theo policy `2.0.0` dùng `NOT_ASSESSED` với `technical-integrity`. `0010_validation_simplification.sql` giữ khả năng đọc row cũ và cho phép trạng thái mới. Ca upgrade nên tạo fixture lịch sử SATISFIED ở v5, giữ nguyên kỳ vọng bảo toàn row, rồi kiểm khả năng đọc cùng row mới sau 0010. Đây là xung đột contract nhìn thấy trong DDL và fixture, chưa phải traceback thứ hai được chạy.
- Không sửa, bỏ qua hoặc vô hiệu hóa test baseline trong FIX.06E. Lượt live Neo4j 5.26.34 kiểm sync v2.1 bằng Journal riêng, không thay thế nghiệm thu sync v1.

## 14 node ID

- `backend/tests/test_graph_synchronization.py::test_upgrade_from_0004_and_atomic_membership_constraints`
- `backend/tests/test_graph_synchronization.py::test_scope_skip_failure_and_graceful_resume`
- `backend/tests/test_graph_synchronization.py::test_durable_intent_and_acknowledgement_failure[unknown]`
- `backend/tests/test_graph_synchronization.py::test_durable_intent_and_acknowledgement_failure[wrong-fingerprint]`
- `backend/tests/test_graph_synchronization.py::test_durable_intent_and_acknowledgement_failure[ack-before]`
- `backend/tests/test_graph_synchronization.py::test_durable_intent_and_acknowledgement_failure[ack-after]`
- `backend/tests/test_graph_synchronization.py::test_durable_intent_and_acknowledgement_failure[ack-storage-down]`
- `backend/tests/test_graph_synchronization.py::test_policy_pinning_and_missing_marker_fail_closed`
- `backend/tests/test_graph_sync_recovery.py::test_retry_budget_persists_across_restart[False]`
- `backend/tests/test_graph_sync_recovery.py::test_retry_budget_persists_across_restart[True]`
- `backend/tests/test_graph_sync_recovery.py::test_sqlite_ack_retry_does_not_write_graph_again`
- `backend/tests/test_graph_sync_recovery.py::test_explicit_failed_retry_only_and_frozen_intent`
- `backend/tests/test_graph_sync_recovery.py::test_initialization_and_unprepared_claim_recover_only_same_job`
- `backend/tests/test_graph_sync_recovery.py::test_migration_0006_preserves_confirmed_state_and_legacy_unknown_intent`
