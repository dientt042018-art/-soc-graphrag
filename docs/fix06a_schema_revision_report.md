# FIX.06A — Nghiệm thu Graph Schema v2.1

**PASS trên Neo4j 5.26.34 Community.** Catalog thực tế khớp đặc tả. Cả 15 ca trùng khóa bị từ chối. Pytest không có lỗi mới ngoài 122 lỗi baseline.

## Đối chiếu mã nguồn và contract

Đã đọc `docs/fix06a_schema_revision.md` và đặc tả `Graph_Schema_v2.1_KG08R5.md`, đối chiếu năm file trong gói ZIP. Schema Python, DDL và tài liệu gốc khớp từng byte. File test và CLI verifier chỉ được chỉnh thứ tự import và cách viết context manager để đạt Ruff.

`NormalizedEvent.event_id` là UUIDv5 dùng cho `Event.record_id`. 266 UUID trong bằng chứng KG.08R.4 đều hợp lệ và duy nhất. Event dùng epoch milliseconds từ `event_time`, các reference và digest của mapping, payload và OCSF schema. Validator kiểm `record_time` và `record_time_ms` cùng tồn tại và biểu diễn cùng thời điểm, hoặc cả hai vắng khi `time_kind=unknown`. Flow ID giữ dưới dạng chuỗi thập phân uint64, kể cả trên 2⁵³.

`GraphHandoffItem` giữ normalized event và raw references. `ReplayScopeReader` cấp scope từ archived snapshot và evidence, tách riêng khỏi event. Validator v2.1 kiểm loại token, environment và provenance digest. Việc xác minh binding, raw digest và partition vẫn thuộc reader. Chế độ replay không cấp network scope hoặc account namespace có thẩm quyền. `OBSERVED_LABEL` mới là khả năng biểu diễn của schema.

Schema v1, extraction, resolution, projection, synchronization và Data Pipeline không bị sửa trong lượt nghiệm thu. Synchronization vẫn import schema v1, với compatibility pin `1.0.0` cho schema, `1.2.0` cho projection và `1` cho identity. Không kích hoạt v2.1 projection.

## Neo4j cô lập

Dùng image dự án pin `neo4j:5.26.34`, với container, network, volume và credential riêng. Chỉ publish Bolt trên loopback `127.0.0.1:58917`. `db.info()` xác nhận database `neo4j` có ID `EAFFBEF9F725AB8490A4ECFC3BF0260CC61AF4BB9780A3FAD61A66EA98A27BF1`. Trước DDL, graph có 0 node, 0 relationship, 0 constraint và 2 LOOKUP index mặc định. Không kết nối database hoặc writer v1.

Áp dụng cả 19 câu DDL hai lần. Lượt hai giữ nguyên catalog và ID từng schema object. CLI `verify-graph-schema-v21.py` chấp nhận đúng database ID và từ chối ID sai. Bốn plan EXPLAIN đều dùng `NodeIndexSeek` trên catalog trống, có và không có index hint. Đây là kiểm tra kế hoạch truy vấn, không đo hiệu năng.

### 15 uniqueness constraint

| Constraint | Loại | Label hoặc relationship type và property | Index sở hữu, tất cả ONLINE |
|---|---|---|---|
| `kg21_actor_account_id` | RELATIONSHIP_UNIQUENESS | `ACTOR_ACCOUNT.rel_id` | `kg21_actor_account_id` |
| `kg21_destination_ip_id` | RELATIONSHIP_UNIQUENESS | `DESTINATION_IP.rel_id` | `kg21_destination_ip_id` |
| `kg21_dns_answer_domain_id` | RELATIONSHIP_UNIQUENESS | `DNS_ANSWER_DOMAIN.rel_id` | `kg21_dns_answer_domain_id` |
| `kg21_dns_answer_ip_id` | RELATIONSHIP_UNIQUENESS | `DNS_ANSWER_IP.rel_id` | `kg21_dns_answer_ip_id` |
| `kg21_entity_id` | UNIQUENESS | `Entity.entity_id` | `kg21_entity_id` |
| `kg21_event_id` | UNIQUENESS | `Event.record_id` | `kg21_event_id` |
| `kg21_has_account_id` | RELATIONSHIP_UNIQUENESS | `HAS_ACCOUNT.rel_id` | `kg21_has_account_id` |
| `kg21_observed_on_id` | RELATIONSHIP_UNIQUENESS | `OBSERVED_ON.rel_id` | `kg21_observed_on_id` |
| `kg21_queries_domain_id` | RELATIONSHIP_UNIQUENESS | `QUERIES_DOMAIN.rel_id` | `kg21_queries_domain_id` |
| `kg21_references_id` | RELATIONSHIP_UNIQUENESS | `REFERENCES.rel_id` | `kg21_references_id` |
| `kg21_requests_url_id` | RELATIONSHIP_UNIQUENESS | `REQUESTS_URL.rel_id` | `kg21_requests_url_id` |
| `kg21_source_device_id` | RELATIONSHIP_UNIQUENESS | `SOURCE_DEVICE.rel_id` | `kg21_source_device_id` |
| `kg21_source_ip_id` | RELATIONSHIP_UNIQUENESS | `SOURCE_IP.rel_id` | `kg21_source_ip_id` |
| `kg21_target_device_id` | RELATIONSHIP_UNIQUENESS | `TARGET_DEVICE.rel_id` | `kg21_target_device_id` |
| `kg21_target_domain_id` | RELATIONSHIP_UNIQUENESS | `TARGET_DOMAIN.rel_id` | `kg21_target_domain_id` |

### 4 RANGE index độc lập

| Index | Label | Property theo thứ tự | Trạng thái |
|---|---|---|---|
| `kg21_auth_host_time` | `Authentication` | `environment_id, host_scope, record_time_ms` | ONLINE |
| `kg21_entity_value` | `Entity` | `environment_id, entity_type, identity_value` | ONLINE |
| `kg21_event_scope_class_time` | `Event` | `environment_id, class_uid, record_time_ms` | ONLINE |
| `kg21_event_sensor_flow` | `Event` | `environment_id, sensor_scope, native_flow_id` | ONLINE |

Tổng cộng 19 managed index ONLINE, gồm 15 index do constraint sở hữu và 4 index độc lập. Hai LOOKUP index mặc định nằm ngoài số này.

### Kiểm tra ghi và cô lập

Neo4j trả `Neo.ClientError.Schema.ConstraintValidationFailed` cho `Event.record_id`, `Entity.entity_id` và `rel_id` trùng trên từng loại relationship, tổng cộng 15/15 ca. ID khác do role hoặc field path khác được chấp nhận. Mọi transaction thử đều rollback. Graph cuối vẫn 0 node và 0 relationship. Container, network và volume thử nghiệm đã được dọn.

Neo4j vẫn chấp nhận Event hoặc Entity thiếu property trong ca thử rollback. Required properties, hướng cạnh, role, scope và semantics được kiểm ở lớp validator. Uniqueness của `rel_id` áp dụng trong từng relationship type.

## Kết quả hồi quy

- **70/70** test FIX.06A PASS, bao gồm identity key, relationship key, tách scope, uint64 và time consistency.
- Ruff PASS trên ba file Python mới. `git diff --check` PASS.
- Full backend pytest **1.367 PASS, 61 FAIL, 61 ERROR, 13 SKIP và 803 subtest PASS**. Cả 122 ca FAIL/ERROR khớp baseline theo node ID và trạng thái. Không có lỗi mới.

[JSON nghiệm thu và catalog đầy đủ](fix06a_schema_revision_verification.json)
