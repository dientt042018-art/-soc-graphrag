# INT.08E.2 – Recovery & Controlled Re-projection Acceptance

| Nghiệm thu | Kết luận |
| --- | --- |
| Recovery Acceptance | **PASS.** Resume đúng job với durable intent đã pin. Các tiến trình kiểm thử dừng trước Neo4j write và sau Neo4j commit. |
| Retry Acceptance | **PASS.** Retry deadlines và ngân sách giữ qua restart. ACK retry xác minh graph read-only, sau đó ghi SQLite. Commit chưa xác định vẫn bị chặn khi hết retry. |
| Controlled Re-projection Acceptance | **PASS.** Membership cố định, CAS expected fingerprint ở Neo4j và SQLite, đổi canonical target, clear verified scope, rollback và stale conflict. |
| Target Safety Acceptance | **PASS.** Một writer cục bộ, kiểm ownership/generation, giữ reservation cho job blocked và phát hiện drift qua audit read-only. |
| INT.08E Overall Acceptance | **PASS.** Incremental update, recovery, retry, re-projection và target verification đạt contract P0. |
| Real-world Cross-source Linkage | **BLOCKED.** Mẫu dữ liệu và evidence thực tế giữ mức nghiệm thu INT.08C.2. Cần workload thực có địa chỉ chung và policy có căn cứ trước INT.08F. [INT.08C.2](int08c2_entity_resolution_report.md) |

## Implementation

- Migration `0006_graph_sync_recovery.sql` nâng cấp đúng ba bảng synchronization. Giữ job/item IDs, foreign keys, state đã xác nhận và intent V5. Bổ sung `job_type`, explicit initialization intent, retry phase/deadline/budget và outcome `REPLACED`. SQLite migration chạy atomically qua infrastructure hiện có.
- `synchronization/{models,repository,service,target}.py` xử lý reservation, resume, CAS state và target verification. `projection/repository.py` tái sử dụng `_read_current` để kiểm graph shape, fingerprint và immutable lineage, gồm read-only verification cho ACK. `worker/graph_sync_worker.py` và `scripts/update-knowledge-graph.py` thêm entrypoints và giữ luồng `create`, `run`, `status`.
- Thêm `test_graph_sync_recovery.py`; cập nhật assertions của synchronization, migration và các verifier dùng catalog mới. Thiết kế, README và roadmap ghi nhận contract E.2. [Thiết kế đồng bộ](int08e_synchronization_design.md)

## Recovery, retry và CAS

Sau khi lấy cùng target writer lock và kiểm ownership thế hệ graph, `resume` nạp đúng manifest digest, `as_of` và compatibility pins. Nó đọc lại event, prepare lại cùng unit và so desired fingerprint bền vững. Item `PROJECTING` chưa có fingerprint được prepare lại. `COMMIT_UNKNOWN` và `PROJECTING` có intent dùng cùng compare-and-set của INT.08D.

| Actual graph | Xử lý |
| --- | --- |
| Current bằng desired, shape và lineage hợp lệ | `UNCHANGED`, xác nhận SQLite. |
| Current bằng expected | Apply đúng unit đã pin. |
| Graph vắng | Incremental có thể `CREATED`. Re-projection thiếu expected graph bị từ chối. |
| Current khác expected và desired | Conflict. Intent còn chưa xác định giữ reservation. |
| Shape, lineage, target hoặc artifact sai | `BLOCKED`. Giữ intent và state đã xác nhận trước đó. |

SQLite acknowledgement đọc cả item và current state. Nếu acknowledgement trước đã commit, kết quả được công nhận khi hai rows khớp. Nếu cần retry sau Neo4j confirmation, phase `ACK` chỉ kiểm graph bằng read-only và ghi SQLite. Item trở thành `PROJECTED` trong cùng SQLite transaction với `INSERT` current state hoặc CAS `UPDATE` theo expected fingerprint. Graph không được gọi lại để ghi chỉ vì SQLite acknowledgement thất bại.

Retry lần lượt sau **2, 4, 8, 16, 32 giây**, theo chính sách nhân đôi với trần 60 giây và 5 retry sau attempt đầu. Các phase `PREPARE`, `APPLY`, `ACK`, `RECONCILE` giữ deadline qua restart. Worker hữu hạn trả trạng thái nếu không còn item đến hạn. `resume` xử lý retry khi due, `retry` yêu cầu chạy lại các items `FAILED` trong cùng job. Hết ngân sách của commit chưa xác định giữ `COMMIT_UNKNOWN` và `BLOCKED`. Sau đó chỉ có thể xác nhận bằng read-only khi tìm thấy desired projection đã commit.

`reproject` chốt scope hoặc event IDs tường minh và lấy expected fingerprints từ `graph_projection_state`. Re-projection chỉ thay resolution và evidence, giữ recorded evidence, normalized lineage và occurrence IDs. `REPLACED` được xác nhận theo cùng expected fingerprint bên SQLite. Nếu Neo4j rollback hoặc rejected stale expectation thì current SQLite state giữ nguyên.

## Target verification và kiểm thử

`verify-target` giữ local lock và đối chiếu marker, ledger và graph thực tế. Báo missing confirmed projection, invalid shape, fingerprint mismatch và untracked graph records. Một desired graph hợp lệ thuộc durable intent hiện hành được tính là pending. Job bị gián đoạn khi khởi tạo chỉ được hoàn tất với explicit initialization intent và target trống hoặc đã có đúng marker, trước mọi hoạt động projection. Cơ chế này không nhận lại một graph đã hoạt động bị mất marker. Job bootstrap V5 thiếu cờ explicit intent cần được đối chiếu tường minh.

| Kiểm tra | Kết quả |
| --- | --- |
| Targeted tests | **88 PASS.** Gồm migration 0005→0006 với current state và intent cũ, retry qua restart, SQLite acknowledgement, target binding, lỗi policy và assertions persistence. |
| Crash và CAS integration | **PASS** với SQLite và Neo4j Community tạm. Bốn tiến trình dừng tại ranh giới trước write hoặc sau commit của incremental và re-projection. Resume trả `CREATED`, `REPLACED` hoặc `UNCHANGED` phù hợp với actual graph. |
| Re-projection và rollback | **PASS.** Đổi canonical target, `RESOLVED` → `UNRESOLVED`, cùng stable ref ID. Stale expectation bị từ chối. Neo4j rollback sau fault injection giữ graph và SQLite current state trước đó. |
| Target audit | **PASS.** Phát hiện marker mismatch, missing projection, stale fingerprint, corruption và record ngoài ledger. Intent khớp graph sau crash được nhận đúng là pending. |
| Full backend regression | **1.309 PASS, 786 subtest PASS, 0 FAIL, 0 SKIP** trong 271,72 giây. Lượt cuối bật Neo4j tạm và RussellMitchell. Ca nâng cấp lịch sử migration từng lỗi ở E.1 đã PASS trong lượt full này. Có một cảnh báo deprecation hiện có từ Starlette TestClient. |
| Ruff | `check backend scripts` và `format --check` trên phạm vi Python liên quan đều PASS. |

Fixture recovery nhỏ dùng normalized input tổng hợp với Toolkit mock, lưu SQLite thật. Neo4j integration dùng image `neo4j:5.26.34` và driver thật. Các lỗi SQLite acknowledgement/retry được mô phỏng có chủ đích. Verifier E.1 trong full regression tiếp tục dùng Toolkit thật với RussellMitchell. Kafka, Gateway, Simulator và graph vận hành nằm ngoài lượt kiểm thử.

## CLI

Áp dụng migration 0006 bằng `migrate-sqlite.py` và giữ cùng SQLite ownership, Neo4j target và thư mục artifacts đã retain. `reproject` chỉ tạo job. Dùng `run` với job ID trả về. `--event-id` có thể lặp để giới hạn membership. Bỏ flag này khi cần chọn mọi record đã chiếu trong scope chỉ định.

```powershell
backend\.venv\Scripts\python.exe -B scripts/update-knowledge-graph.py --sqlite $syncDb resume --database neo4j --artifacts $retained --job-id $jobId
backend\.venv\Scripts\python.exe -B scripts/update-knowledge-graph.py --sqlite $syncDb retry --database neo4j --artifacts $retained --job-id $jobId
backend\.venv\Scripts\python.exe -B scripts/update-knowledge-graph.py --sqlite $syncDb reproject --database neo4j --artifacts $retained --target-id $targetId --environment-id $environmentId --approved-sha256 $approvedSha --event-id $eventId
backend\.venv\Scripts\python.exe -B scripts/update-knowledge-graph.py --sqlite $syncDb verify-target --database neo4j --artifacts $retained --target-id $targetId
backend\.venv\Scripts\python.exe -B scripts/update-knowledge-graph.py --sqlite $syncDb status --job-id $jobId --items
```

Giới hạn P0 là một writer trên cùng máy và retry theo yêu cầu qua job hữu hạn. Audit target được chạy tường minh. Restore/rebuild graph, distributed coordination, lịch sử resolution đầy đủ và artifact retention lifecycle thuộc các phạm vi khác.
