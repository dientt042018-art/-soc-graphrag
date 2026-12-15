# Graph Schema v1

Đặc tả v1 cho nền tảng Knowledge Graph. INT.08A.2 hiện thực hóa contract P0, các ID và DDL, dựa trên `GraphHandoffItem` của INT.07H. Các CQ vẫn chờ graph projection và nghiệm thu bằng truy vấn. [Báo cáo rà soát](int08a1_schema_review_report.md) · [Contract bàn giao INT.07H](int07h_knowledge_graph_handoff_report.md) · [Báo cáo triển khai](int08a2_schema_implementation_report.md)

## 1. Graph Data Model

Mô hình Provenance-aware Temporal Event-centric Property Graph dùng LPG trên Neo4j. Một `NormalizedRecord` đại diện một bản ghi đã commit và đủ graph eligibility. Bản ghi hoạt động có thêm label `Event`. Mỗi vai trò có một occurrence gắn với đúng object trong payload. Occurrence đi qua `EntityRef` để giữ bằng chứng gốc ngay cả khi đã phân giải. Snapshot inventory có một `Observation` theo profile để giữ các thuộc tính cần truy vấn theo thời gian. SQLite giữ snapshot OCSF, validation report và đường dẫn tới raw evidence.

```mermaid
flowchart LR
    Record["NormalizedRecord"]
    Ref["EntityRef"]
    Obs["Observation"]
    Entity["Entity có định danh đủ căn cứ"]
    IP["Entity:IPAddress"]
    Record -->|HAS_PARTICIPANT| Ref
    Record -->|HAS_OBSERVATION| Obs
    Obs -->|REFERS_TO| Ref
    Ref -.->|RESOLVED_TO khi có bằng chứng| Entity
    Entity -.->|HAS_ADDRESS nếu là Endpoint có scope| IP
```

## 2. Node labels và properties

**Bắt buộc** áp dụng với node mà projection tạo. Kiểu Neo4j dùng `STRING`, `INTEGER`, `ZONED DATETIME` và danh sách scalar đồng nhất khi cần. Giá trị UUID lưu dưới dạng chuỗi canonical. Properties của label cha áp dụng cả cho label bổ sung.

| Label và phạm vi | Bắt buộc | Tùy chọn và điều kiện tạo | Căn cứ và CQ |
| --- | --- | --- | --- |
| `NormalizedRecord` P0 | `record_id`, `environment_id`, `source_id`, `record_kind`, `time_kind`, `payload_sha256`, `mapping_id`, `mapping_version`, `mapping_sha256`, `ocsf_schema_version`, `ocsf_schema_sha256`, `graph_schema_version`, `projection_version` là STRING. `class_uid`, `activity_id`, `type_uid`, `ocsf_schema_compile_version` là INTEGER. `record_time` là ZONED DATETIME. | `start_time`, `end_time`, `ingested_at` là ZONED DATETIME. `status_id`, `protocol_num`, `cumulative_bytes`, `cumulative_packets` là INTEGER theo profile. Chỉ tạo từ event đủ điều kiện đã commit. | UUIDv5 và metadata từ SQLite. Class, activity, time và số liệu từ payload. CQ.004–006, .010–011, .015–018. |
| `Event` P0, bổ sung cho `NormalizedRecord` | Dùng properties của record. `record_kind` phải là `network_activity` hoặc `authentication_activity` theo profile hiện tại. | Cùng node và cùng ID. Các query đếm hoạt động lọc label này. | OCSF 4001 và 3002. Chỉ 4001 có dữ liệu READY trong mẫu. CQ.004–006, .010. |
| `Entity` P0, tạo theo điều kiện | `entity_id`, `environment_id`, `entity_kind`, `identity_namespace`, `identity_type`, `identity_value` là STRING. `identity_version` là INTEGER. | `display_name` STRING để hiển thị nếu có căn cứ. Projection chỉ tạo sau khi hợp thức hóa identity. Bằng chứng từng record giữ trên EntityRef, Observation và cạnh, để một thuộc tính thay đổi có thể có nhiều nguồn. | Không có canonical Entity được chứng minh trong tập 102 record. CQ.001–003, .007, .012, .019. |
| `EntityRef` P0 | `ref_id`, `record_id`, `environment_id`, `source_id`, `candidate_kind`, `object_path`, `resolution_status` là STRING. `occurrence_index` là INTEGER. | `ip_value`, `observed_name`, `network_scope_id` là STRING khi có. `port`, `protocol_num` là INTEGER. Tạo cho object có căn cứ và giữ lại khi phân giải. `candidate_kind` mô tả kiểu được nhắc tới gồm `endpoint`, `ip_address`, `device`, mở rộng `account`, `process`. | `/src_endpoint`, `/dst_endpoint`, `/device` trong mẫu. CQ.001, .003, .006, .012, .017. |
| `IPAddress` P0 có điều kiện, bổ sung cho `Entity` | `ip_value`, `network_scope_id` là STRING, `ip_version` là INTEGER 4 hoặc 6. | Chỉ tạo khi IP chuẩn hóa và có network scope đáng tin cậy. IP biểu thị địa chỉ trong scope, chưa nói địa chỉ thuộc Device nào. | Hai endpoint chứa IP. Scope còn thiếu. CQ.001, .007–009, .012. |
| `Endpoint` P0 có điều kiện, bổ sung cho `Entity` | `network_scope_id`, `ip_value` là STRING, `port`, `protocol_num` là INTEGER. | Một Endpoint biểu thị tuple transport. Bắt buộc có đúng một `HAS_ADDRESS` tới IPAddress cùng scope và IP. Thiếu port hoặc transport có căn cứ thì dùng EntityRef kiểu IP address nếu đủ dữ liệu IP. | Flow TCP/UDP có thể cung cấp tuple, IPv6-ICMP không có port. Scope còn thiếu. CQ.001, .006–009. |
| `Device` P0 có điều kiện, bổ sung cho `Entity` | `device_uid` STRING từ issuer đáng tin, trùng giá trị định danh canonical. | Có thể dùng `display_name` của Entity theo chính sách hiển thị. Giữ hostname, MAC, IP và OS theo thời điểm nhận định trong Observation. | Ansible có dữ liệu quan sát và thiếu `device.uid`. CQ.001–003, .012, .019. |
| `Observation` P0 chọn lọc | `observation_id`, `record_id`, `environment_id`, `source_id`, `observation_kind`, `object_path`, `origin_kind` là STRING. `occurrence_index` INTEGER. `observed_at` ZONED DATETIME bắt buộc cho profile inventory hiện tại. | `observed_hostname`, `observed_ip`, `observed_mac`, `os_name`, `os_version` STRING, `os_type_id` INTEGER. `valid_from`, `valid_to` ZONED DATETIME dành cho extension có căn cứ. Hiện tạo một observation `device_inventory` trên `/device` của mỗi snapshot hợp lệ. | `/device/*` và `/time` của 5001. CQ.002–003, .010, .017–020. |
| `Account` mở rộng, bổ sung cho `Entity` | `account_uid` STRING khi có issuer/realm đáng tin; dùng `identity_namespace` của Entity. | `username`, `domain` STRING từ evidence. Nếu chỉ có tên, dùng EntityRef. | Draft 3002 map `/user/name`. Mẫu runtime có 0 READY cho OpenSSH. CQ.001–004, .006, .012. |
| `Process` mở rộng, bổ sung cho `Entity` | `process_uid` STRING hoặc bộ `device_entity_id` STRING, `pid` INTEGER và `creation_time` ZONED DATETIME. | `process_name` STRING. Tạo theo profile có evidence về instance và scope. | 4B cân nhắc P0 nghiên cứu cho benchmark rộng hơn. Mapping và workload INT.07I thiếu process instance. CQ.001, .004, .007, .009, .012. |
| `Alert` mở rộng, bổ sung cho `NormalizedRecord` | `record_kind=security_finding`, `finding_namespace`, `native_finding_id` STRING từ profile có căn cứ. | `title` STRING, `severity_id` INTEGER. Bản ghi từng lần báo cáo giữ record ID riêng. Native finding ID chỉ hỗ trợ nhóm finding revisions trong scope. | OCSF Detection Finding 2004 là hướng mở rộng, 2001 Security Finding đã deprecated trong schema pin. CQ.014, .018, .022. |
| `ReportedItem` mở rộng | `item_id`, `record_id`, `environment_id`, `source_id`, `object_path`, `reported_kind`, `origin_kind` STRING và `occurrence_index` INTEGER. | `evidence_role`, `resolution_status` STRING nếu nguồn nêu rõ hoặc được đánh giá riêng. Tạo từng mục bằng chứng khi finding profile hỗ trợ. | 2004 có `/evidences`, hiện chưa mapping. CQ.014, .018, .022. |
| `Context` mở rộng | `context_id`, `environment_id`, `context_kind`, `identity_namespace`, `key_value` STRING. | `network_scope_id` STRING, `start_time`, `end_time` ZONED DATETIME khi có căn cứ. Tạo theo profile nêu rõ khái niệm và namespace. | Flow ID hiện chỉ là giá trị tại nguồn. Không có correlation context đa nguồn đã xác minh. CQ.008, .012–013. |

## 3. Relationship types và properties

Mỗi cạnh có `rel_id` và `environment_id` kiểu STRING. Tất cả endpoints dùng cùng environment. Cạnh trực tiếp từ dữ liệu record mang `record_id`, `object_path`, `origin_kind` kiểu STRING và `occurrence_index` kiểu INTEGER. `source_id` lấy qua record nên scope và provenance có một đường tra nhất quán.

| Type và hướng | Bắt buộc ngoài quy tắc chung | Tùy chọn và điều kiện tạo | Pha và CQ |
| --- | --- | --- | --- |
| `HAS_PARTICIPANT` từ `NormalizedRecord` tới `EntityRef` | `role` STRING. Flow dùng `source_endpoint` và `destination_endpoint`. Inventory dùng `inventory_subject` và `inventory_address`. Contract auth cho phép `authenticated_user` ở `/user` của 3002. | Một cạnh mỗi occurrence, kể cả khi đã có Entity. Inventory address trỏ IPAddress ref của snapshot. Subject vẫn là Device ref và là đích của `REFERS_TO`. | P0. `/src_endpoint`, `/dst_endpoint`, `/device`, `/device/ip`. CQ.003–006, .012. |
| `HAS_ADDRESS` từ `Entity:Endpoint` tới `Entity:IPAddress` | `network_scope_id`, `origin_kind` STRING. IP, namespace và network scope hai đầu phải khớp. | Tạo khi tuple Endpoint đã đủ căn cứ. Đây là cấu trúc của tuple. Bằng chứng đi qua EntityRef đã phân giải tới Endpoint. | P0 có điều kiện. CQ.007, .009. |
| `HAS_OBSERVATION` từ `NormalizedRecord` tới `Observation` | Dùng provenance của cạnh trực tiếp. Cùng record và scope với node observation. | Một cửa ra cho mỗi observation, P0 là snapshot inventory. `Event` hoặc `Alert` dùng cùng hướng nếu profile sau bổ sung. | P0. CQ.002–003, .015, .018–020. |
| `REFERS_TO` từ `Observation` tới `EntityRef` | Dùng provenance của cạnh trực tiếp. Hai đầu cùng record trong profile inventory. | Dùng lại ref của inventory subject. Mở rộng từ `ReportedItem` tới `EntityRef`, hoặc tới `NormalizedRecord` nếu có locator đã kiểm scope và digest. | P0 đối với Observation. CQ.002–003, .014–015, .018, .022. |
| `RESOLVED_TO` từ `EntityRef` tới `Entity` | `resolver_version`, `resolution_basis`, `origin_kind` STRING, `evidence_refs` LIST<STRING> có ít nhất một locator hợp lệ. | `resolved_at` ZONED DATETIME nếu ghi nhận. Tối đa một đích canonical hiện hành cho mỗi ref. Trạng thái `UNRESOLVED` và `AMBIGUOUS` không có cạnh. Căn cứ độc lập với producer approval. | Shape P0 có điều kiện, policy phân giải thuộc INT.08. CQ.001, .007–009, .012, .017, .019. |
| `HAS_REPORTED_ITEM` từ `NormalizedRecord:Alert` tới `ReportedItem` | Dùng provenance của cạnh trực tiếp, giữ path và index phần tử evidence. | `evidence_role` STRING nếu nguồn báo cáo. Một item vẫn mang trạng thái do nguồn báo cáo khi chưa có kiểm định độc lập. | Mở rộng. CQ.014, .018, .022. |
| `IN_CONTEXT` từ `NormalizedRecord` hoặc `Observation` tới `Context` | Dùng provenance của cạnh trực tiếp, có bằng chứng thuộc context tương ứng. | `context_role` STRING, `start_time`, `end_time` ZONED DATETIME khi có. Dùng node context chia sẻ để truy xuất nhóm hữu hạn. | Mở rộng. CQ.008, .012–013. |

## 4. Record grain

| `record_kind` | Label bổ sung | Grain và ngữ nghĩa |
| --- | --- | --- |
| `network_activity` | `Event` | Một bản ghi Network Activity 4001. Suricata activity 6 Traffic tổng hợp số liệu flow theo khoảng. Hai bản ghi cùng IP, flow ID, timestamp hoặc payload vẫn giữ hai record ID nếu SQLite cấp hai ID. |
| `authentication_activity` | `Event` | Một bản ghi Authentication 3002. OpenSSH draft activity 1 Logon cho hoạt động Accepted với user và source peer. Phải có READY và trusted timestamp trước khi xuất hiện. |
| `device_inventory` | — | Một bản ghi Device Inventory Info 5001. Ansible activity 2 Collect ghi snapshot tại một thời điểm, kèm inventory subject và một Observation. |
| `security_finding` | `Alert` theo profile | Một bản ghi finding do nguồn báo cáo. Mục evidence nằm trên ReportedItem của bản ghi, trừ khi có record normalized và locator được xác minh riêng. |

CQ đếm `NormalizedRecord` bằng `DISTINCT record_id`. Đếm recorded activity bằng cùng key sau khi lọc `:Event`. Co-reference một occurrence ngoài thực tế là câu hỏi khác và cần evidence về equivalence ở khâu sau.

## 5. Identity và scope

- **Environment** là ranh giới cách ly bắt buộc. Đi qua edge chỉ khi hai đầu cùng `environment_id`. **Source** là provenance của record và binding, giữ nguyên qua projection. Cross-source chỉ nối vào cùng Entity khi policy đã chứng minh identity trong cùng environment.
- **Identity namespace** xác định thẩm quyền đặt khóa, ví dụ issuer của device UID hoặc account realm. **Network scope** xác định miền mà địa chỉ có nghĩa, ví dụ VRF đã được quản trị xác minh. `environment_id`, cảm biến, source hint, interface name và địa chỉ private đều thiếu căn cứ để tự chọn network scope.
- Dùng trực tiếp `NormalizedEvent.event_id` làm `record_id`. Với cùng ID, payload digest hoặc invariant lineage khác nhau là conflict. Rebuild từ raw với processing identity mới được giữ riêng. Không dùng `elementId()` hoặc hash payload làm business identity.
- Các ID dẫn xuất dùng SHA-256 hex thường trên UTF-8 của JSON array, thứ tự trường cố định, escape và separator nhất quán. Định dạng v1 dùng serialization `ensure_ascii=True`, `separators=(",", ":")`, `allow_nan=False` với scalar hữu hạn và array có thứ tự. Tuple mở đầu `[1, type, ...]`. Bảo toàn các thành phần key để chẩn đoán scope/identity conflict.

| Đối tượng | Thành phần tuple sau version/type |
| --- | --- |
| Entity | Environment, entity kind, identity namespace, identity type, key. Device dùng UID đáng tin. Account dùng identifier trong realm. Process dùng UID đáng tin hoặc device entity ID, PID, creation instant UTC đủ precision. |
| IPAddress | Environment, identity namespace, network scope, IP chuẩn hóa kèm phân biệt họ IP. |
| Endpoint | Environment, identity namespace, network scope, IP chuẩn hóa, port và protocol num thuộc transport được profile hỗ trợ. Không gán port 0 cho ICMP. |
| EntityRef | Environment, record ID, object path RFC 6901, occurrence index. Object đơn dùng index 0. Path tới container array đi kèm index phần tử. Field `candidate_kind` mô tả ref, cho phép cải thiện phân loại mà vẫn giữ occurrence. |
| Observation / ReportedItem | Environment, record ID, observation/reported kind, object path, occurrence index. |
| Context | Environment, context kind, namespace, scoped key do profile công nhận. |
| `HAS_PARTICIPANT` | `[1, "HAS_PARTICIPANT", environment_id, record_id, role, object_path, occurrence_index]`. Một key cho mỗi participant occurrence. |
| `HAS_ADDRESS` | `[1, "HAS_ADDRESS", environment_id, endpoint_entity_id]`. Target IP, network scope và namespace phải khớp tuple của Endpoint. |
| `RESOLVED_TO` | `[1, "RESOLVED_TO", environment_id, ref_id]`. Key giữ nguyên khi canonical target thay đổi. INT.08D thay cạnh và cập nhật resolution status trong cùng transaction. |
| `HAS_OBSERVATION` và `REFERS_TO` | `[1, relationship_type, environment_id, start_id, end_id, object_path, occurrence_index]`. Locator khớp node evidence ở hai đầu. |

Identity comparisons dùng typed canonical values đã kiểm tra. MAC, hostname, username, IP, PID và native flow ID là bằng chứng ứng viên trừ khi có chính sách định danh cùng scope độc lập. Không ghép IPv4-mapped IPv6, NAT peers hay device ownership từ hình thức địa chỉ.

`Entity.identity_value` giữ giá trị canonical dạng chuỗi cho khóa đơn và JSON array canonical dạng chuỗi cho khóa ghép. `identity_type` phân biệt khóa issuer, địa chỉ scoped và transport tuple. Các thuộc tính của subtype và scope phải đối chiếu được với cùng key. Từ chối key mới nếu thành phần bắt buộc thiếu, thay vì đưa placeholder vào hàm hash.

`participant occurrence` là `(record_id, role, object_path, occurrence_index)`. Query dùng một tuyến `NormalizedRecord → HAS_PARTICIPANT → EntityRef → RESOLVED_TO → Entity`; bước cuối tùy chọn. Đếm distinct occurrence trước khi nhóm theo canonical entity. Cùng entity ở hai role vẫn có hai occurrence. Đường `HAS_OBSERVATION → REFERS_TO` dùng để đọc nhận định và nằm ngoài tập cạnh role. Kết quả cross-source cần resolver evidence, kể cả khi candidate values trùng.

## 6. Temporal semantics

| Khái niệm | Property và contract |
| --- | --- |
| Event time | `record_time` của `:Event`, `time_kind=activity_reported` từ UTC epoch milliseconds ở `/time`. Suricata mapping lấy EVE `timestamp`. Khoảng flow riêng đến từ `/start_time` và `/end_time`. |
| Observation time | `record_time` trên bản ghi inventory với `time_kind=snapshot_observed`, và cùng instant trên `Observation.observed_at`. Ansible mapping lấy snapshot time. Từ record inventory chỉ đọc timeline inventory hoặc timeline chung có phân biệt grain. |
| Finding report time | Extension dùng `record_time` và `time_kind=finding_reported` khi finding profile xác định đúng ngữ nghĩa. |
| Valid time | `valid_from`, `valid_to` chỉ có ở observation khi bằng chứng mô tả hiệu lực. Dùng khoảng `[from,to)`, cho phép biên mở chỉ với căn cứ tường minh. Hai snapshots theo thời gian không suy ra tính liên tục hay ownership trong khoảng giữa. |
| Ingestion time | `ingested_at` tùy chọn từ `RawRecord.source.received_at` khi truy được và có đúng một raw reference hợp lệ. `GraphHandoffItem` chỉ mang locator. Với nhiều raw refs, giữ các arrival moments ở storage và hoãn quy tắc roll-up. `NormalizedEvent.stored_at` thuộc thời điểm lưu normalized và có thể đọc ở SQLite. |

Graph lưu instants dạng Neo4j `ZONED DATETIME` UTC với precision milliseconds cho P0. Chuyển số epoch milliseconds trực tiếp, không dùng local time. Nếu expose `ingested_at`, giữ precision đầy đủ tại SQLite và quy về millisecond trên graph. Nếu thời gian optional chưa có thì bỏ property. Record không có event time bắt buộc giữ ngoài projection P0 và diagnostic ở pipeline. Giữ taxonomy availability riêng gồm missing, unknown, not applicable, unmapped và chưa projection trong trả lời evidence. Boolean false và số 0 giữ ngữ nghĩa định kiểu. Khoảng flow đầy đủ phải thỏa `start_time <= end_time`; một record báo cáo sau thời điểm flow kết thúc vẫn hợp lệ. Sắp timeline theo `(record_time,record_id)`, có tie-break theo ID khi bằng timestamp. Thứ tự thời gian chỉ thể hiện trình tự đã quan sát. [Neo4j 5 temporal values](https://neo4j.com/docs/cypher-manual/5/values-and-types/temporal/)

## 7. Provenance

- `NormalizedRecord.record_id` truy về `get_event(event_id)` trong SQLite có kiểm environment/source và normalized digest. `GraphHandoffItem.raw_references` hoặc `list_raw_references(event_id)` cung cấp ordinal, raw UUID, adaptation pointer và digest. Raw Repository phục hồi bytes và receipt theo cluster/topic incarnation, partition và offset. Giữ đầy đủ lineage, validation report và raw bytes trong SQLite.
- Node/cạnh theo occurrence giữ `record_id` và locator JSON Pointer tính trên normalized payload, phân biệt với raw adaptation pointer. Dùng mapping reference, schema reference và payload digest trên record cho các đối chiếu. Graph không coi normalized pointer là đường dẫn có thể áp thẳng vào bytes raw.
- `source_reported` thể hiện nội dung được nguồn nêu, ví dụ hostname tại snapshot. `normalized` thể hiện giá trị từ transform hoặc mapping constant. `derived` áp dụng cho quan hệ structural hay resolution có căn cứ. `resolution_status` và kiểm định Toolkit độc lập với các origin trên. Observation inventory chứa giá trị đã chuẩn hóa của một nhận định do nguồn báo cáo. Chỉ cho phép origin theo semantics profile, kể cả khi copied fields và transforms cùng xuất hiện trong một object.
- `RESOLVED_TO` và `HAS_ADDRESS` giữ đường truy về nguồn bằng các EntityRef đã hỗ trợ khóa hoặc resolver evidence. Khi provenance không còn hợp lệ, truy vấn trả tình trạng phù hợp với giới hạn dữ liệu trong scope.

## 8. Constraints và indexes

Cypher 5 cho Neo4j 5.26 Community. Property uniqueness áp dụng cho node và relationship có property. Existence, type và key constraints yêu cầu Enterprise, nên các kiểm tra đó đặt tại ranh giới projection. Unique constraint có backing range index. Tập DDL chỉ khai báo thêm hai range indexes độc lập. [Neo4j 5 constraint syntax](https://neo4j.com/docs/cypher-manual/5/constraints/syntax/) · [Constraints và backing indexes](https://neo4j.com/docs/cypher-manual/5/constraints/create-constraints/) · [Range index syntax](https://neo4j.com/docs/cypher-manual/5/indexes/syntax/)

```cypher
CREATE CONSTRAINT kg_normalized_record_id IF NOT EXISTS
FOR (n:NormalizedRecord) REQUIRE n.record_id IS UNIQUE;
CREATE CONSTRAINT kg_entity_id IF NOT EXISTS
FOR (n:Entity) REQUIRE n.entity_id IS UNIQUE;
CREATE CONSTRAINT kg_entity_ref_id IF NOT EXISTS
FOR (n:EntityRef) REQUIRE n.ref_id IS UNIQUE;
CREATE CONSTRAINT kg_observation_id IF NOT EXISTS
FOR (n:Observation) REQUIRE n.observation_id IS UNIQUE;
CREATE CONSTRAINT kg_participant_rel_id IF NOT EXISTS
FOR ()-[r:HAS_PARTICIPANT]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg_address_rel_id IF NOT EXISTS
FOR ()-[r:HAS_ADDRESS]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg_observation_rel_id IF NOT EXISTS
FOR ()-[r:HAS_OBSERVATION]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg_refers_rel_id IF NOT EXISTS
FOR ()-[r:REFERS_TO]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg_resolution_rel_id IF NOT EXISTS
FOR ()-[r:RESOLVED_TO]-() REQUIRE r.rel_id IS UNIQUE;
CREATE RANGE INDEX kg_record_scope_time IF NOT EXISTS
FOR (n:NormalizedRecord) ON (n.environment_id, n.record_time);
CREATE RANGE INDEX kg_ref_scope_ip IF NOT EXISTS
FOR (n:EntityRef) ON (n.environment_id, n.ip_value);
```

`kg_record_scope_time` hỗ trợ timeline môi trường, `kg_ref_scope_ip` hỗ trợ tìm candidate theo IP trong môi trường. Group theo source/class có thể dùng filter cùng scope. Ưu tiên đo mẫu query trước khi thêm index theo class/time, Observation time hoặc source. Index candidate IP phục vụ tìm ref, không làm khóa định danh. Alert, ReportedItem, Context và cạnh mở rộng có DDL riêng khi profile được duyệt.

Phiên bản `graph_schema_version=1.0.0`, `projection_version=1.2.0` và `identity_version=1` tách khỏi OCSF version. INT.08C.2 dùng projection contract `1.1.0` cho vocabulary `inventory_address`. INT.08D dùng `1.2.0` cho hợp đồng ghi fingerprint và evidence. DDL và stable IDs giữ nguyên. Controlled replacement dùng cùng version. CLI dùng `SHOW CONSTRAINTS` và `SHOW INDEXES` để so definition trước khi ghi, xác minh backing ownership và chờ các index quản lý đạt ONLINE. [DDL v1](../resources/graph_schema/v1.cypher)

| Ranh giới validation | Contract |
| --- | --- |
| Node | `validate_node()` kiểm required properties, kiểu scalar/enum, inheritance, UUID/SHA-256, identity và record grain. Python dùng datetime có UTC offset 0 và precision milliseconds. `normalized_record_id()` dùng UUIDv5 từ normalized handoff đủ graph eligibility. |
| Một cạnh | `validate_relationship()` kiểm hướng, label, môi trường và canonical ID với hai node được cung cấp. Các cạnh có locator phải khớp record/source, path và occurrence. Cạnh resolution đòi hỏi status RESOLVED, candidate kind phù hợp và evidence refs có cấu trúc. |
| Unit đầu vào khép kín | `validate_projection_unit()` kiểm node/cạnh trùng ID, endpoints có trong tập, một HAS_ADDRESS cho mỗi Endpoint và số cạnh RESOLVED_TO khớp status của EntityRef. |
| Database và transaction | INT.08D kiểm hiện trạng ngoài unit, referential integrity, replay/conflict và cập nhật canonical target nguyên tử. Neo4j thực thi uniqueness của property hiện diện. |

`origin_kind` ghi nguồn gốc ngữ nghĩa của nhận định/cạnh. SQLite giữ mapping/schema references và transform revisions. Chi tiết từng field/rule phụ thuộc dữ liệu mà Evidence Access có thể truy xuất. Producer approval, schema validity, identity confidence và độ tin cậy evidence có ý nghĩa riêng. ID utilities kiểm shape của key và sinh stable ID. Policy đánh giá scope, namespace và thẩm quyền của evidence thuộc INT.08C.

## 9. CQ traceability

Tên và mã theo hồ sơ 4B.2, trang 6, với 19 Core CQ và 3 Conditional CQ. Cột dữ liệu mô tả khả năng trên normalized payload đã kiểm chứng. Toàn bộ CQ vẫn ở trạng thái **chưa chạy graph query nghiệm thu**. CQ.020–022 có thể đúng ở dạng trả thiếu căn cứ khi dataset chưa đủ.

| CQ | Schema / query cần | Dữ liệu thực và phần còn thiếu |
| --- | --- | --- |
| 001 Scoped Entity Identification | `Entity` scope/namespace/key, `EntityRef.resolution_status` và `RESOLVED_TO`. | Tìm được ref/hint từ IP và inventory name. Canonical lookup chờ scope/UID evidence và resolution. |
| 002 Entity Attribute Retrieval | `HAS_OBSERVATION` và `REFERS_TO`, thuộc tính OS/IP/hostname và `observed_at`. | Hai inventory snapshots có thuộc tính. Gán thuộc tính cho Entity qua thời gian chờ resolution. |
| 003 Entity Observation Retrieval | Participant ref hoặc Observation theo record ID, path, ordinal và source. | Ref và hai snapshots biểu diễn được. Truy ngược canonical entity chờ resolution, còn query chưa chạy. |
| 004 Event Retrieval | `:Event`, class/activity, `record_time`, source, `status_id` nếu có, role occurrence. | 100 Network Activity đáp ứng lọc record và time. Auth chưa READY, outcome không có ở flow mẫu. Cần extraction và Cypher. |
| 005 Record & Event Aggregation | `NormalizedRecord` và `:Event`, distinct `record_id`, source và grain. | Có thể kiểm oracle SQLite 102 record, 100 recorded activities. Đếm occurrence ngoài thực tế chờ co-reference. |
| 006 Event Participant Role Retrieval | `HAS_PARTICIPANT.role`, `object_path` và `occurrence_index`. | Hai endpoint role cho từng flow. Subject inventory trên record khác grain. Cần extraction và assertion cardinality. |
| 007 Direct Relationship Retrieval | `HAS_PARTICIPANT`, `HAS_ADDRESS` và provenance của cạnh. | Quan hệ record/ref có dữ liệu. Endpoint/address canonical cần network scope. |
| 008 Shared Context Discovery | `IN_CONTEXT` có scoped context kind/key và evidence. | Có source/native flow ID, chưa đủ shared context. Cần mapping/extraction profile nêu ý nghĩa correlation key. |
| 009 Bounded Semantic Path Retrieval | Allowlist edge đã định nghĩa, direction, scope, hop bound và evidence locator. | Đủ dữ liệu cho đường record/ref hoặc inventory/observation. Đường canonical dài hơn chờ resolution và query guards. |
| 010 Timeline Reconstruction | `record_time`, `time_kind`, `observed_at` và tie-break record ID. | Flow report times và inventory snapshot times có thật. Auth thiếu trusted year/timezone. Cần query kiểm sắp xếp. |
| 011 Temporal Interval Comparison | `start_time`, `end_time`, scope và quy tắc biên theo loại khoảng. | 100 flow có cả hai mốc. Inventory chỉ là instant. Cần query và oracle riêng cho khoảng thiếu hoặc trùng. |
| 012 Cross-source Entity Context | `source_id` trên record, cùng IPAddress qua `RESOLVED_TO` trực tiếp hoặc qua Endpoint và `HAS_ADDRESS`, kèm evidence đa nguồn. | Resolver đã kiểm bằng fixture. Tập READY hiện có giao hai tập IP bằng 0 và thiếu policy scope lịch sử. Nghiệm thu truy vấn trên dữ liệu thật còn chờ workload bổ sung. |
| 013 Context Correlation Retrieval | `Context`, `IN_CONTEXT` có key, scope, time và evidence. | 0 context được xác minh. Cần profile có key và query bounded, không suy nhân quả. |
| 014 Alert Evidence & Entity Retrieval | `:Alert`, `HAS_REPORTED_ITEM`, `ReportedItem`, `REFERS_TO`, finding ID và provenance. | 0 finding/evidence record. Cần mapping, schema mở rộng và extraction. |
| 015 Source Record Traceability | `record_id`, environment/source, payload SHA-256, JSON Pointer và ordered raw refs qua SQLite. | 102 event có raw refs, read-only handoff đạt. Graph-to-storage round-trip chờ projection/query. |
| 016 Transformation Lineage | Mapping/schema references, digest và lookup SQLite transform revisions/report. | Reference đầy đủ tại storage. Rule trace chi tiết không phải field của GraphHandoffItem, cần evidence access nếu CQ yêu cầu trace từng rule. |
| 017 Information Availability & Resolution Status | `resolution_status`, optional property absent và coverage theo source/grain. | Quan sát được thiếu port, scope và UID. 29 auth HOLD ở pipeline. Cần projection/query trả trạng thái thiếu căn cứ. |
| 018 Recorded vs. Derived Information | `origin_kind`, record locator, mapping refs và resolver evidence. | Có source fields, normalized transform và constants. Chưa có inference/resolution được áp dụng trên graph. |
| 019 Conflicting Observation Retrieval | Observation riêng theo nguồn/thời điểm, cùng canonical Device khi xác minh, value và observed time. | Hai mẫu không chứng minh xung đột trên cùng device. Cần fixture oracle, resolution và query phân biệt thay đổi với mâu thuẫn. |
| 020 Historical State Retrieval (Conditional) | Observation và `valid_from`/`valid_to` có căn cứ, lookup theo entity/time. | Snapshot có observed time, thiếu valid time. Chờ dữ liệu/coverage hiệu lực và query. |
| 021 Event Co-reference Retrieval (Conditional) | Recorded IDs riêng và quan hệ co-reference có provenance độc lập, extension sau. | Payload hoặc flow ID trùng chưa đủ. Chờ schema/policy co-reference, fixture và query. |
| 022 Upstream Evidence Dependency (Conditional) | `ReportedItem`, verified locator và quan hệ dependency có evidence, extension sau. | Raw lineage tồn tại, chưa có upstream evidence dependency giữa finding/evidence records. Chờ mapping, schema và query. |

## 10. Ví dụ từ SQLite tạm

Các ID và digest dưới đây là giá trị đọc từ lượt tái tạo 102 event. Khi tái tạo với processing run ID khác, normalized UUID và raw UUID có thể khác. Các mũi tên minh họa projection ứng viên từ các field được trích, chưa phải graph đã ghi.

| Suricata Flow | Giá trị đã đọc |
| --- | --- |
| Locator | `record_id=9dadc206-dcca-593a-85c8-beac4bb1f242`, payload SHA-256 `15c188367c5c780ce04c83a05c89bf8997311f9889764e81371abeb7681358ee`, mapping `suricata.flow@0.2.0`, source `0e94a8d0-f33d-4732-a903-000000000003`, raw ref ordinal 0 tới `b142fbe5-bbb1-421b-9378-4df97cd47491` |
| Semantics | `4001 / 6 / 400106`, protocol 17, cumulative 212 bytes và 2 packets |
| `/src_endpoint`, `/dst_endpoint` | `172.19.130.4:47193` và `172.19.128.1:53` |
| `/time`, `/start_time`, `/end_time` | `2022-01-23T06:25:41.000Z` báo cáo, khoảng flow từ `06:20:39.225Z` đến `06:20:39.267Z` cùng ngày |
| Projection ứng viên | Một `NormalizedRecord:Event`, hai `HAS_PARTICIPANT` đến hai EntityRef có role source/destination và đúng path. Hai ref ở `UNRESOLVED` vì thiếu network scope. |

| Ansible Host Facts | Giá trị đã đọc |
| --- | --- |
| Locator | `record_id=3f58c750-fb66-5b46-adc3-dc2c3f590e92`, payload SHA-256 `047b8f13bd45c1d91b085fd93f2618778b4d74b31a0e8741f338bc4b0dcf6287`, mapping `ansible.host_facts@0.1.0`, source `0e94a8d0-f33d-4732-a903-000000000005`, raw ref ordinal 0 tới `e5f09764-2a31-4272-b41b-3c834ac9f5f6` |
| Semantics | `5001 / 2 / 500102`, snapshot thời điểm `2022-01-25T06:55:24.000Z` |
| `/device` | Hostname `davey-mail`, IP `192.168.231.56`, MAC `fa:16:3e:30:e6:7c`, Debian `9.11`, OS type 200 |
| Projection | Một `NormalizedRecord` loại inventory, hai `HAS_PARTICIPANT` với `inventory_subject` tại `/device` và `inventory_address` tại `/device/ip`. Observation ở snapshot time dùng `REFERS_TO` về Device ref. Device UID, verified network scope và valid interval vắng mặt. Hai refs ở `UNRESOLVED`. |

Hai bản ghi cùng environment `0e94a8d0-f33d-4732-a903-000000000001`. IP và hostname trong ví dụ được giữ theo snapshot của từng nguồn. Định danh chéo vẫn cần policy và bằng chứng cùng scope.

## 11. Phạm vi và quyết định còn mở

P0 thực tế khai thác flow và inventory thông qua record, participant refs, ordered raw evidence và observation có chọn lọc. Entity, Device, IPAddress và Endpoint chỉ được tạo khi có policy định danh tương ứng. Auth chờ trusted time và producer evidence. Finding, reported items, Process, shared context và co-reference chờ profile/dữ liệu. Time Tree, `NEXT_EVENT` toàn cục, full-text và vector indexes ngoài phạm vi.

Đầu việc còn mở gồm policy network scope do quản trị cấp, evidence threshold và lifecycle resolution, accepted profile list, oracle F01–F08, query guards cho CQ, và migration/re-projection khi đổi key. Identity Scope Policy thuộc INT.08C. INT.08E xác định synchronization state, retry và recovery. Cursor INT.07H phục vụ phân trang tập cố định. INT.08F so sánh modeling patterns trên cùng workload và oracle. [Roadmap](roadmap.md)

### Căn cứ nghiên cứu

- Simple Event Model phân biệt event, participant và role. SOC dùng role trên cạnh có occurrence locator trong LPG. [Simple Event Model](https://doi.org/10.1016/j.websem.2011.03.003)
- VloGraph cung cấp ví dụ tích hợp ngữ nghĩa và truy xuất bằng chứng từ security logs dị thể theo mô hình ảo. SOC chọn materialized graph từ normalized records trong SQLite để đánh giá theo workload riêng. [VloGraph](https://www.mdpi.com/2504-4990/4/2/16)
- EventKG minh họa tổ chức tri thức lấy event và quan hệ thời gian làm trung tâm. SOC giữ riêng recorded event, observation và phạm vi thời gian có căn cứ. [EventKG](https://arxiv.org/abs/1804.04526)
- DF-LogGraph minh họa truy xuất bằng chứng từ log cho GraphRAG. SOC dùng locator để kiểm lại snapshot và raw evidence trước khi lập luận. [DF-LogGraph](https://www.kci.go.kr/kciportal/landing/article.kci?arti_id=ART003283868)
- Hofer và cộng sự so sánh timestamp properties, timeline edges và time tree cho log an ninh. SOC dùng timestamp properties do phạm vi P0 và sẽ đo query thay vì suy rộng kết quả nghiên cứu sang workload này. [Hofer và cộng sự](https://www.sciencedirect.com/org/science/article/pii/S1744008421000306)
- PROV-O cung cấp cách suy nghĩ về provenance và derivation. SOSA/SSN phân biệt observation, feature of interest và thời gian. SOC dùng graph locators và inventory Observation để giữ các ranh giới ngữ nghĩa tương ứng. [W3C PROV-O](https://www.w3.org/TR/prov-o/) · [W3C SOSA/SSN](https://www.w3.org/TR/vocab-ssn/)

EntityRef, Observation chọn lọc và materialized graph là các quyết định thiết kế của SOC GraphRAG. INT.08F sẽ đánh giá trade-off theo truy vấn, tính truy vết, độ đầy đủ và chi phí trên cùng workload.

### Entity Extraction handoff

INT.08B nhận `GraphHandoffItem` và trả candidates cùng observation data. Hai profile P0 là OCSF `4001/6` và `5001/2` với mapping references đã được kiểm. Stable ref ID theo object path và occurrence index nối về normalized record. Locator của từng hint giữ đúng field, kể cả protocol nằm ở `/connection_info/protocol_num`. Port chưa đủ điều kiện tuple, network scope do nguồn nêu và các UID hiện diện có thể được giữ làm hints để INT.08C đánh giá. Các hints chưa cấp canonical identity.

Inventory có một observation chọn lọc, trỏ cùng inventory subject với observed time từ `/time`. Source/destination giữ đúng vai trò của object OCSF và giữ trạng thái assignment nếu trường tương ứng có mặt. Diagnostic extraction mô tả độ đầy đủ của output và độc lập với Quality Gate.

VloGraph là tham khảo cho semantic integration, RML cho quy tắc khai báo theo field, và OntoLogX cho extraction có schema hướng dẫn. INT.08B dùng hai profile Python trên OCSF đã kiểm định. [VloGraph](https://www.mdpi.com/2504-4990/4/2/16) · [RML](https://rml.io/docs/rml/introduction/) · [OntoLogX](https://arxiv.org/abs/2510.01409) · [Báo cáo INT.08B](int08b_entity_extraction_report.md)

## Bàn giao Entity Resolution cho INT.08D

Hai extraction profiles `1.1.0` dùng normalized payload digest. `network_scope_id` và `network_scope` của OCSF được giữ dưới dạng observed hints với JSON Pointer. Projection chỉ điền `network_scope_id` của KG từ canonical identity có verified scope. Role `inventory_address` dùng `/device/ip`, ordinal `0`, kind `ip_address`. Observation inventory tiếp tục trỏ subject `/device` và giữ snapshot time riêng.

INT.08D lấy `ResolutionResult` từ cùng handoff/snapshot. Mỗi occurrence luôn giữ `EntityRef` theo status hợp lệ. Với `RESOLVED`, typed identity cung cấp key và target ID. Endpoint còn cung cấp IPAddress cùng scope và namespace cho `HAS_ADDRESS`. Giữ evidence locators, resolver version và policy pins đủ để truy vết. `AMBIGUOUS` giữ các lựa chọn cạnh tranh để chẩn đoán, `UNRESOLVED` giữ lý do. Hai trạng thái này chưa có canonical target. Link CQ.012 theo scoped address cung cấp bối cảnh từ hai record. Mối liên hệ với Device theo thời gian cần bằng chứng riêng. [Thiết kế](int08c_identity_scope_design.md) · [Nghiệm thu INT.08C.2](int08c2_entity_resolution_report.md)

## Transactional Projection v1.2.0

| Đối tượng | Metadata projection |
| --- | --- |
| NormalizedRecord | `extraction_status`, `extraction_profile_id`, `extraction_profile_version`, `resolver_version`, `policy_snapshot_sha256`, `projection_fingerprint`, `normalized_lineage_sha256` là STRING. `policy_snapshot_as_of` là ZONED DATETIME. `extraction_diagnostics` và ordered `raw_reference_pins` là LIST<STRING> chứa JSON canonical. SQLite giữ normalized payload và raw evidence. |
| EntityRef | `resolution_reasons` và `resolution_evidence` là LIST<STRING>. Evidence có thể ghi competing target IDs cho `AMBIGUOUS` hoặc raw coverage chưa đủ cho `UNRESOLVED`. Scope string chỉ có trên IPAddress/Endpoint ref `RESOLVED`. |
| RESOLVED_TO | `resolution_basis` là STRING chứa JSON array evidence modes được sắp xếp. `evidence_refs` là LIST<STRING> JSON v1, mang snapshot pin, policy ID/revision/digest, approval, artifact ID/digest, JSON Pointer hoặc byte span, normalized locator và raw pin theo ordinal. Các refs khớp metadata trên EntityRef. |

Fingerprint SHA-256 dùng JSON canonical version 1. Sắp node theo stable ID, labels theo tên và relationships theo rel ID. Datetime biểu diễn có type tag, UTC ISO-8601 đến millisecond. Properties sắp theo key. Ordered raw evidence giữ nguyên thứ tự, evidence refs và diagnostics dùng thứ tự canonical. Fingerprint loại bỏ chính property fingerprint và mutable `Entity.display_name`. Neo4j internal IDs, thời điểm commit và retry count nằm ngoài serialization.

Mỗi record có một managed write transaction. Repository kiểm fingerprint và graph neighborhood đã lưu, gồm các node/cạnh của record, canonical targets trực tiếp và companion IPAddress. Re-projection tường minh dùng expected fingerprint và chỉ thay current resolution. Cạnh `RESOLVED_TO` dùng cùng stable rel ID khi đổi target. Canonical Entities và `HAS_ADDRESS` còn lại sau khi refs ngừng trỏ tới chúng. Query lấy kết luận hiện hành qua record và `RESOLVED_TO`. Sự tồn tại của Entity riêng lẻ chưa chứng minh evidence còn hiệu lực. Caller đảm bảo một writer cho mỗi database đích. [Neo4j managed transactions](https://neo4j.com/docs/python-manual/current/transactions/) · [Báo cáo INT.08D](int08d_graph_projection_report.md)
