# INT.08D – Graph Projection Acceptance

| Nghiệm thu | Kết luận |
| --- | --- |
| Graph Projection | **PASS.** Neo4j 5.26.34 Community đã ghi rồi replay toàn bộ handoff RussellMitchell. Kiểm tra transaction, conflict, rollback và controlled replacement trên graph tổng hợp cô lập cũng đạt. |
| Synthetic Cross-source Graph | **PASS.** Flow Endpoint và Inventory Address gặp nhau tại cùng canonical IPAddress khi có policy scope hợp lệ. Scope khác và environment khác cho các đích riêng. |
| Real-world Cross-source Linkage | **BLOCKED.** Hai nguồn READY trong mẫu có 0 IP overlap và thiếu verified scope/issuer evidence. Trước INT.08F cần workload thật có địa chỉ chung và policy được phê duyệt, với bằng chứng phủ vantage, role và observation time. [INT.08C.2](int08c2_entity_resolution_report.md) |

## Contract và semantics

`GraphProjectionService.project(handoff, snapshot, read_raw, *, expected_current_fingerprint=None)` chiếu một record. Caller truyền `RawReader.get_raw_record` từ transaction đọc SQLite và dùng driver Neo4j hiện có. Service chạy extraction một lần, chuẩn bị raw evidence đã kiểm digest và chạy resolution nội bộ. Public `build_projection(...)` có verified context và đối chiếu kết quả với resolver trước khi dựng graph. Builder thuần Python. Repository kiểm shape và snapshot trước Neo4j. Mỗi `ProjectionUnit` giữ metadata record, environment/source, payload/lineage digest, profile, resolver, policy snapshot, diagnostics, nodes, relationships và fingerprint. `ProjectionResult` trả `CREATED`, `UNCHANGED`, `REPLACED` sau khi driver xác nhận transaction, hoặc `SKIPPED` kèm lý do. Contract, integrity, conflict, storage failure và commit outcome unknown có exception riêng.

- Flow dùng `NormalizedRecord:Event` với `/time`, `/start_time`, `/end_time`, `/connection_info/protocol_num`, `/cumulative_traffic/bytes` và `/cumulative_traffic/packets` khi có. Inventory dùng `NormalizedRecord` và một Observation trỏ Device subject. `inventory_address` giữ occurrence tại `/device/ip`. `status_id` chỉ được giữ khi có trong payload. Phiên bản này để `ingested_at` vắng và tra receipt time tại raw storage khi cần.
- Mọi candidate có một EntityRef. `RESOLVED` có canonical typed target. Endpoint còn có đúng một `HAS_ADDRESS` tới companion IPAddress. Số port `0` được giữ khi đủ tuple. IPAddress ref giữ IP, protocol khi có và bỏ port dư. Observed OCSF scope vẫn tra từ normalized payload. Verified scope chỉ lấy từ resolution. Inventory fields dùng trên Observation. Các Entity chia sẻ giữ thuộc tính hiện hành của chúng.
- `PARTIAL` có candidates hợp lệ được ghi như một transaction đầy đủ của phần hợp lệ, kèm diagnostics. `PARTIAL` rỗng và `UNSUPPORTED_PROFILE` trả `SKIPPED`. Invalid handoff và lineage lỗi trả exception. Record `EXTRACTED` với toàn bộ refs `UNRESOLVED` vẫn được ghi.

Graph DDL giữ `1.0.0`, identity version giữ `1`, projection contract lên `1.2.0` để bổ sung fields provenance và fingerprint. Extraction profiles vẫn `1.1.0`, resolver `1.0.0`. Nội dung fingerprint dùng JSON canonical version 1 với sorted stable node/edge IDs, sorted labels và keys. UTC datetime encode đến millisecond bằng type tag. Ordered raw pins giữ ordinal. Evidence JSON và diagnostics dùng thứ tự xác định. Timestamp runtime và Neo4j internal IDs nằm ngoài hash. Mutable `Entity.display_name` được giữ ngoài hash của từng record. [Graph Schema v1](graph_schema_v1.md)

## Transaction, replay và thay resolution

Repository dùng `session.execute_write` cho đúng một normalized record. Các query bind parameters, dùng vocabulary cố định và `MERGE` theo base label cùng stable ID. Kiểm supplementary labels, graph shape, recorded lineage và actual fingerprint trong transaction. Replay với fingerprint khớp vẫn đọc node/cạnh thực tế. Existing graph bị mất cạnh, sửa property, sai label, occurrence hoặc canonical identity sẽ bị từ chối. Relationship trùng ID với endpoints sai bị từ chối. Sharing và sửa record evidence được kiểm riêng.

Caller yêu cầu re-projection bằng expected fingerprint. Repository kiểm expected và current trong transaction. Khi resolution đổi, repository thay edge giữ nguyên `rel_id`, cập nhật scope/status/diagnostics/evidence và fingerprint cùng commit. Nếu desired đã commit và graph hiện hành tương đương, retry trả `UNCHANGED`. Request cũ gặp state khác expected lẫn desired sẽ conflict. `CommitOutcomeUnknown` yêu cầu reconcile bằng cùng desired và expected. Kiểm thử mô phỏng mất xác nhận sau commit thật tại ranh giới client. Neo4j driver có thể chạy lại transaction callback. Callback không ghi file hoặc cập nhật SQLite. [Neo4j managed transactions](https://neo4j.com/docs/python-manual/current/transactions/) · [Neo4j `IncompleteCommit`](https://neo4j.com/docs/api/python-driver/current/api.html#neo4j.exceptions.IncompleteCommit)

## Evidence có thể truy xuất

`ProjectionArtifacts.retain_snapshot(...)` kiểm approved manifest SHA-256 độc lập do caller cung cấp. Helper lưu policy, registry pins và evidence bytes theo digest vào thư mục quản trị, rồi công bố manifest sau cùng. Publish dùng thao tác tạo file đích có sẵn được bảo vệ khỏi ghi đè. Với mỗi write, repository đọc và kiểm lại snapshot cùng evidence references trước transaction. Thiếu file, sai bytes hoặc locator không thuộc entry đã pin làm lượt projection thất bại trước khi ghi graph. Caller giữ root ngoài Git, chẳng hạn `data/graph-evidence/`, và giữ bản pin đã phê duyệt trong trust boundary.

Record graph giữ SQLite record ID, payload digest và ordered raw lineage pins. INT.08D đã đối chiếu vòng `graph record → normalized handoff → raw locator → raw bytes`. `RESOLVED_TO.evidence_refs` chứa canonical JSON v1 cho policy pin, artifact pin, locator, approval, normalized field và ordinal raw reference. Mỗi entry của `EntityRef.resolution_evidence` dùng cùng format, gồm competing target ID khi có. Cấp field-level chỉ xác nhận các locators và artifacts mà contract trao. Field/rule lineage ngoài các refs đã ghi tiếp tục tra qua storage và policy. Graph không giữ full payload hoặc raw bytes.

## Kết quả kiểm chứng

| Nhóm | Kết quả |
| --- | --- |
| GP.01 Builder | PASS. Bộ `test_graph_projection.py` có 7 test PASS, gồm Flow/Inventory labels, ID, port `0`, expected node shape, structural dedupe và fingerprint. |
| GP.02 Provenance | PASS. Round-trip đến SQLite raw bytes và policy artifact/locator, bao gồm competing và incomplete evidence. Ca file thiếu và digest sai đều bị chặn. |
| GP.03 Replay | PASS. Neo4j thật giữ nguyên graph khi replay, dùng chung canonical IPAddress. Tamper với fingerprint cũ bị từ chối. |
| GP.04 Conflict | PASS. Payload/lineage khác, ref sai occurrence, canonical key bị sửa, rel ID sai endpoints, cross-environment edge, label lạ, projection mismatch và stale request. |
| GP.05 Atomicity | PASS. Unique constraint failure được kích hoạt trong transaction sau writes. Create và replacement đều rollback. Snapshot graph trước lỗi giữ nguyên, gồm shared Entities. Mô phỏng mất acknowledgement sau commit thật và retry trả `UNCHANGED`. |
| GP.06 Controlled replacement | PASS. Thử `UNRESOLVED → RESOLVED`, `AMBIGUOUS → RESOLVED`, `RESOLVED → UNRESOLVED/AMBIGUOUS`, đổi target A→B và cập nhật evidence cùng target. |
| GP.07 Partial | PASS. Một role bị thiếu, partial rỗng, unsupported, invalid handoff và raw integrity failure. |
| GP.08 Synthetic | PASS trên Neo4j thật, với cùng IP và scope, scope khác, environment khác và Device subject còn `UNRESOLVED`. |
| GP.09 RussellMitchell | PASS trên Toolkit v0.9.0 và Neo4j 5.26.34 Community, database mới được khởi tạo bằng `init-graph-schema.py --apply`. |
| Full backend | 1.292 test PASS, 786 subtest PASS, 0 FAIL, 0 SKIP trong 244,95 giây. Có một cảnh báo deprecation từ Starlette TestClient. Đã bật fixture RussellMitchell và Neo4j tạm. Hai ca integration projection riêng đã PASS trong 129,72 giây. |
| Ruff | `check backend scripts` và `format --check` trên các file Python liên quan đều PASS. |

### Oracle RussellMitchell đo trên graph thực tế

| Hạng mục | Actual |
| --- | ---: |
| NormalizedRecord | 102 |
| Event label / Inventory records | 100 / 2 |
| EntityRef / Observation / canonical Entity | 204 / 2 / 0 |
| Physical nodes | **308** |
| HAS_PARTICIPANT / HAS_OBSERVATION / REFERS_TO | 204 / 2 / 2 |
| RESOLVED_TO / HAS_ADDRESS | 0 / 0 |
| Relationships | **208** |
| UNRESOLVED refs / connected components | 204 / 102 |
| CREATED lượt đầu / UNCHANGED lượt hai | 102 / 102 |

`Event` là supplementary label. Hai inventory address occurrences và hai Observation đều có mặt. Handoff loại 29 HOLD và 6 FAILED. Snapshot vật lý của Neo4j và fingerprint giữ nguyên ở lượt hai. SQLite logical dump giữ nguyên. Lượt thật không thu evidence policy mới và không thực hiện Kafka, Gateway hoặc Simulator. Neo4j integration khởi tạo và dọn container đúng owner label của fixture. SQLite dữ liệu thật và retained evaluation artifacts nằm trong thư mục tạm của verifier.

## File và cách chạy

- Thêm `modules/knowledge_graph/projection/{__init__,models,builder,artifacts,repository,service}.py`, `test_graph_projection.py`, `test_graph_projection_integration.py` và `scripts/verify-graph-projection.py`.
- Cập nhật schema validators, điểm gọi resolver nội bộ giữ nguyên policy hiện hành, fixture Neo4j dùng lại, Graph Schema, roadmap và README. Infrastructure Neo4j driver và DDL hiện có được tái sử dụng.

```powershell
backend\.venv\Scripts\python.exe -B scripts/verify-graph-projection.py --allow-draft --sample "D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl" --archive "D:\CDM5\russellmitchell_no-pcaps.zip"
```

Verifier yêu cầu image `neo4j:5.26.34` có sẵn, Docker với loopback và Toolkit đã pin. Script dùng pytest fixture tạo graph tạm, tách khỏi Settings kết nối graph vận hành.

## Bàn giao INT.08E

Caller duy trì **một writer cho mỗi Neo4j database**, policy snapshot đã phê duyệt và artifact retention theo digest. INT.08E sẽ quản lý job, trạng thái đồng bộ bên SQLite, retry và durable recovery. Read-after-write trong projection phục vụ kiểm shape của từng record, chưa là kiểm audit toàn graph hoặc benchmark cho dữ liệu lớn. Canonical Entities và `HAS_ADDRESS` có thể còn khi mất ref hiện hành. Query cần đi qua refs và resolution đang hiệu lực. Lịch sử resolution, garbage collection, schema migrations và workload linkage thực tiếp tục nằm ngoài INT.08D.
