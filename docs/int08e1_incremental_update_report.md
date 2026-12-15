# INT.08E.1 – Incremental Update Acceptance

| Phạm vi | Kết luận |
| --- | --- |
| Synchronization State | **PASS.** Migration 0005 và dữ liệu job/item/current state đã kiểm trên SQLite tạm. |
| Incremental Update | **PASS.** Neo4j thật xử lý đúng fixed membership và late arrivals. Lượt rỗng không gọi projection. |
| Durable Intent | **PASS.** Fingerprint đã commit trong SQLite trước Neo4j write. Acknowledgement, mất xác nhận và kết quả không khớp được xử lý ở các ranh giới tương ứng. |
| Automatic Recovery | **NOT_IMPLEMENTED.** Intent chưa xác định giữ nguyên và target bị chặn để E.2 xử lý. |
| Real-world Cross-source Linkage | **BLOCKED.** Workload giữ nguyên. Suricata và Ansible chưa có địa chỉ chung kèm verified scope evidence. [INT.08C.2](int08c2_entity_resolution_report.md) |

## Triển khai

- Migration `0005_graph_synchronization.sql` thêm `graph_sync_jobs`, `graph_sync_job_items` và `graph_projection_state`. Job chốt membership bằng một `INSERT … SELECT` trong transaction tạo job. Status, attempts, fingerprints, policy/version pins và errors tách khỏi normalized payload.
- `knowledge_graph/synchronization/` cung cấp models, SQLite repository, target ownership và orchestration. `worker/graph_sync_worker.py` chạy hữu hạn theo job, xử lý tín hiệu dừng. `scripts/update-knowledge-graph.py` có `create`, `run` và `status`. `status` đọc SQLite độc lập với Neo4j.
- Projection tách `prepare`/`apply` và giữ `project` tương thích. Read-by-ID tái sử dụng kiểm tra handoff INT.07H. Tái sử dụng policy artifacts, Neo4j transactions và primitive OS file lock đã dùng ở Normalization Worker. Các test/verifier cũ chỉ cập nhật migration catalog ở những nơi có assertion đếm version. [Thiết kế E.1/E.2](int08e_synchronization_design.md)

## Actual integration và thời gian

Lượt verifier tạo 102 READY records từ RussellMitchell với Toolkit CLI v0.9.0 thật và SQLite tạm. Neo4j 5.26.34 Community chạy trong container riêng, dùng Graph Schema INT.08D và empty policy snapshot được pin. Hai bản ghi đến muộn là arrivals tổng hợp ở ranh giới lưu trữ, dùng nguyên normalized bytes đã qua Toolkit, có event/processing identity riêng. Chúng phục vụ kiểm membership và giữ dataset gốc nguyên vẹn.

| Lượt | Chọn | PROJECTED | Domain nodes | Relationships | Current state rows |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Initial | 102 | 102 | 308 | 208 | 102 |
| No change | 0 | 0 | 308 | 208 | 102 |
| Late arrival | 1 | 1 | 311 | 210 | 103 |
| Job sau nhận record commit sau khi tạo job trước | 1 | 1 | 314 | 212 | 104 |

Có thêm **1 `GraphSyncTarget` node** quản trị. Verifier so 102 fingerprint từ SQLite với actual graph, đọc lại provenance đến cùng raw bytes, và kiểm không phát sinh canonical Entity trên workload hiện có. Lượt no-change có **0 lần gọi projection**. Lượt late arrival chỉ chiếu đúng event mới có event time cũ hơn phần cuối baseline. Bản ghi commit sau khi tạo job không xuất hiện sớm. Snapshot các bảng normalization/raw giữ nguyên ngoài hai test arrivals tường minh.

Lượt verifier riêng đo tạo job đầu **0,2374 s**, update đầu **16,7743 s** với **6,08 records/s**, lượt rỗng **0,0945 s** và hai incremental updates **0,3679 s**. Thời gian update gồm prepare, SQLite intent, Neo4j và acknowledgement. Không tính thời gian khởi động container hoặc chuẩn bị normalized dataset.

## Kiểm thử

| Kiểm tra | Kết quả |
| --- | --- |
| SQLite và state transitions | PASS. Upgrade từ 0004, lỗi khi insert membership rollback cả job, constraints, scope/eligibility, job rỗng, exclude projection đã xác nhận và skips cùng compatibility. Giữ failed jobs và tiếp tục đúng job sau graceful shutdown. |
| Single writer và target binding | PASS. Hai tiến trình Python thử cùng kernel lock. Lượt regression với Neo4j thật còn kiểm CLI thứ hai trỏ cùng physical database nhưng dùng SQLite path và environment khác. Bản sao SQLite hoặc marker bị mất không được nhận làm owner. |
| Durable intent | PASS. Verifier Neo4j thật đọc intent đã commit trước mỗi apply. Fault injection mô phỏng mất Neo4j acknowledgement, fingerprint trả về sai, lỗi SQLite trước/sau commit và khi không thể ghi trạng thái lỗi. Intent và projection state đã xác nhận được bảo toàn. |
| Policy pin | PASS. Không đổi snapshot đang chạy khi có snapshot khác. Artifact sai hash chặn job. |
| Targeted regression | 92 PASS. Bộ gồm synchronization, Normalization Worker, Source Registry và Raw Persistence. |
| Integration verifier | PASS trên Toolkit thật, SQLite tạm và Neo4j 5.26.34 Community. |
| Full backend regression | Một lượt với các integration tests bật. 1.301 PASS, 786 subtest PASS, 1 FAIL trong 285,33 giây. Ca `test_rp02_upgrade_registry_without_changes` đã nạp assertion cũ lúc collect, chỉ mong đợi ba migration sau 0001. Đã cập nhật để kiểm cả 0005 và ca này PASS khi chạy lại. Full suite không chạy lần thứ hai. Một cảnh báo deprecation từ Starlette TestClient. |
| Ruff | PASS cho `check backend scripts` và `format --check` trên các file Python liên quan. |

## Cách chạy CLI và verifier

Áp dụng migration bằng `scripts/migrate-sqlite.py` với path xác nhận và backup theo contract hiện có. Khởi tạo Graph Schema bằng `scripts/init-graph-schema.py --apply --database neo4j`. Đặt credentials Neo4j qua Settings. Chuẩn bị policy bundle đã duyệt theo content-addressed layout của INT.08D và lấy manifest SHA-256 từ nguồn phê duyệt. Giữ thư mục artifacts ngoài Git.

```powershell
# Dùng --initialize-target đúng một lần cho target Neo4j trống.
backend\.venv\Scripts\python.exe -B scripts/update-knowledge-graph.py --sqlite $syncDb create --database neo4j --artifacts $retained --approved-artifacts $approvedBundle --approved-sha256 $approvedSha --target-id $targetId --environment-id $environmentId --initialize-target
backend\.venv\Scripts\python.exe -B scripts/update-knowledge-graph.py --sqlite $syncDb run --database neo4j --artifacts $retained --job-id $jobId
backend\.venv\Scripts\python.exe -B scripts/update-knowledge-graph.py --sqlite $syncDb status --job-id $jobId --items
```

`create` trả `job.job_id` cùng membership count. Các job tiếp theo dùng cùng target ID và bỏ `--initialize-target`. Dùng `--source-id` để giới hạn nguồn. `run` chỉ xử lý membership của một job đã tạo. CLI báo code 130 nếu dừng mềm giữa job, 1 với job blocked hoặc hoàn tất có lỗi. `status --items` cho phép xem intent mà không kết nối Neo4j.

```powershell
$env:SOC_TEST_GRAPH_SCHEMA_NEO4J = '1'
$env:SOC_TEST_RUSSELL_SAMPLE = 'D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl'
$env:SOC_TEST_RUSSELL_ARCHIVE = 'D:\CDM5\russellmitchell_no-pcaps.zip'
backend\.venv\Scripts\python.exe -B -m pytest -q -s backend/tests/test_graph_synchronization.py::test_real_incremental_graph_sync
```

Verifier dùng image `neo4j:5.26.34` có sẵn và chỉ thao tác tài nguyên tạm của test. E.2 nhận contract để đối chiếu intent với graph, chuyển trạng thái có kiểm soát và lập lịch retry. E.1 yêu cầu một writer trên cùng máy, dùng marker còn nguyên vẹn. Không có recovery tự động cho graph restore, mất marker hoặc commit chưa xác định. Không chạy Kafka, Gateway hoặc Simulator trong verifier.
