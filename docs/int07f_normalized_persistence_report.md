# INT.07F – Normalized Persistence

## Schema và contract

SQLite-only thay thế phương án Normalized JSONL + SQLite. Migration 0003 thêm hai bảng vào SQLite SOC hiện có.

| Bảng | Nội dung |
| --- | --- |
| `normalized_events` | Event UUIDv5, processing run/unit, environment/source, OCSF class và event time theo epoch milliseconds. Snapshot JSON TEXT và SHA-256. Mapping reference, schema version/compile version/hash, transform revisions, evidence và decision policies. Report BLOB, SHA-256, correlation ID, validation status, Toolkit version, graph eligibility và thời điểm lưu. |
| `normalized_event_raw_refs` | Event ID, raw record ID, ordinal và JSON đầy đủ của `cdm.raw.record.v1`. Khóa chính gồm event ID và ordinal. Khóa ngoại nối về event và raw record. |

Migration thêm uniqueness theo scope và processing identity, index theo environment/source/event time và index tra ngược theo raw record ID. Raw payload và report lưu dạng BLOB. Normalized payload dùng đúng bytes đã được kiểm định, decode UTF-8 để lưu TEXT và encode lại cho cùng chuỗi bytes.

`NormalizedStorageService.persist(ValidationGateResult)` trả `STORED`, `ALREADY_STORED` hoặc `SKIPPED`, kèm processing status gốc. Service nhận snapshot của quyết định `READY` có normalized storage eligibility, đối chiếu digest payload với report, kiểm digest và correlation của report và đối chiếu trạng thái report. Repository kiểm raw ID tồn tại, đúng environment/source và SHA-256 khớp cả metadata lẫn raw BLOB. Event và toàn bộ raw refs được ghi trong một transaction `BEGIN IMMEDIATE` trên SQLiteDatabase hiện có. `get_event(event_id)` và `list_raw_references(event_id)` đọc lại trên snapshot SQLite read-only.

UUIDv5 dùng namespace `urn:soc-graphrag:normalized-event:v1` và tên là bộ JSON có thứ tự `[environment_id, source_id, processing_run_id, processing_unit_id]`. Replay cùng identity, payload bytes và lineage trả bản đã lưu. Lineage gồm ordered raw references, mapping và schema reference, transform revisions và policy metadata. Lần kiểm định độc lập có thể tạo correlation ID khác. Replay giữ bytes report của lần commit đầu. Khác payload hoặc lineage trong cùng identity phát `NormalizedIdentityConflict`. Hai unit khác nhau có cùng payload vẫn có hai event ID. Lỗi SQLite phát `NormalizedStorageUnavailable` và giữ nguyên quyết định Core.

## Kiểm chứng

| Nguồn có archive attribution | Raw | READY | Đã lưu | Raw refs truy được | Replay đã tồn tại |
| --- | ---: | ---: | ---: | ---: | ---: |
| Suricata | 100 | 100 | 100 | 100 | 100 |
| OpenSSH | 29 | 0 | 0 | 0 | 0 |
| Ansible | 8 | 2 | 2 | 2 | 2 |
| **Tổng** | **137** | **102** | **102** | **102** | **102** |

Toolkit CLI thật kiểm định candidate trong verifier. 29 OpenSSH `HOLD` được bỏ qua và sáu Ansible fragments dừng ở Parser. Fixture test có thêm ca `RETRY` được bỏ qua. Khi tắt archive attribution, 131 handoff `HOLD` cho 0 event và 0 raw refs. Verifier đọc lại 102 event, đối chiếu payload/report bytes, truy raw BLOB theo reference và kiểm digest. Sau replay, số hàng vẫn là 102 event và 102 raw refs. Cả hai chế độ bảo toàn raw bytes, receipts và `PENDING` của 137 bản ghi. Chế độ INT.07D khớp SHA-256 summary trước đó. Chế độ chỉ validation INT.07E kiểm định thành công 102 candidate.

| Kiểm tra | Kết quả |
| --- | --- |
| INT.07F pytest | 14 PASS |
| Full backend pytest | 1.108 PASS, 786 subtest, một cảnh báo deprecation Starlette TestClient |
| Ruff check và format phạm vi thay đổi | PASS |
| uv lock check và cài sạch từ lockfile | PASS |

Ca kiểm thử dùng SQLite thật và Core với mô phỏng Toolkit cho fixture. Verifier dùng Toolkit CLI thật. Test kiểm upgrade từ version 2, scope/digest/raw bất hợp lệ, digest report, snapshot UTF-8, identity conflict, xử lý replay đồng thời và rollback cả transaction khi lần ghi reference thứ hai lỗi. Migration chỉ chạy trên DB tạm trong lượt nghiệm thu.

## File

- `backend/src/soc_graphrag/modules/normalized_storage/{__init__,models,repository,service}.py` và `backend/src/soc_graphrag/infrastructure/migrations/0003_normalized_persistence.sql`.
- `backend/tests/test_normalized_storage.py`. Cập nhật kỳ vọng catalog trong `test_payload_decoder.py`, `test_raw_persistence.py` và `test_source_persistence.py`.
- `scripts/verify-event-builder.py` thêm `--persist`. `verify-source-adapter.py` và `verify-raw-consumer.py` cập nhật catalog migration dùng cho DB tạm.
- `README.md` và `docs/int07_design.md` cập nhật quyết định SQLite-only.

```powershell
$pack = 'D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl'
$archive = 'D:\CDM5\russellmitchell_no-pcaps.zip'
uv run --project backend --locked python -B scripts/verify-event-builder.py --allow-draft --sample $pack --archive $archive --allow-archive-attribution --persist
```

Giới hạn OpenSSH vẫn là thiếu producer evidence và trusted year/timezone. Kết quả archive attribution áp dụng trong đánh giá. API và worker chưa gọi dịch vụ lưu normalized trong luồng chạy thường.
