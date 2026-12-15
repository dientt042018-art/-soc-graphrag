# INT.08B – Entity Extraction

**PASS.** Hai profile OCSF đã trích xuất đủ **202 EntityCandidate và 2 inventory observations** từ **102 normalized records READY**. Kết quả từng candidate đã được đối chiếu với payload và ổn định qua hai lượt đọc handoff. [Thiết kế INT.08](graph_schema_v1.md#entity-extraction-handoff)

## Contract

`extract_entities(GraphHandoffItem) -> ExtractionResult` là hàm thuần. Nó kiểm graph eligibility, UUIDv5, processing identity, environment/source, payload SHA-256, schema pin OCSF 1.7.0, mapping target và ordered raw provenance. Raw references được đối chiếu scope, ID, ordinal, digest format và adaptation pointer bằng metadata trong handoff. INT.07H chịu trách nhiệm xác minh raw evidence với SQLite trước khi bàn giao.

Kết quả giữ record/environment/source, mapping/schema reference, profile version, candidates, optional inventory observation, role-assignment certainty và diagnostics. Mỗi candidate có stable ref ID, kind, role, object path, ordinal và typed hints với JSON Pointer riêng. Hints có origin `normalized`. Observation inventory mang origin ngữ nghĩa `source_reported`, sử dụng snapshot time UTC từ `/time` và trỏ về cùng inventory subject ref. `is_src_dst_assignment_known` có thể giữ cả giá trị `false` nếu payload nêu rõ. Payload của lượt thực tế thiếu trường này.

Tái sử dụng `EntityKind`, `ParticipantRole`, `OriginKind`, `normalized_record_id()`, `entity_ref_id()`, `observation_id()` của INT.08A, JSON Pointer của normalization và `read_json_object()` của CDM Core. Trong các thành phần CDM Core liên quan trực tiếp, tìm thấy parser JSON, mapping contracts và transforms chuẩn hóa scalar. Entity extraction P0 được triển khai ở module Knowledge Graph. Graph Schema validator được dùng trong unit fixtures để kiểm shape dự kiến.

## Profile selection

| Profile v1.0.0 | Class / activity | Mapping đã đối chiếu | Quy tắc |
| --- | --- | --- | --- |
| `ocsf.network_activity.traffic` | 4001 / 6 | `suricata.flow@0.2.0` | Hai occurrence từ `/src_endpoint` và `/dst_endpoint`. Endpoint yêu cầu IP, port nguyên 0–65535 và TCP, UDP hoặc SCTP. IP hợp lệ thiếu tuple cho IPAddress candidate. Port có mặt mà tuple thiếu điều kiện vẫn là hint chưa dùng. |
| `ocsf.device_inventory.collect` | 5001 / 2 | `ansible.host_facts@0.1.0` | Một subject từ `/device`. Giữ UID, hostname, IP, MAC, domain hoặc interface UID khi có. Giữ tối đa một inventory observation cho snapshot có thuộc tính hữu ích. |

Chọn theo schema pin, class/activity và mapping ID/version/SHA-256 đã duyệt. Hai digest của cùng mapping chỉ tương ứng biến thể LF và CRLF đã tính trước. Mapping digest lạ hoặc class/activity chưa hỗ trợ trả `UNSUPPORTED_PROFILE`. Source name và producer name nằm ngoài tiêu chí dispatch. Unit fixture chứng minh hai source UUID có cùng mapping semantics dùng một profile.

| Trạng thái | Diagnostics và hành vi |
| --- | --- |
| `EXTRACTED` | Đầy đủ theo profile. IPv6-ICMP thiếu port theo ngữ nghĩa và inventory thiếu UID có thể đầy đủ. |
| `PARTIAL` | `MISSING_PARTICIPANT`, `INVALID_PARTICIPANT`, `MISSING_FIELD`, `INVALID_FIELD`, `NO_IDENTITY_HINTS` hoặc `NO_OBSERVATION_DATA`. Có thể trả evidence hợp lệ còn lại. Kết quả thiếu toàn bộ participant vẫn là PARTIAL. |
| `UNSUPPORTED_PROFILE` | Input có provenance hợp lệ, mapping/class/activity nằm ngoài tập profile đã duyệt. |
| `INVALID_INPUT` | Ineligible, identity/scope/schema/mapping/provenance không hợp lệ, digest khác hoặc JSON/time lỗi. Kết quả dừng trước khi tạo candidate. |

## Kiểm chứng trên dữ liệu thật

Verifier tái sử dụng Normalization Worker, SQLite tạm, runtime approval và Toolkit v0.9.0 thật. Nó xác nhận 29 OpenSSH HOLD và 6 Ansible fragments FAILED đều thiếu normalized event ID. Phân trang INT.07H trả đúng toàn bộ 102 READY IDs. Mỗi candidate được đối chiếu value, locator, role, ordinal, tuple evidence và ref ID. Verifier đồng thời đối chiếu subject, UTC time, attributes và locators của observation. SQLite logical snapshot khớp trước và sau extraction. Kết quả lần đọc thứ hai bằng lần đầu.

| Profile | Records EXTRACTED | `source_endpoint` | `destination_endpoint` | `inventory_subject` | Endpoint | IPAddress | Device | Observations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Network Activity | 100 | 100 | 100 | 0 | 192 | 8 | 0 | 0 |
| Device Inventory | 2 | 0 | 0 | 2 | 0 | 0 | 2 | 2 |
| Tổng | 102 | 100 | 100 | 2 | 192 | 8 | 2 | 2 |

110 Endpoint occurrences dùng TCP, 82 dùng UDP. Tám IPAddress occurrences đến từ bốn IPv6-ICMP flows. Số này được suy ra bằng kiểm protocol và port từng payload trong verifier. Lượt thật có 0 diagnostics, 0 PARTIAL, 0 canonical Entity và 0 graph writes. SCTP, input malformed và fallback một phần được kiểm bằng fixture tổng hợp.

### Ví dụ ExtractionResult thực tế

Các trích đoạn dưới đây giữ locator và ID của một lượt SQLite tạm. Một lần tái tạo dữ liệu với processing identity khác có thể cấp record ID khác.

| Record | Trích đoạn kết quả |
| --- | --- |
| Suricata `44386cae-be93-546f-9a50-c32b1be82d5b` | `EXTRACTED`, profile `ocsf.network_activity.traffic@1.0.0`. Hai Endpoint candidates role `source_endpoint` và `destination_endpoint`. Ref nguồn `8db472ac77c421c55783a297cd022db6a182203d8f283ffb5f16bc03560cc24c` giữ `172.19.130.4` ở `/src_endpoint/ip`, `47193` ở `/src_endpoint/port`, protocol `17` ở `/connection_info/protocol_num`. Ref đích giữ `172.19.128.1:53` từ `/dst_endpoint`. |
| Ansible `c26379f3-3dfa-5c48-ba07-da10c9de4c8c` | `EXTRACTED`, profile `ocsf.device_inventory.collect@1.0.0`. Device candidate role `inventory_subject` có ref `093dd0f4626d07ee2ccf3e67c8857eefcf6842435f583c35c3a077dac0cb26b0` ở `/device`, gồm hostname `davey-mail`, IP `192.168.231.56` và MAC `fa:16:3e:30:e6:7c` với locator riêng. Observation cùng subject giữ Debian `9.11`, type ID `200` và time `2022-01-25T06:55:24Z` từ `/time`. |

## Kiểm thử và file

| Kiểm tra | Kết quả |
| --- | --- |
| Unit/contract pytest | 51 PASS |
| Verifier dữ liệu thật | PASS với Toolkit thật và SQLite tạm |
| Full backend regression | 1.225 PASS, 786 subtest PASS, 0 FAIL, 0 SKIP. Một cảnh báo deprecation từ Starlette TestClient. |
| Ruff check và format | PASS |

Full regression bật fixture RussellMitchell và ca Neo4j tạm hiện có của INT.08A.2. Lượt extraction dữ liệu thật chạy độc lập với Kafka, Simulator, HTTP Gateway và Neo4j.

- Tạo `backend/src/soc_graphrag/modules/knowledge_graph/extraction/{__init__,models,profiles,service}.py`.
- Tạo `backend/tests/test_entity_extraction.py` và `scripts/verify-entity-extraction.py`.
- Cập nhật `docs/graph_schema_v1.md`, `docs/roadmap.md` và báo cáo này.

## Chạy lại

```powershell
uv run --project backend --locked python -B scripts/verify-entity-extraction.py --allow-draft --sample "D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl" --archive "D:\CDM5\russellmitchell_no-pcaps.zip"
```

Verifier dựng dữ liệu normalized trong SQLite tạm bằng kiểm định thật, sau đó extraction chỉ đọc handoff. Lượt nghiệm thu hiện tại dùng hai profile trên, object paths cố định và occurrence index 0. INT.08C nhận candidate kinds, observed hints và locators để đánh giá evidence/identity scope. Người gọi tiếp tục dùng record ID để truy nguyên payload và raw provenance.
