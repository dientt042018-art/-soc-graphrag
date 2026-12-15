# INT.08A.1 – Graph Schema Specification & Verification

Graph Schema v1 đủ chi tiết để xem xét phê duyệt phạm vi INT.08A.2. P0 đã có căn cứ cho recorded flow, inventory snapshot, participant occurrence và provenance. Canonical identity vẫn phụ thuộc vào scope và bằng chứng định danh. Ma trận đủ 19 Core CQ và 3 Conditional CQ, tất cả đang chờ nghiệm thu bằng graph query. [Đặc tả Graph Schema v1](graph_schema_v1.md)

## Tài liệu và contract đã đối chiếu

- Hồ sơ gốc `SOC_GraphRAG_Ho_so_thiet_ke_4B_sau_4B1.pdf` ngày 02/12/2026, trang 5–7 về CQ và oracle, 8–9 về ngữ nghĩa, 10–11 về modeling/PoC, 12–16 về logical schema, physical schema và handoff. Đã đọc mục Knowledge Graph của bản tổng hợp Word để đối chiếu bối cảnh. PoC 50 assertions là kết quả được báo trong hồ sơ. Không tìm thấy hai file PoC gốc trong các đường dẫn đã kiểm tra để xác minh lại. `ARCHITECTURE_BASELINE.md` và `DECISION_LOG.md` không có trong repository sản phẩm. [Hồ sơ tổng hợp Word](SOC_GraphRAG_Tong_hop_Nghien_cuu_va_Kien_truc.docx)
- `NormalizedEvent` giữ event UUIDv5, environment/source, processing identity, event time ms, payload JSON TEXT, payload SHA-256, mapping/schema references, transform revisions, validation report/digest và graph eligibility. `GraphHandoffItem` chứa event và ordered raw refs. Repository kiểm tính toàn vẹn trong read-only snapshot. Source received time và Kafka receipts tra qua Raw Repository. [INT.07F](int07f_normalized_persistence_report.md) · [INT.07H](int07h_knowledge_graph_handoff_report.md)
- Đã đọc ba mapping draft và class/object liên quan trong compiled OCSF 1.7.0 của workspace. Coverage bên dưới phân biệt kết quả thực tế, khả năng trong schema và hướng mapping còn thiếu. [Compiled schema](../resources/ocsf/ocsf-1.7.0.compiled.json) · [OCSF v1.7.0](https://github.com/ocsf/ocsf-schema/tree/v1.7.0)

## Normalized data inspection

Tái sử dụng verifier Normalization Worker trên SQLite tạm với runtime approval, draft opt-in và Toolkit v0.9.0 thật. Đọc đủ 102 event qua 6 trang INT.07H. Lượt này dùng 137 raw records từ record pack và hai snapshots đầy đủ. INT.07I có 106 READY do workload còn thêm các ca idempotency và restart. SQLite tạm được dọn sau khi đọc. [Nghiệm thu INT.07I](int07i_data_pipeline_acceptance_report.md)

| Nguồn | Raw / READY | Fields quan sát được và ngữ nghĩa | Schema cho phép nhưng mẫu chưa cung cấp |
| --- | --- | --- | --- |
| Suricata Flow | 100 / 100 | OCSF 4001 Network Activity, activity 6 Traffic, type 400106. Hai object `src_endpoint` và `dst_endpoint` có IP ở 100/100, port ở 96/100 ở mỗi đầu. `connection_info.protocol_num` là 6, 17 hoặc 58. `cumulative_traffic.bytes/packets`, `start_time`, `end_time`, `time` có ở 100/100. `time` là EVE report timestamp, flow interval dùng hai trường riêng. `unmapped.suricata_flow_id` là ID tại nguồn. | OCSF còn cho `network_endpoint.uid/interface_uid`, device và actor. Mẫu thiếu các field đó, network scope được xác minh, session identity và device ownership. Direction 0 là mapping constant, không xác nhận hướng lưu lượng hoặc vai trò tấn công. |
| OpenSSH Accepted | 29 / 0 | Mapping draft nhắm OCSF 3002 Authentication, activity 1 Logon. Draft có user name, source IP/port, status success và service sshd. Runtime giữ 29 HOLD vì thiếu producer evidence và trusted year/timezone. | OCSF cho user UID, domain, destination endpoint, device và actor. Draft/mẫu chưa chứng minh account realm, UID, destination host hoặc transport tuple đủ căn cứ. |
| Ansible Host Facts | 8 / 2 | OCSF 5001 Device Inventory Info, activity 2 Collect, type 500102. Cả hai snapshots READY có `device.hostname/ip/mac`, `device.os.name/type_id/version` và `time`. Thời gian là snapshot instant. Sáu fragments bị Parser từ chối. | OCSF Device cho `uid`, `domain`, `interface_uid`. Mẫu thiếu UID ổn định, network scope và thời gian hiệu lực. IP, MAC, hostname và OS là thuộc tính quan sát. |

Source profile/parser evidence và approval giải thích provenance của producer. Approval áp cho binding và parser rule, nên không cấp network scope hoặc canonical entity identity. Normalized handoff bảo toàn ordered raw locator, mapping/schema digests và transform revisions. Rule trace chi tiết theo từng rule cần được đánh giá riêng ở khâu Evidence Access.

Theo shape v1, tập 102 bản ghi cho oracle thiết kế gồm 102 `NormalizedRecord`, trong đó 100 có label `Event`, 202 participant occurrences và 2 `Observation`. Thiếu network scope và device UID khiến các occurrence hiện chỉ có căn cứ cho EntityRef. Đây là số đếm dự kiến từ payload đã kiểm tra, chưa phải số node hay cạnh trong Neo4j.

## Neo4j và giới hạn vật lý

| Kiểm tra | Kết quả |
| --- | --- |
| Cấu hình workspace | `compose.yaml` pin `neo4j:5.26.34`, Bolt host mặc định loopback 7687. Service Compose Neo4j không chạy ở thời điểm kiểm tra. |
| Server thực | Container tạm từ image đã pin, Bolt loopback 17687. `CALL dbms.components()` trả **5.26.34 Community**. Đã xác minh container được dọn. |
| Connection layer | Python **3.12.16**, driver đã cài và lockfile đều **6.4.1**. Dùng `open_driver(Settings)` và `Neo4jDatabase.is_available()`, xác minh Bolt **5.8**, `RETURN 1` đạt. Mật khẩu vận hành nằm trong cấu hình môi trường. |
| Cypher/temporal | `datetime({epochMillis: 1642919141000})` trả `2022-01-23T06:25:41.000000000+00:00`. `SHOW CONSTRAINTS` trả 0 trên database tạm. Chỉ chạy truy vấn đọc. |
| DDL ứng viên | Đã đối chiếu node/relationship property uniqueness, range index và backing index với tài liệu Neo4j 5. Application đảm nhiệm required properties, dtype, role/endpoint shape và scope. DDL chưa áp dụng và chưa nghiệm thu trên server. |

Tài liệu 6.x hỗ trợ kết nối tới Neo4j 5.x. Community hỗ trợ uniqueness cho node/relationship, còn existence, type và key constraints là tính năng Enterprise. `IF NOT EXISTS` cần kèm kiểm definition sau khi chạy ở milestone kế tiếp. [Neo4j Python driver](https://neo4j.com/docs/python-manual/current/install/) · [Cypher 5 constraints](https://neo4j.com/docs/cypher-manual/5/constraints/syntax/) · [Cypher 5 temporal values](https://neo4j.com/docs/cypher-manual/5/values-and-types/temporal/)

## Quyết định đề xuất và điểm ảnh hưởng

| Mức | Mâu thuẫn hoặc rủi ro | Xử lý trong schema v1 và điều kiện tiếp theo |
| --- | --- | --- |
| Cao | 4B.5 dùng JSONL locator và outbox làm điểm bàn giao. INT.07F/H dùng SQLite-only và scoped read. | Record ID truy trực tiếp SQLite để lấy normalized bytes, report và ordered raw refs. Đồng bộ và recovery chuyển sang INT.08E. Graph Outbox đầy đủ là tùy chọn. Cursor hiện hành phục vụ duyệt tập cố định. |
| Cao | Label Event chung có thể đếm inventory hoặc finding như hoạt động. Payload trùng có thể làm mất record identity. | Dùng `NormalizedRecord` và chỉ gắn `:Event` cho recorded activity. Giữ UUIDv5 từ handoff, đếm distinct record ID theo đúng grain. Co-reference cần policy và evidence riêng. |
| Cao | IP, MAC, hostname, username hoặc PID có thể trùng hoặc tái sử dụng. Ghép theo source mặc định cũng chặn cross-source có căn cứ. | Dùng EntityRef trước, canonical keys dùng environment, namespace, network scope khi cần, và evidence đã được phê duyệt. Hai nguồn READY hiện tại chưa đủ để chứng minh join. |
| Cao | Direct participant links song song với EntityRef có thể làm đếm trùng hoặc bất nhất vai trò. | Chọn một đường participant qua EntityRef rồi resolve tùy điều kiện. Dùng occurrence key gồm role/path/index. Đường observation đọc nhận định và không thuộc phép đếm participant. |
| Cao | Timestamp thiếu của OpenSSH, EVE report time khác flow interval, và Ansible snapshot thiếu valid time. | Giữ riêng các vai trò thời gian, chuẩn UTC/ms. Thiếu time bắt buộc giữ ngoài projection. Sắp timeline theo time rồi ID. Bảo toàn khác biệt giữa observation instant và valid interval. |
| Trung bình | Tạo một Observation cho mọi thuộc tính hoặc Context cho mọi key có thể tăng đồ thị và gây diễn giải sai correlation. | Một Observation theo profile inventory, giữ flow trên record và ref. Context và reported items cần dữ liệu/profile cụ thể. |
| Trung bình | Một số lớp nghiên cứu đặt rộng hơn workload tích hợp như Process, Account và Alert. | Giữ semantic shape mở rộng. Hoãn physical schema và projection của chúng tới khi coverage, resolution và oracle đủ. 0 finding record trong mẫu. |
| Trung bình | GraphRAG có thể diễn giải missing/UNKNOWN thành vắng mặt, gán độ tin cậy của Toolkit thành độ tin cậy của sensor hoặc gán nhân quả. | Evidence access trả coverage/scope, origin và resolution riêng. Chỉ kể kết quả trong scope đã kiểm tra; dẫn normalized/raw evidence cho các khẳng định. Kiểm CQ bằng oracle độc lập trước khi dùng trong GraphRAG. |

So với 4B.5 trang 12–13, `HAS_OBSERVATION` bắt đầu từ bản ghi cung cấp bằng chứng. V1 mở `REFERS_TO` từ Observation tới cùng EntityRef mà record sử dụng. Cách này duy trì một locator cho snapshot và cho phép đọc thuộc tính qua đường resolution khi có. `Alert` trở thành label bổ sung cho bản ghi finding để các lần cập nhật giữ nguyên grain, trong khi native finding ID hỗ trợ nhóm có scope. V1 giữ tên bảy relationship của 4B.5 và chỉ materialize những cạnh có căn cứ trong profile.

## Điều kiện chuyển sang INT.08A.2

Phạm vi có thể phê duyệt là shape physical Community, stable record ID và namespace/occurrence contract, nguồn chứng cứ SQLite, và timeline UTC. Nghiệm thu kế tiếp cần kiểm DDL idempotent trên Neo4j tạm, kiểm actual definitions và xác nhận các invariants mà uniqueness không đảm bảo. Việc xác định canonical entities hoặc trả lời CQ trên graph đòi hỏi extraction, resolution và query tests sau đó. Policy network scope, lineage từng rule, finding coverage, trusted time và conditional CQ còn mở.

Hai tài liệu Markdown đã qua kiểm tra đường dẫn tương đối, đối chiếu đủ 22 mã/tên CQ với danh mục 4B và kiểm tĩnh 9 tên constraints cùng 2 tên indexes trong DDL ứng viên. Lượt này giữ phạm vi nghiên cứu và đặc tả. Baseline full regression được tham chiếu từ INT.07I.
