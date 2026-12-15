# INT.07G – Normalization Worker

## Luồng xử lý

`NormalizationPipeline.process(raw, identity)` điều phối Decoder → Source Adapter → Parser → MappingInput Builder → Mapping → Event Builder → Validation → Normalized Storage. Registry dùng chung một mapping/schema snapshot. Stage thất bại trả diagnostics và kết quả upstream liên quan. Khi đã tới Validation Gate, kết quả giữ processing decision và provenance. Lỗi ghi normalized storage trả kết quả retry hoặc failed với quyết định Core giữ nguyên.

Worker độc lập đọc batch tối đa 50 ID sẵn có. Nó claim từng ID trong một transaction ngắn, chạy pipeline ngoài transaction claim rồi ghi trạng thái. Khi rảnh, worker đợi 200 ms. Ctrl+C hoặc SIGTERM đặt cờ dừng để hoàn tất record hiện tại trước khi thoát. Khóa file OS theo SQLite path ngăn hai worker cùng xử lý một database cục bộ. Lock file có thể tồn tại sau lần chạy và kernel giải phóng khóa khi handle đóng hoặc tiến trình thoát.

| Kết quả | State | Quality decision |
| --- | --- | --- |
| Lưu thành công hoặc đã lưu | `COMPLETED` | `READY` |
| Gate giữ lại record | `COMPLETED` | `HOLD` |
| Toolkit retryable | `RETRY_WAIT` | `RETRY` |
| SQLite normalized ghi lỗi tạm thời | `RETRY_WAIT` | `READY` |
| Lỗi vĩnh viễn trước gate | `FAILED` | `NOT_EVALUATED` nếu chưa có quyết định |
| Hết retry | `FAILED` | Quyết định thực tế gần nhất |

Worker chờ 2 giây cho retry đầu, nhân đôi đến tối đa 60 giây và cho phép 5 retry sau lần đầu. SQLite state giữ run/unit, snapshot digest, số attempt, lịch retry, stage, diagnostics, quality decision và normalized event ID. Transport receipts và raw BLOB giữ nguyên.

## Evidence, identity và recovery

Builder yêu cầu attestation có scope cho raw digest, raw ID, source, environment và binding phù hợp. Pipeline có điểm truyền attestation producer và time từ caller nội bộ. CLI runtime chưa có nguồn attestation đã được duyệt. Source hint hoặc parser candidate không cấp được producer evidence. OpenSSH thiếu trusted time cũng không được suy từ ingestion timestamp. Mapping draft cần opt-in tường minh. Verifier archive cấp attestation riêng cho RussellMitchell khi có flag.

Lần claim đầu cấp một run UUID và dùng raw record ID làm unit. Hai giá trị được lưu trước khi xử lý, cùng SHA-256 của bộ mapping references và schema snapshot. Retry và restart dùng lại identity. Thay đổi snapshot trong khi còn work dở phát `NORMALIZATION_SNAPSHOT_CONFLICT`. Khi restart, worker lấy khóa trước khi phục hồi record `PROCESSING`. Nếu đã có event cùng scope, run/unit và đúng raw link, worker khôi phục `COMPLETED/READY`. Nếu chưa commit, worker đưa record về hàng retry trong ngân sách còn lại. INT.07F cung cấp UUIDv5 và idempotency ở ranh giới ghi.

## Dữ liệu thật

| Attribution | Nguồn | Raw | COMPLETED | READY | HOLD | FAILED | RETRY_WAIT | Event đã lưu |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Bật | Suricata | 100 | 100 | 100 | 0 | 0 | 0 | 100 |
| Bật | OpenSSH | 29 | 29 | 0 | 29 | 0 | 0 | 0 |
| Bật | Ansible | 8 | 2 | 2 | 0 | 6 | 0 | 2 |
| Tắt | Suricata | 100 | 100 | 0 | 100 | 0 | 0 | 0 |
| Tắt | OpenSSH | 29 | 29 | 0 | 29 | 0 | 0 | 0 |
| Tắt | Ansible | 8 | 2 | 0 | 2 | 6 | 0 | 0 |

Sáu Ansible fragments dừng ở Parser với `INVALID_RECORD_STRUCTURE` và `NOT_EVALUATED`. Mỗi chế độ xử lý tất cả 137 raw records trong một attempt mỗi record.

Lượt evaluation bật archive attribution chạy Toolkit CLI thật cho các candidate đủ điều kiện. Lượt tắt archive attribution vẫn opt-in draft để kiểm chứng ranh giới evidence với cùng mapping. Cả hai lượt xử lý record bổ sung sau khi worker đã bắt đầu, xác nhận raw bytes và receipts, sau đó xác nhận restart giữ nguyên terminal state và số event.

Lượt có Toolkit thật xử lý 137 raw records trong 48,219 giây, tương đương **2,841 raw record/giây**. Lượt thiếu evidence xử lý 137 record trong 7,828 giây, tương đương 17,501 raw record/giây. Phép đo gồm xử lý worker, validation nếu đủ điều kiện, lưu SQLite và thời gian đợi của verifier. Lượt thiếu evidence đo đường `HOLD` trước Toolkit.

## Kiểm thử và file

| Kiểm tra | Kết quả |
| --- | --- |
| INT.07G pytest | 9 PASS |
| Full backend pytest | 1.117 PASS, 786 subtest PASS, 0 FAIL, 1 cảnh báo deprecation từ Starlette TestClient về HTTPX |
| Ruff check/format và uv lock check | PASS |
| Wheel tạm | Có worker, migration 0004, source profiles và parser configs |
| Verifier INT.07D | SHA-256 summary khớp baseline |

Unit/integration test dùng SQLite thật. Các ca Toolkit trong test worker có mock và ca executable thiếu dùng nhánh lỗi thật của adapter. Verifier dataset dùng Toolkit cục bộ, không cần Kafka hoặc Neo4j. Test bao phủ batch chưa đầy, polling, worker thứ hai, shutdown, retry cap, persistence retry giữ `READY`, snapshot conflict, restart trước/sau commit và upgrade từ 0003.

- Thêm `modules/normalization/{models,pipeline,state}.py`, `worker/normalization_worker.py` và `infrastructure/migrations/0004_normalization_state.sql` trong package `soc_graphrag`.
- Cập nhật `modules/raw_ingestion/{models,repository}.py`, `core/config.py`, `backend/hatch_build.py` và `.gitignore` cho processing state, cấu hình, tài nguyên của wheel và lock file.
- Thêm `backend/tests/test_normalization_worker.py` và `scripts/verify-normalization-worker.py`. Cập nhật `test_payload_decoder.py`, `test_raw_persistence.py`, `test_source_persistence.py`, `test_normalized_storage.py`, `verify-raw-consumer.py` và `verify-source-adapter.py` cho catalog migration và fixture dùng chung.
- Cập nhật `README.md` và `docs/int07_design.md`.

## Chạy và giới hạn

Sau khi áp dụng migration 0004 trên DB đã chọn, chạy `uv run --project backend --locked python -m soc_graphrag.worker.normalization_worker`. Bộ mapping hiện tại là draft, nên lệnh mặc định yêu cầu phê duyệt trước khi sử dụng. Thêm `--allow-draft` cho phép kiểm thử draft. Các lần migrate trong nghiệm thu dùng SQLite tạm.

```powershell
uv run --project backend --locked python -B scripts/verify-normalization-worker.py --allow-draft --sample "D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl" --archive "D:\CDM5\russellmitchell_no-pcaps.zip" --allow-archive-attribution
```

Bỏ flag `--allow-archive-attribution` để lặp lượt kiểm tra thiếu evidence. Kết luận nghiệm thu áp dụng cho worker P0 cục bộ và Toolkit Windows AMD64. Nguồn triển khai còn cần mapping đã duyệt và nguồn attestation hợp lệ. [Thiết kế INT.07](int07_design.md)
