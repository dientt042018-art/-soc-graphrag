# INT.10C – Retrieval Execution

`RetrievalExecutor(service, budget=...).execute(plan, query)` nhận `RetrievalPlan`, `QueryResult` đã qua INT.10A và một `EvidenceRetrievalService` gắn với target. Cả QUERY và INVESTIGATION dùng cùng interface. Executor xác minh lại plan bằng `RetrievalPlanner.verify_plan`, đối chiếu environment và target, rồi kiểm tra pin của service xuyên suốt lượt chạy. Mỗi lần gọi chỉ gửi một typed request trong bảy operation của INT.09C.

| Phép truy xuất | Điều kiện thực thi |
| --- | --- |
| `FindEvents`, `AggregateEvents` | Áp bộ lọc Event và quyền nguồn, scope ngay trong request. Aggregate chỉ trả số đếm chính xác từ kết quả đầy đủ của một request. |
| `FindEntities` | Duyệt từng identity scope được phép. Contract hiện tại cần quyền toàn bộ nguồn vì request Entity thiếu bộ lọc nguồn. |
| `ExpandEntity` | Gắn Event filter vào đúng scope của Entity seed đã xác minh. ID literal chỉ dùng khi quyền cho phép toàn bộ scope và nguồn. |
| `GetEvent`, `InspectEvidence` | Detail đầy đủ kiểm tra quyền trên Event và các scope liên kết trước khi gọi. `InspectEvidence` lấy normalized payload và pin tham chiếu raw. Với projection `OBSERVATIONS` trên Event seed đã xác minh, executor có thể gọi `GetEvent` kèm selector `observations` để lấy riêng observation đã phân giải trong đúng identity scope. |
| `CorrelateEvent` | Kiểm tra guard trên seed đã xác minh. Hai đầu phải thuộc cùng scope do quy tắc yêu cầu. Bộ lọc thời gian áp lên seed theo plan. Rule áp điều kiện thời gian của cặp. |

Executor thực thi tuần tự theo thứ tự của plan. Binding chỉ lấy Event hoặc Entity ID từ bước phụ thuộc đã có bằng chứng hợp lệ. `FOR_EACH` giới hạn 50 seed mỗi bước. Giới hạn tối đa là 8 objective, 50 kết quả mỗi trang, 100 tool call và 1.000 Event cho một aggregate. Chuyển trang bằng `next_offset` sau khi kiểm tra metadata. Thành viên xuất hiện lại trên hai trang của cùng luồng khiến bước `PARTIAL`. Execution dùng 0 LLM call.

### Observation trong một identity scope

INT.10A tiếp tục dùng `OBSERVATIONS` và INT.10B tiếp tục dùng `GetEventParameters(projection="OBSERVATIONS")`. INT.09C bổ sung `GetEvent(record_id, observations=ObservationSelection(scope, source_id, projection_fingerprint))`. Selector cần Event seed trong scope đã được xác minh và một scope cụ thể được cấp quyền. `GetEvent(record_id)` giữ request và response chi tiết hiện có.

Đường đọc chọn lọc kiểm tra scope, environment, source và fingerprint trên Event trước khi đọc archive để xác minh lineage. Nó dựng lại projection trong bộ nhớ để đối chiếu ACK, rồi đặt `n.identity_scope=$scope` ngay trong truy vấn Neo4j và chỉ đọc thuộc tính cần thiết của các occurrence đủ điều kiện. Bundle trả Event summary, provenance và observation đã phân giải khớp trong scope. Danh sách Entity và physical relationship của bundle rỗng. Observation fallback thiếu danh tính đã xác minh không được gán scope dựa trên metadata của Event. Khi thiếu evidence, thao tác trả `UNAVAILABLE` hoặc lỗi integrity tùy nguyên nhân.

`COMPLETE` phản ánh phạm vi truy xuất đã yêu cầu. `PARTIAL` giữ bằng chứng đã xác minh và đánh dấu phạm vi chưa kiểm tra hết. `BLOCKED` phản ánh giới hạn quyền, khả năng truy xuất hoặc ngân sách. `FAILED` phản ánh lỗi thực thi hay lỗi integrity. Bước phụ thuộc bị `SKIPPED` nếu upstream không dùng được. Bước độc lập vẫn có thể chạy sau lỗi truy xuất thông thường. Sai target, bằng chứng ngoài quyền hoặc xung đột dữ liệu dừng cả lượt. `EXISTS` chỉ trả `FALSE` khi đã duyệt đầy đủ mà không thấy Event. Một Event hợp lệ đủ để xác nhận `TRUE`. Các trường hợp còn lại dùng `UNKNOWN`.

## Bàn giao INT.10D

`ExecutionResult` (`soc.retrieval-execution.v1`) gồm `steps`, `objectives`, `evidence_set`, `budget` và `diagnostics`. Mỗi objective có `step_id`, trạng thái, các `EvidenceRef` và kết quả `exists` hoặc `exact_count` nếu áp dụng. Mỗi ref trỏ vào một bảng trong `evidence_set` bằng `kind` và `key`. Bước đọc observation chọn lọc có thêm `observation_scope` khi đã xác minh bằng chứng.

Evidence store giữ Event, Entity, physical relationship, observation, computed correlation, aggregate, normalized data và provenance. Entity ID giữ nguyên identity scope. Relationship dùng ID từ graph. Observation dùng Event, role và field path. Field diagnostic thêm mã lý do để giữ các chẩn đoán riêng. Computed correlation dùng rule, seed và matched Event. Mỗi seed có trạng thái `MATCHED`, `UNMATCHED` hoặc `UNCHECKED` cùng cờ `complete`. Aggregate dùng ID của bước và giữ số liệu riêng. Dòng cùng khóa và dữ liệu giống nhau được dùng chung. Xung đột làm từ chối cả bundle trước khi thêm dòng mới.

Provenance giữ fingerprint, mapping reference, payload digest và danh sách raw references theo thứ tự. Normalized bytes được giữ dưới dạng UTF-8 JSON text kèm digest. `session_snapshot=false` và `causal_proof=false` là phần của contract. INT.10D cần dùng trạng thái từng objective và mức bao phủ khi dẫn nguồn hoặc diễn giải bằng chứng.

## Kiểm chứng trên PowerShell

Chạy từ thư mục gốc project bằng môi trường Python hiện có.

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
& $py -B scripts/verify-int10c-retrieval-execution.py
& $py -B scripts/verify-int10c-retrieval-execution.py --runtime `
  --expect-database .\data\metadata\soc-graphrag.sqlite3 `
  --baseline .\docs\kg_int01d_final_graph.json `
  --replay-plan .\resources\source_registry\development-ds02-scopes.json `
  --replay-dataset 'D:\SOC-Datasets\russellmitchell_development'
```

Lượt offline kiểm tra toàn bộ corpus bằng oracle đã duyệt và chạy các ca executor với SQLite tạm và graph double. Lượt runtime đối chiếu baseline và ACK, lấy inventory chỉ đọc trong environment Development, so khớp Event ID, Entity ID, edge ID, tập cặp tương quan và số đếm theo từng objective. Verifier dựng correlation view từ Event đầy đủ do `GraphQueryService.events()` trả về, gồm `observations_json` đã được kiểm tra theo projection. Baseline KG.INT.01D cung cấp danh sách ID và fingerprint để đối chiếu. Kết quả kỳ vọng được tính từ inventory này trước khi so với các cặp do executor trả về. Verifier đọc một raw reference mỗi nguồn để kiểm tra SHA-256, chỉ xuất thống kê. Lượt runtime dùng đúng baseline đã pin và chặn nếu phát hiện drift. Chạy khi target ổn định để dữ liệu nhất quán qua các lần đọc độc lập.
