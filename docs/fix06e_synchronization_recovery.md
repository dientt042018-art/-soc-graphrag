# FIX.06E — Synchronization & Recovery (bounded DS.02 replay)

## 1. Phạm vi, trạng thái và quyết định

Tiếp nối FIX.06D đã nghiệm thu Neo4j 5.26.34 Community thật: 266 Event, 66 Entity OBSERVED_LABEL, 437 cạnh, 24 fallback, 9 Event cô lập, 31 thành phần liên thông, 54 shared Entity, 4 multi-producer Entity; 3294 pair outcomes khớp. Không coi container D đã dọn là database chính hiện có.

Đây là implementation đồng bộ tăng dần **có giới hạn**, dùng DS.02 development và scope đã kiểm chứng. Không kích hoạt worker production, không dùng research 730.082 record. Không thay đổi schema, mapping, resolution, D snapshot writer, normalized DB, migration, sync v1, Kafka. Không ghi ACK vào graph_projection_state/graph_sync_job_items của v1.

Đối chiếu source archive INT.08: migration 0005/0006 có graph_sync_jobs, graph_sync_job_items, graph_projection_state; synchronization/service.py dùng ProjectionArtifacts, target marker GraphSyncTarget, compatibility_pin v1, expected/desired fingerprint, durable retry, ACK/reconcile, job ownership. Không dùng trực tiếp các bảng/contract này cho v2.1 vì chúng pin schema 1.0.0, projection 1.2.0, identity 1 và artifact policy khác. Tái sử dụng `infrastructure/file_lock.py::exclusive_file_lock`, các hàm kiểm target/catalog, validator, snapshot, canonical fingerprint, `UNWIND/MERGE` và exact readback của D. Journal SQLite riêng, một operator sở hữu một target độc quyền. Đây là quyết định triển khai giới hạn, chưa phải migration từ sync v1. Mọi source A-D giữ nguyên byte.

## 2. File mới

- `backend/src/soc_graphrag/modules/knowledge_graph/synchronization_v21.py`: ReplaySynchronization, durable journal, submit/resume/status, delta, synchronize_reader.
- `backend/tests/test_fix06e_sync_v21.py`: 21 test mới (SQLite journal thật, Neo4j driver double, synthetic handoff; dùng A-D thực tế).
- `scripts/fix06e_sync_verification.py`: verifier live trên 266 ScopedGraphHandoffItem thật, dùng collect/read của D và correlation view của B, thống kê C, quy tắc R.4.
- `docs/fix06e_synchronization_recovery.md`: tài liệu này.

## 3. Durable journal và trạng thái

Tạo file SQLite riêng bằng explicit initialize=True, chỉ khi target DDL hợp lệ và graph trống. Không dùng đường dẫn main DB hoặc normalized DB. Chọn một file journal mới nằm trong thư mục temp của harness. Giữ file và file lock khi restart; không đổi đường dẫn, không copy vào target khác; journal chứa dữ liệu graph nhạy cảm, không chia sẻ công khai. Nếu crash khi tạo file trước khi schema journal commit: fail closed; chỉ sau khi xác minh target trống mới tạo journal mới. SQLite `synchronous=FULL`, mỗi intent và ACK commit riêng, không giữ SQLite transaction mở qua Neo4j. Lock file kernel dùng chung với infrastructure v1, nhưng lock key theo **đường dẫn journal**, không phải khóa global theo database ID của INT.08. Phải bảo đảm một journal duy nhất, một writer/operator độc quyền; không chạy D, v1, external writers hay nhiều runner đồng thời trên target. Không bảo vệ multi-host hay hai journal khác nhau.

`state`: pin và snapshot canonical cuối đã ACK, kèm digest. `intents`: UUID intent, before/after snapshot JSON + SHA256, attempts, PENDING/ACKED, last_error. Unique partial index chỉ cho một PENDING. Không lưu password. Pin database ID/name, env, provenance, journal path, sync/projection/schema/identity/relationship version, policy, compiled OCSF SHA, graph mapping configs/digests, module hashes A-D và E. Scope evidence/lineage gắn trong D fingerprint. Hash kiểm toàn vẹn không phải chữ ký; chỉ dùng journal tin cậy, quyền filesystem phù hợp. Không dùng snapshot JSON tùy ý từ bên ngoài làm input.

`submit(items)` nhận 1..50 checked handoff từ ReplayScopeReader, chạy builder D; lưu before/after intent trước khi sửa graph. `resume()` tăng attempts và commit trước khi gọi Neo4j. Target + catalog kiểm lại trong transaction. Trạng thái Neo4j:
- Khớp after: ACK_RECOVERED, không gọi delta writer.
- Khớp before: ghi delta, readback chính xác trong transaction, commit.
- Khác cả hai: SyncConflict, không ghi và không ACK. Schema/target mismatch cũng fail closed.
- Sau commit, readback transaction khác; chỉ khi khớp after mới cập nhật state và ACK intent trong một SQLite transaction. Mất response, readback lỗi hoặc ACK lỗi giữ PENDING. `resume()` lại sau restart đọc journal, không phải dựng lại intent từ registry hiện tại. Sau 5 lần gọi resume có attempt budget, không ghi thêm nếu graph vẫn before; vẫn được readback-only ACK nếu graph đã after. Đây là 5 lần attempt ở service, không phải giới hạn số retry nội bộ của Neo4j driver; cấu hình max_transaction_retry_time riêng nếu cần. Không có sleep/backoff scheduler, không tự xóa pending, không tự reset budget. Lỗi conflict/target/pin cần operator xem xét, không chạy retry mù.

Delta ghi Event mới, Entity mới, cạnh của Event mới. Replay exact không ghi Neo4j. `replace_existing=True` là đường reprojection hẹp: chỉ khi before khớp journal chính xác, record_id có cùng source, env, raw reference pins, payload digest, lineage và provenance. Nếu có sự khác biệt hợp lệ, xóa cạnh đi thuộc Event thay thế, ghi lại và chỉ xóa Entity orphan thuộc before nếu không còn cạnh (không dùng DETACH DELETE). Không xóa shared Entity còn dùng. Với builder/policy pin hiện tại, đầu vào bất biến tái tạo cùng output; đây không phải migration tự động sang policy khác, không cho sửa normalized payload cùng Event ID, không chữa graph drift bằng ghi đè. Test stale-edge dùng controlled fixture of prior acknowledged shape, chưa phải reproject phiên bản mới trên DS.02 thật. Thay đổi pin cần quy trình migration/rebuild riêng. Không xóa Event vì vắng trong lô hoặc trang đọc.

`MAX_EVENTS=266`, `MAX_BATCH=50`. Journal giữ whole before/after để kiểm exact graph trước/sau, chỉ ghi delta vào Neo4j nhưng đọc toàn graph mỗi lần. Lịch sử journal tăng dần; chưa benchmark hoặc thiết kế retention. Không áp dụng research dataset hoặc gọi đây là production-scale incremental.

## 4. Cách gọi từ reader thực tế

```python
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.projection_v21 import IsolatedReplayTarget
from soc_graphrag.modules.knowledge_graph.synchronization_v21 import (
    ReplaySynchronization, synchronize_reader,
)

engine = GraphMappingEngine(ROOT / 'resources/graph_mappings',
                            ROOT / 'resources/ocsf/ocsf-1.7.0.compiled.json')
target = IsolatedReplayTarget(database=test_database, database_id=test_database_id,
                              environment_id=str(plan.environment_id),
                              provenance_sha256=plan.provenance_sha256,
                              allow_isolated_replay=True)
# driver connected to separate Neo4j instance; explicit dedicated credentials.
service = ReplaySynchronization(journal_path, driver, engine, target, initialize=True)
result = synchronize_reader(reader, service)
# restart: same journal, target, engine, initialize omitted; resume pending first.
```

`synchronize_reader` chạy một lượt on-demand, recover pending trước, duyệt pagination 50 Event theo cursor; lần chạy sau scan lại từ đầu nên Event đến muộn có UUID trước cursor vẫn được xét. Không có watermark vĩnh viễn gây mất Event. Không coi trang hiện tại là toàn bộ dữ liệu mới. Event đến sau lượt quét được xét lần sau. `submit`/`resume` có thể dùng riêng để kiểm thử từng lô. Chưa đăng ký worker/scheduler, chưa tích hợp tự động vào pipeline sau ingestion.

## 5. Kết quả kiểm thử tại đây

A-D module và compiled OCSF lấy từ gói đã nghiệm thu; SHA-256 chính xác. 21 E + 189 A-D = 210 PASS trên Python 3.13, SQLite thật, driver double. Kiểm restart bằng khởi tạo lại service trên cùng journal, rollback, commit reply loss, readback failure, ACK failure, persisted budget, ACK sau lần cuối, replay, wrong target/catalog, drift, pin, journal digest, late arrival, lock, immutable record, internal stale-edge fixture. Đây không phải hard-kill process, network failure thực hoặc Neo4j integration. Không có Neo4j driver/server hoặc Ruff trong môi trường tạo gói. Chưa chạy full regression hoặc verifier live. Verifier import PASS. Không sửa file hiện có.

## 6. Nghiệm thu Windows (Codex)

1. Kiểm SHA-256 A-D, compiled OCSF và DDL theo report FIX.06D. 4 file mới; không ghi đè harness/verifier cũ đã được Codex cập nhật. Chạy:

```powershell
backend\.venv\Scripts\python.exe -m pytest backend/tests/test_fix06e_sync_v21.py backend/tests/test_fix06d_projection_v21.py backend/tests/test_fix06c_resolution_v21.py backend/tests/test_fix06b_mapping_v21.py backend/tests/test_fix06a_schema_v21.py -q
```

Chạy Ruff ba Python file mới, git diff --check; full pytest đối chiếu baseline FIX.06D (1486 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtests PASS; 122 exact IDs/status). Có 14 ERROR trong test_graph_synchronization.py và test_graph_sync_recovery.py. Archive test source dùng chung fixture `prepared` từ test_normalized_storage.py, nhưng report hiện tại không có traceback; chưa thể kết luận nguyên nhân. Chạy riêng hai file với `--tb=long`, ghi traceback gốc, phân loại setup/fixture outdated vs production defect; đối chiếu contract validation/migration 0010. Không xóa test/xfail để ép PASS; nếu cần sửa baseline, lập danh sách file và đề xuất fix riêng sau khi có source/traceback mới nhất. Không tuyên bố toàn hệ thống sạch lỗi.

2. Tạo Neo4j 5.26.34 Community riêng (container/network/volume/credential/loopback Bolt port riêng), empty graph, DDL v2.1, catalog verifier A PASS. Không dùng target D đã chứa snapshot, không dùng main hoặc v1. Tách target nếu chạy D hook cùng pipeline.

3. Thêm `--sync-output` và `--sync-journal` vào verify-fix05e.py hiện tại, giữ các hook trước; dùng explicit test target như D. Trước khi đóng SQLite tạm, gọi:

```python
from fix06e_sync_verification import verify_sync
result = verify_sync(reader, plan.environment_id, dataset, sync_output,
                     repo_root=ROOT, driver=driver, target=target,
                     journal=sync_journal)
```

Hook `verify_sync` dùng `collect`/`read` từ verifier D; nếu Codex đã sửa signature, điều chỉnh tương thích có ghi diff, không thay logic. Tái sử dụng 266 raw record thật, 17 source/binding, Toolkit v0.9.0, verified scope. Không sửa pipeline để ép đạt. 6 lô 50/50/50/50/50/16, đối chiếu exact snapshot sau từng lô; simulate rollback trước commit bằng wrapper driver thật ném sentinel trong managed tx, simulate mất phản hồi sau commit bằng wrapper ném sentinel sau execute_write, simulate ACK fail bằng before_ack hook; mở lại service, recover theo journal. Kiểm duplicate-free replay đảo thứ tự và reader sweep. 12 replay/initial ACK rows + 6 sweep replay = 18 ACK, 0 pending. Journal integrity PASS. Không coi sentinel như actual power failure hoặc network loss.

4. Final graph exact same snapshot dựng từ cùng 266 handoff, compare ID sets với D/C audit (không bắt buộc fingerprint D lần ingestion khác nếu lineage khác). 266 Event/66 Entity/437 edges, 24 fallback, 9 isolates, 31 components, 54 shared, 4 multi-producer; 3294 parity, EC.01 9/9, EC.02 22/22, EC.03-O 6/6 candidates, strict blocked. Kiểm SQLite normalized rows và v1 sync state không đổi trước/sau; 266 READY/STORED/HANDOFF, replay ALREADY_STORED, warning baseline và integrity/FK. Kiểm target mismatch, journal pin, persistent budget, drift và stale-edge branch; ghi rõ live vs fixture. Nếu có thể, thêm hard-kill tiến trình tại ranh giới commit/ACK bằng subprocess độc lập và xác minh sau restart, không gọi fault injection là hard kill. Báo cáo riêng nếu không chạy được. Chưa đo performance, chưa verify production worker hoặc recovery của ingestion timeout; không sửa timeout bằng nới gate.

5. Đầu ra `docs/fix06e_synchronization_recovery_report.md`, `docs/fix06e_synchronization_recovery_verification.json`, `docs/fix06e_sync_readback_audit.json` (hook output), traceback 14 baseline error. Dọn riêng container/network/volume sau thu bằng chứng. Journal giữ trong thư mục test đến khi thu evidence, không upload raw/properties nhạy cảm nếu không cần. Không đụng main DB, không commit, không kích hoạt worker hoặc chuyển FIX.06F trước review.
