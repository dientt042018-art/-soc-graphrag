# INT.08A.2 – Graph Schema Implementation & Constraints

**PASS.** Graph Schema v1 đã được hiện thực hóa và kiểm thử trên Neo4j 5.26.34 Community. Phạm vi nghiệm thu gồm contract Python, khóa ổn định, DDL và verification CLI. [Đặc tả Graph Schema v1](graph_schema_v1.md)

## Contract và điều chỉnh

- `GraphNode`, `GraphRelationship`, `validate_node()` và `validate_relationship()` kiểm tra vocabulary P0, properties, canonical IDs, direction, scope, grain và provenance. `validate_projection_unit()` kiểm trùng ID, các endpoints được cung cấp và cardinality của các cạnh địa chỉ/phân giải trong một tập đầu vào khép kín.
- 4001 và 3002 được biểu diễn bằng `NormalizedRecord:Event`. 5001 dùng `NormalizedRecord` cùng observation theo profile. Stable `record_id` dùng UUIDv5 normalized đủ graph eligibility. Contract 3002 cho phép biểu diễn scope auth khi đủ dữ liệu, trong khi nghiệm thu INT.07I giữ OpenSSH ở HOLD.
- Identity utilities dùng SHA-256 trên canonical UTF-8 JSON array. `HAS_PARTICIPANT` khóa theo record, role, object path và occurrence. `HAS_ADDRESS` khóa theo Endpoint. `RESOLVED_TO` khóa theo EntityRef và giữ ID khi target thay đổi. Validator kiểm tuple IP, network scope, namespace, Enum và độ chính xác UTC đến milliseconds.
- Ba version dùng `graph_schema_version=1.0.0`, `projection_version=1.0.0`, `identity_version=1`. OCSF giữ pin 1.7.0 độc lập. `origin_kind` thể hiện nguồn gốc ngữ nghĩa của nhận định/cạnh. SQLite giữ các mapping/schema references và transform revisions cho truy vết.

## Neo4j thực và schema quan sát được

Fixture tạo container riêng từ image `neo4j:5.26.34` đã có sẵn, với Bolt port loopback cấp động và storage của container thử nghiệm. CLI dùng driver **6.4.1** và lifecycle hiện có. `dbms.components()` xác nhận **Neo4j 5.26.34 Community**. Sau khi kiểm thử, fixture dừng container sở hữu và xác nhận Docker đã xóa container.

| Loại | Tên thực tế | Target và properties |
| --- | --- | --- |
| Node uniqueness | `kg_normalized_record_id`, `kg_entity_id`, `kg_entity_ref_id`, `kg_observation_id` | `NormalizedRecord(record_id)`, `Entity(entity_id)`, `EntityRef(ref_id)`, `Observation(observation_id)` |
| Relationship uniqueness | `kg_participant_rel_id`, `kg_address_rel_id`, `kg_observation_rel_id`, `kg_refers_rel_id`, `kg_resolution_rel_id` | `HAS_PARTICIPANT`, `HAS_ADDRESS`, `HAS_OBSERVATION`, `REFERS_TO`, `RESOLVED_TO`, mỗi type trên `rel_id` |
| Independent RANGE | `kg_record_scope_time`, `kg_ref_scope_ip` | `NormalizedRecord(environment_id, record_time)` và `EntityRef(environment_id, ip_value)` |

Cả **9 backing RANGE indexes** và **2 RANGE indexes độc lập** đều ONLINE. Neo4j quản lý lookup indexes mặc định ngoài các definition v1. [Neo4j 5 constraints và backing indexes](https://neo4j.com/docs/cypher-manual/5/constraints/create-constraints/)

| Kịch bản tích hợp | Kết quả |
| --- | --- |
| Check trên DB mới | Báo thiếu schema và giữ nguyên catalog. |
| Trùng tên, sai definition | Báo conflict trước khi gửi DDL. Catalog giữ nguyên. |
| Definition tương đương dưới tên khác | Cypher `IF NOT EXISTS` bỏ qua việc tạo index tên mong muốn. CLI phát hiện index đang chiếm definition và dừng, catalog giữ nguyên. |
| Áp dụng lần đầu và chạy lại | Lần đầu gửi 11 DDL. Lần hai gửi 0. Check-only gửi 0 và catalog khớp trước/sau. |
| Uniqueness với dữ liệu tổng hợp | Neo4j từ chối node cùng ID và hai cạnh cùng type có cùng `rel_id`. Node thiếu ID và cạnh có endpoint ngoài contract có thể tồn tại nếu chỉ dùng DDL Community. Python validators từ chối các shape đó. |

## Kiểm thử và file

| Kiểm tra | Kết quả |
| --- | --- |
| Unit/contract pytest | 28 PASS |
| Neo4j integration riêng | 1 PASS trên container thật |
| Full backend regression có fixture RussellMitchell và Neo4j integration | 1.174 PASS, 786 subtest PASS, 0 FAIL, 0 SKIP. Một cảnh báo deprecation từ Starlette TestClient. |
| Ruff check và format | PASS |

Fixture Python là dữ liệu tổng hợp theo shape Suricata Flow và Ansible Inventory đã đọc ở INT.08A.1. Ca physical schema dùng node/cạnh tổng hợp để kiểm uniqueness trong container riêng. Các phép thử không chạy lại Simulator, Kafka hoặc pipeline INT.07I.

- Tạo `backend/src/soc_graphrag/modules/knowledge_graph/{__init__,schema}.py`.
- Tạo `resources/graph_schema/v1.cypher`, `scripts/init-graph-schema.py` và `backend/tests/test_graph_schema.py`.
- Cập nhật Graph Schema v1, README, roadmap và báo cáo này.

## Khởi tạo và xác minh

Chọn Neo4j URI và credential qua Settings, sau đó chỉ định rõ database. Exit `0` xác nhận đầy đủ schema và indexes ONLINE. Exit `1` báo thiếu schema, conflict, lỗi kết nối hoặc hết thời gian chờ. Exit `2` dành cho đối số CLI sai.

```powershell
uv run --project backend --locked python scripts/init-graph-schema.py --database neo4j --check
uv run --project backend --locked python scripts/init-graph-schema.py --database neo4j --apply --online-timeout 30
uv run --project backend --locked python scripts/init-graph-schema.py --database neo4j --check
```

CLI chỉ gửi DDL với `--apply`. Nó so khớp tên, đối tượng, label/type, tập thuộc tính theo thứ tự và ownership trước/sau áp dụng. Nếu một DDL đã được gửi rồi các bước tiếp theo lỗi, console báo khả năng có thay đổi đã commit và yêu cầu đối chiếu lại catalog. Schema conflict không kích hoạt DROP hoặc đổi dữ liệu.

Để chạy ca tích hợp, đặt `SOC_TEST_GRAPH_SCHEMA_NEO4J=1` trong môi trường có Docker và image đã pin, rồi chạy `uv run --project backend --locked pytest backend/tests/test_graph_schema.py`. Fixture dùng port loopback cấp riêng và tự dọn khi kết thúc.

Identity Scope Policy thuộc INT.08C. INT.08D chịu trách nhiệm kiểm hiện trạng ngoài unit, referential integrity, replay conflict và thay canonical target cùng resolution status trong transaction. INT.08F đánh giá modeling patterns, gồm EntityRef và Observation chọn lọc, theo workload và oracle riêng. [Roadmap](roadmap.md)
