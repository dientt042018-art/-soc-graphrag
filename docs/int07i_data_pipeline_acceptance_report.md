# INT.07I – Data Pipeline Acceptance

Pipeline P0 đạt nghiệm thu từ Simulator đến Normalized Storage và Knowledge Graph Data Handoff. Có thể chuyển sang INT.08 để xây dựng Graph Schema và Graph Projection.

## Môi trường

- Windows host, Docker Linux Engine 29.4.3 và container Kafka thử nghiệm riêng từ image cục bộ `apache/kafka:4.3.2`. Listener broker ở `127.0.0.1:19092`. Topic 3 partitions, replication factor 1 và consumer groups có ID riêng cho mỗi lượt.
- Simulator chạy trong Python environment của repository Simulator. Gateway chạy trong tiến trình Uvicorn riêng. Hai worker SOC chạy bằng implementation thật và giao tiếp qua Kafka hoặc SQLite. Các listener HTTP dùng port loopback riêng do hệ điều hành cấp.
- SQLite tạm áp dụng migration 0001–0004. Provision Source Registry và cấp credential thử nghiệm trước khi replay. Hai binding Suricata và Ansible được cấp policy `development_replay`. Runtime đọc approval từ source snapshot qua Gateway và Kafka.
- Toolkit CLI `v0.9.0` và OCSF schema `1.7.0` khớp SHA-256 đã pin. Mapping draft được opt-in tường minh. Archive được đọc để đối chiếu record pack và trích hai Ansible snapshots. Producer attribution đến từ Source Registry.

## Nghiệm thu

| Kịch bản | Kết quả | Quan sát |
| --- | --- | --- |
| 5.1 Simulator-to-SOC | PASS | Catalog khớp baseline 100 Suricata, 29 OpenSSH và 6 Ansible fragments. Simulator hoàn thành 135 HTTP attempts, 135 accepted, 0 retries, 0 failed, 0 unconfirmed. Raw SQLite archive đủ 135 record. Normalization Worker hoàn thành record trong khi replay còn chạy, cuối lượt có 100 READY, 29 HOLD và 6 FAILED. |
| 5.2 Ansible snapshots | PASS | Gửi hai snapshots đầy đủ qua HTTP thật và lưu hai normalized event. Sáu fragments từ scenario vẫn dừng ở Parser với `INVALID_RECORD_STRUCTURE`. |
| 5.3 Idempotency | PASS | Lần gửi lặp sinh receipt `DUPLICATE`. Cùng message ID với bytes khác sinh `QUARANTINED` và giữ nguyên bằng chứng gốc. Message ID khác với cùng bytes có raw ID và normalized event ID riêng. |
| 5.4 Restart và backlog | PASS | Khi Normalization Worker dừng, Raw Consumer archive một record `PENDING`. Khi Raw Consumer dừng, Gateway tiếp tục nhận một request 202 và Kafka giữ record chưa commit offset. Hai worker xử lý backlog khi khởi động lại. Các bản ghi đã commit khớp snapshot trước restart. |
| 5.5 Authorization và attribution | PASS | HTTP 401 và 403 đều trả `not_enqueued`, Kafka offsets và SQLite counts giữ nguyên. Nguồn Suricata phụ thiếu approval đi vào HOLD. OpenSSH giữ `TRUSTED_SYSLOG_TIME_MISSING` cùng diagnostics thiếu producer evidence. |
| 5.6 Traceability và handoff | PASS | Đối chiếu toàn bộ wire records với Kafka readback, receipt fingerprints, metadata, raw bytes và SHA-256. READY events khớp processing identity, mapping/schema references, transform revisions, report/digest, producer attestation và ordered raw references. INT.07H đọc đủ 106 event qua 7 trang với limit 17. |

| Nguồn | HTTP 202 | Kafka receipts | Raw archived | READY | HOLD | FAILED | Normalized commit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Suricata | 106 | 106 | 104 | 104 | 0 | 0 | 104 |
| OpenSSH | 29 | 29 | 29 | 0 | 29 | 0 | 0 |
| Ansible | 8 | 8 | 8 | 2 | 0 | 6 | 2 |
| Suricata phụ thiếu approval | 1 | 1 | 1 | 0 | 1 | 0 | 0 |
| Tổng | 144 | 144 | 142 | 106 | 30 | 6 | 106 |

Có 142 receipt `ARCHIVED`, 1 `DUPLICATE` và 1 `QUARANTINED`. Trạng thái cuối gồm 136 `COMPLETED` và 6 `FAILED`. Cả `PENDING`, `PROCESSING` và `RETRY_WAIT` đều bằng 0. Handoff theo source trả 104 Suricata và 2 Ansible với ID duy nhất. SQLite integrity check và foreign key check đều đạt. Offset cuối là `{0: 143, 1: null, 2: 1}`. Partition 1 rỗng.

## Hiệu năng

Baseline đo riêng scenario 135 record ở replay rate cấu hình 20 record/s. Bắt đầu đo khi gửi request start replay. Mỗi chỉ số dùng lần quan sát đầu tiên khi stage hoàn thành, với vòng polling mục tiêu 50 ms. Normalization tính mọi raw record đạt trạng thái cuối, gồm READY, HOLD và FAILED.

| Stage | Số record | Thời gian | Throughput |
| --- | ---: | ---: | ---: |
| HTTP Acquisition | 135 | 8,110 s | 16,646 record/s |
| Raw Persistence | 135 | 8,297 s | 16,271 record/s |
| Normalization | 135 | 23,047 s | 5,858 record/s |
| Normalized commit | 100 | 22,235 s | 4,497 event/s |

Backlog SQLite lấy mẫu đạt tối đa **103 raw record** đã archive và chưa ở trạng thái cuối. Hai ca restart chủ đích tạo backlog một record ở từng tầng. Latency từ `received_at` đến lần quan sát đầu tiên normalized commit trên 100 event có min **679,1 ms**, p50 **8.856,7 ms**, p95 **15.616,6 ms** và max **16.291,7 ms**. Chỉ số latency gồm sai số quan sát do polling và ghi processing state, nên là cận trên của thời điểm commit trong lượt đo. Phép đo áp dụng cho workload cục bộ này.

## Regression và tài nguyên

- Full backend pytest với fixture RussellMitchell đạt **1.145 PASS, 786 subtest PASS, 0 FAIL, 0 SKIP**. Ghi nhận một cảnh báo deprecation Starlette TestClient. Ruff check, format của verifier và Git whitespace đều đạt.
- Một lần chạy đầu dừng đột ngột sau startup, trước khi verifier báo kết quả kịch bản. Nguyên nhân của lần thoát này chưa xác định. Gateway, Simulator, topic và SQLite của lần đó được dọn riêng. Hai lượt chạy đầy đủ sau đó đều PASS.
- Đã xác minh dừng các listener và broker riêng, xóa topic/groups và xóa SQLite tạm. Kiểm lại trên port 19092 sau cleanup cho kết quả `BLOCKED` do Kafka metadata không khả dụng. Docker Desktop được khởi động để chạy test và hiện vẫn hoạt động.
- Có thêm `scripts/verify-data-pipeline.py`. Cập nhật README, thiết kế INT.07 và roadmap. Dòng INT.07H trong roadmap được khôi phục bằng cách gỡ bản sao nguyên văn của đặc tả INT.07I bị chèn vào ô. Các thao tác ghi dữ liệu dùng broker và SQLite thử nghiệm.

## Chạy lại

Chuẩn bị broker thử nghiệm trên loopback, hai Python environment đã đồng bộ từ lockfile và Toolkit đúng pin. Ví dụ dưới đây dùng địa chỉ Kafka loopback mặc định. Đổi `--broker` sang port của broker thử nghiệm nếu khác.

```powershell
uv run --project backend --locked python -B -X faulthandler scripts/verify-data-pipeline.py `
  --simulator "D:\soc-log-replay-simulator" `
  --sample "D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl" `
  --archive "D:\CDM5\russellmitchell_no-pcaps.zip" `
  --broker 127.0.0.1:9092 --rate 20 --allow-draft
```

Verifier tự provision SQLite tạm, khởi chạy Simulator, Gateway và hai worker, dọn tài nguyên do nó tạo, và báo `BLOCKED` nếu preflight thiếu hạ tầng. Khi chạy thủ công, cấu hình cùng SQLite path cho Gateway và hai worker, cùng raw topic cho Gateway và Raw Consumer, sau đó chạy Simulator với destination và credential đúng scope. [Hướng dẫn Data Pipeline](../README.md#khởi-chạy-data-pipeline)

Giới hạn P0 còn trusted time của OpenSSH, sáu Ansible fragments và ca mất native acknowledgement C-E4 đã chấp nhận ở INT.04. Tầng Graph Synchronization và Recovery thuộc INT.08E. [Thiết kế INT.07](int07_design.md) · [Roadmap](roadmap.md)
