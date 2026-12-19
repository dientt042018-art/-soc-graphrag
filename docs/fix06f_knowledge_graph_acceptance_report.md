# FIX.06F — Nghiệm thu Knowledge Graph và Evidence Retrieval

**PASS trong phạm vi truy xuất có giới hạn trên DS.02.** EvidenceReader đọc trực tiếp graph đã ACK trên Neo4j 5.26.34 Community. Tập match Neo4j khớp oracle R.4. Tài liệu giữ riêng các CQ chỉ có ứng viên, bị chặn hoặc chưa triển khai.

## Source audit

Đã đọc tài liệu FIX.06F và đặc tả Graph Schema v2.1 về query, CQ và acceptance gates. Đối chiếu đủ năm file trong ZIP. SHA-256 của các module A–E, compiled OCSF và DDL v2.1 khớp bản nghiệm thu. Sau khi đưa cách viết `flow_id` về cùng AST với R.4, các hằng số, kiểu Event, hàm rule và `correlation_view` đều khớp AST với implementation đã nghiệm thu. Giữ nguyên điều kiện, thứ tự đánh giá và ngưỡng thời gian.

Harness FIX.05E bổ sung `--kg-acceptance-output`, `--kg-acceptance-journal`, `--kg-acceptance-baseline` và target opt-in tường minh. Các hook trước giữ nguyên. Hook F dùng ReplayScopeReader thật khi SQLite tạm còn mở. D và E không chạy writer trên target của F. Audit FIX.06E chỉ được dùng để đối chiếu kết quả.

Gói có một vấn đề đếm trong verifier. Diagnostic của fallback mang cùng nhãn `FALLBACK_ONLY` với candidate gốc. Lượt live đầu dừng ở kiểm đếm, sau khi đã thực hiện truy vấn. Lượt cuối chỉ đếm candidate occurrence có `extraction_status` theo contract đã lưu, đồng thời báo riêng diagnostic và context. Không thay đổi truy vấn hoặc quy tắc để đạt ngưỡng.

## Graph và runtime readiness

Neo4j mới dùng container, network, volume, credential và Bolt loopback `127.0.0.1:62818` riêng. Database ban đầu trống, ID `7B35AC942839574C9AEB8D038723DD991E74A67911A8B6E2C756D9939FADCE71`. DDL v2.1 và CLI kiểm catalog xác nhận 15 constraint và 19 managed index ONLINE. Catalog giữ nguyên sau nghiệm thu. Tài nguyên thử nghiệm và Journal đã được dọn.

266 bản ghi DS.02 thật đi qua Data Pipeline và Toolkit. Cả 266 READY, STORED, HANDOFF và VERIFIED_REPLAY_SCOPE. Replay storage trả 266 ALREADY_STORED. 10 cảnh báo DNS khớp baseline, SQLite integrity và foreign-key checks PASS.

Initial sweep ghi sáu lô và replay sweep ACK lại sáu lô. Journal có **12 ACKED, 0 PENDING**, integrity PASS. Fingerprint graph đọc lại khớp ACK và snapshot dựng từ chính handoff lượt này. Event/Entity/Relationship ID và topology khớp FIX.06E. Fingerprint giữa hai lần ingestion độc lập có thể khác do archived lineage.

| Chỉ số | Thực tế |
|---|---:|
| Event / Entity / Relationship | 266 / 66 / 437 |
| Fallback occurrence / Event cô lập | 24 / 9 |
| Thành phần liên thông yếu / lớn nhất | 31 / 84 node |
| Shared Entity / multi-producer Entity | 54 / 4 |

Exact readback kiểm ID, label, property, role, scope, provenance và raw-reference pins. EvidenceReader đọc 266 Event detail, bao gồm cả 9 Event cô lập và 24 fallback occurrence. Lượt kiểm tra bao phủ danh sách Event/Entity, pagination, lọc class/nguồn/subtype/status, tra giá trị quan sát theo scope, traversal một hop theo role và cửa sổ thời gian quanh Alert. Snapshot graph và các hàng trong Journal khớp trước và sau truy vấn. SQLite normalized giữ nguyên, không có dòng ACK v1.

## Correlation retrieval

| Quy tắc | Seed thật | Candidate sau prefilter | Match từ Neo4j | Cặp oracle offline |
|---|---:|---:|---:|---:|
| EC.01 Alert–Flow | 9 | 9 | 9/9 | 468 |
| EC.02 DNS–Flow | 22 | 22 | 22/22 | 1.144 |
| EC.03-O OpenSSH–Audit | 29 | 6 | 6/6 ứng viên quan sát | 1.682 |
| Tổng | 60 | 37 | 37 | 3.294 |

37 seed có match và 23 seed không có match trong candidate đã truy xuất. Ground Truth được đọc sau khi hoàn tất prediction. Cypher lấy candidate theo scope và Flow ID hoặc scope và khoảng thời gian, rồi áp dụng rule R.4. Neo4j chỉ đánh giá **37 candidate đã truy xuất**. Oracle offline độc lập đánh giá đủ **3.294 cặp** và cho cùng tập record ID dương tính. EC.03, EC.04 và EC.05 vẫn BLOCKED.

## CQ coverage

| CQ | Kết quả | Phạm vi đã kiểm |
|---|---|---|
| CQ01 | PASS có giới hạn | IP quan sát, explicit scope và traversal một hop |
| CQ02 | PASS có giới hạn | Account label theo observation scope |
| CQ03 | PASS có giới hạn | Lọc status và subtype, không suy Audit là SSH login hoặc bổ sung mẫu SSH thất bại |
| CQ04 / CQ05 | PASS | Tập match live Alert–Flow / DNS–Flow |
| CQ06 | CANDIDATE_ONLY | Sáu cặp OpenSSH–Audit ở mức quan sát |
| CQ07 / CQ08 | BLOCKED | Thiếu network scope và endpoint máy chủ |
| CQ09 | PASS có giới hạn | Timeline quanh Alert trong cùng scope |
| CQ10 | PASS có giới hạn | DNS query và answer occurrence đọc lại |
| CQ11 | PASS có giới hạn | HTTP request/response properties có thật, không dựng URL đầy đủ |
| CQ12 | PASS có giới hạn | 266 raw-reference pins và field path, không bổ sung endpoint tải raw |
| CQ13 | RULE_LEVEL_ONLY | Trả trạng thái theo rule và giới hạn candidate, chưa đánh giá giả thuyết đầy đủ |
| CQ14 | NOT_IMPLEMENTED | Chưa đánh giá compromise bằng GraphRAG |

## Wall time và hồi quy

Số đo dưới đây là wall time mỗi lần gọi EvidenceReader, có tính catalog và target check. Ba rule strict trả BLOCKED mà không truy vấn Neo4j, nằm ngoài bảng timing.

| Method | Số lần gọi | Median (ms) | Max (ms) |
|---|---:|---:|---:|
| `events` | 118 | 22,89 | 270,05 |
| `entities` | 71 | 15,72 | 68,49 |
| `entity_events` | 137 | 17,53 | 118,47 |
| `event` | 266 | 16,03 | 329,12 |
| `correlate` | 60 | 15,98 | 98,18 |

So sánh graph v1 trên cùng workload **NOT_RUN**. Kết quả chỉ xác nhận EvidenceReader hoạt động read-only trên target DS.02 ổn định đã ACK. Chưa đo Research scale hoặc false merge/split theo ground truth danh tính.

**24/24 FIX.06F**, **210/210 FIX.06A–E**, Ruff trên bốn file Python và `git diff --check` đều PASS. Full pytest có **1.531 PASS, 61 FAIL, 61 ERROR, 13 SKIP và 803 subtest PASS**. Cả 122 lỗi khớp baseline FIX.06E theo node ID và trạng thái. Không sửa hoặc vô hiệu hóa test baseline.

Không ghi database chính, không kích hoạt production worker và không triển khai GraphRAG.

[JSON kiểm chứng và catalog](fix06f_knowledge_graph_acceptance_verification.json) · [Audit truy vấn và từng seed](fix06f_kg_query_audit.json)
