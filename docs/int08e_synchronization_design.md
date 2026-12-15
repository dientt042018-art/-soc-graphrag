# INT.08E – Thiết kế đồng bộ Knowledge Graph

## Trạng thái và membership

INT.08E cập nhật theo yêu cầu. Mỗi job gắn với một Neo4j target và một environment, có thể giới hạn theo source hoặc các event được duyệt cho re-projection. Migration `0005_graph_synchronization` tạo ba bảng `STRICT`. Migration `0006_graph_sync_recovery` mở rộng đúng ba bảng để giữ recovery metadata và outcome `REPLACED`, bên trong transaction migration hiện có.

| Bảng | Grain và dữ liệu |
| --- | --- |
| `graph_sync_jobs` | Một job có binding target, scope, type `INCREMENTAL` hoặc `REPROJECT`, policy SHA-256 và `as_of`, compatibility pin, trạng thái, timestamps và cờ initialization intent. Hai partial unique indexes giữ reservation cho `QUEUED`, `RUNNING`, `INTERRUPTED`. Transaction guard giữ cả reservation của `BLOCKED` và unresolved intents. |
| `graph_sync_job_items` | Một row mỗi `(job_id,event_id)`, FK tới normalized event. Giữ cumulative attempts, retry budget, retry phase và deadline, expected/desired fingerprint, outcome, skip reason và error code. |
| `graph_projection_state` | Trạng thái đã xác nhận theo `(target_id,event_id)`. Giữ fingerprint, policy/compatibility pins, job đã xác nhận và thời điểm ghi SQLite. Incremental dùng `INSERT`. Re-projection cập nhật có điều kiện theo expected fingerprint. |

`BEGIN IMMEDIATE` ghi job và `INSERT … SELECT` membership trong cùng transaction. Incremental chọn record `graph_eligible=1` đúng scope và chưa có current projection trên target. `FAILED` chỉ chạy lại theo yêu cầu tường minh trên chính job. `SKIPPED` giữ reason và được loại khi compatibility pin giống nhau. Re-projection chọn các records scope đúng đã có current projection, đồng thời pin expected fingerprint từ state. Thứ tự `event_id` phục vụ claim trong tập cố định. Late-arriving event và event commit sau khi chốt membership đều được xét ở incremental job kế tiếp.

Worker claim `PENDING` và retry đã đến hạn trong chính job. Dừng mềm chờ item đang xử lý kết thúc. `resume` giữ nguyên job ID, membership, policy và versions. Với `PROJECTING` chưa có desired fingerprint, worker prepare lại. Với intent đã có, worker dựng lại cùng unit và kiểm desired fingerprint trước khi tiếp tục. Một job `BLOCKED` giữ target, kể cả khi mọi item còn `PENDING` do thiếu artifact.

## Target ownership và một writer

Caller dùng driver và Graph Schema đã khởi tạo ở INT.08D. Neo4j `db.info()` cung cấp database ID và name. Writer tra database ID trước khi lấy khóa kernel và kiểm lại sau khi lấy khóa. Các tiến trình trỏ cùng database dùng chung lock file, kể cả khi dùng đường dẫn SQLite, URL hoặc environment scope khác nhau. Windows dùng thư mục Common Application Data của hệ điều hành, dưới `SOCGraphRAG/locks`. POSIX dùng `/var/lock/soc-graphrag`. Các tài khoản chạy job cần quyền mở cùng thư mục/file. Lock file được giữ tại chỗ. Đóng process hoặc handle giải phóng kernel lock. [Neo4j `db.info`](https://neo4j.com/docs/operations-manual/current/procedures/built-in-procedures/#procedure_db_info)

Lần đầu cần `create --initialize-target` cho graph trống và target ID UUIDv4 đã chọn tường minh. SQLite cam kết job, membership và explicit initialization intent trước khi tạo node `:GraphSyncTarget` với marker version, database ID/name, target ID, generation UUID, owner UUID và SHA-256 của đường dẫn SQLite đã resolve. `resume` hoàn tất initialization nếu SQLite chưa ghi nhận hoạt động graph và target trống hoặc chỉ có marker đúng binding. Worker kiểm marker bên trong Neo4j transaction trước mỗi apply. Binding đã hoạt động nhưng mất marker bị chặn. V5 không có cờ explicit initialization intent nên migration không suy đoán cờ này cho job cũ.

Single-writer có hiệu lực trên cùng máy và với các writer sử dụng contract này. Failover, restore graph giữ nguyên marker, thay graph generation, triển khai đa máy và writer ngoài contract cần điều phối riêng. Marker xác nhận ownership và generation, còn từng projection xác nhận graph shape cho record nó ghi. Một lượt không có membership mới không kiểm audit lại graph đã chiếu.

## Durable intent và policy pin

1. Retain approved policy bundle theo digest bằng `ProjectionArtifacts` trước khi tạo job. Khi chạy, nạp đúng snapshot SHA-256 và `as_of` của job. Repository INT.08D đối chiếu evidence bytes trước graph write. Lỗi artifact chặn job, không tự đổi sang policy khác.
2. Claim item trong SQLite transaction ngắn. Đọc đúng event ID qua read-only handoff và xác minh payload, refs. `prepare()` tạo unit hoặc skip. Sau prepare, đóng mọi phiên đọc SQLite. Commit `desired_fingerprint` trước Neo4j write.
3. Reconcile dùng managed transaction INT.08D với guard target. Current bằng desired đã kiểm shape/lineage thì `UNCHANGED`. Current bằng expected thì apply đúng unit. Graph vắng chỉ cho phép `CREATED` với incremental. Stale hoặc missing expected là conflict. Graph corruption giữ intent và chặn target.
4. Acknowledge atomically cập nhật job item và current projection state. Re-projection dùng SQLite `WHERE fingerprint = expected`. Nếu SQLite acknowledgement thất bại, đọc lại cả hai rows. Acknowledgement đã commit và khớp được giữ nguyên. Khi cần retry đúng bước ACK, xác minh graph qua read-only rồi cập nhật SQLite. Không giữ SQLite transaction qua Neo4j.
5. Retry phases `PREPARE`, `APPLY`, `ACK`, `RECONCILE` có thời hạn lưu bền vững. Delay bắt đầu 2 giây, nhân đôi, giới hạn 60 giây và tối đa 5 retry. Worker hữu hạn xử lý các item due và trả trạng thái khi không còn item due. Caller dùng `resume` sau deadline. Khi hết retry với kết quả commit chưa xác định, giữ `COMMIT_UNKNOWN` và job `BLOCKED`. Lần resume tiếp theo chỉ đối chiếu read-only với desired để xác nhận commit đã xảy ra, giữ block nếu chưa xác minh được. Nếu SQLite không ghi được lịch, job `RUNNING` và durable intent đã có tiếp tục giữ reservation.

`verify-target` chạy theo yêu cầu, giữ writer lock để đọc SQLite state và Neo4j shape nhất quán với các writer cùng contract. Báo missing confirmed projection, invalid graph shape, fingerprint mismatch và untracked records. Graph đã có desired khớp một durable intent được báo là pending. Kiểm tra không ghi vào hai database. Knowledge Graph chỉ cập nhật khi chạy job tường minh. [Nghiệm thu INT.08E.2](int08e2_recovery_reprojection_report.md)
