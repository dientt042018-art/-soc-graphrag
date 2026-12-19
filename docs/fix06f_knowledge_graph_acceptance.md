# FIX.06F — Knowledge Graph Acceptance & Evidence Retrieval v2.1

## 1. Scope and status

Căn cứ Graph_Schema_v2.1_KG08R5.md, mục 8, 10–11, nghiệm thu FIX.06A–E và KG.08R.4. Đối chiếu hai file readback audit D/E đã cung cấp: tập Event/Entity/Relationship ID, topology và correlation report bằng nhau. Baseline DS.02 Development: 266 Event, 66 Entity OBSERVED_LABEL, 437 cạnh, 24 fallback, 9 Event cô lập, 31 weak components, 84 node thành phần lớn nhất, 54 shared Entity, 4 multi-producer Entity. E đã kiểm sáu lô, 18 ACKED và hard-kill giữa commit/ACK trên Neo4j thật. Không coi graph thử nghiệm đã dọn là graph đang tồn tại.

F cung cấp API Python truy xuất bằng chứng và hook nghiệm thu live. Không thay A–E, không thay schema/identity, không bật worker production, không phát triển LLM/hypothesis engine. Chỉ chạy trên target DS.02 độc quyền, đã đồng bộ/ACK, tối đa 266 Event. Chưa đo Research scale, chưa so thực nghiệm với graph v1, chưa có ground truth danh tính để đo false merge/split. Vì vậy phạm vi nghiệm thu đề xuất là bounded query acceptance, không phải toàn bộ gate T12 hoặc hệ thống SOC hoàn chỉnh.

## 2. File mới

- `backend/src/soc_graphrag/modules/knowledge_graph/retrieval_rules_v21.py`: promote lõi rule R.4 (`get` đến `compare_ssh_audit`, MAPPINGS/PROTOCOL/AUDIT_TYPES) và `correlation_view` của B vào backend, không đọc dataset/ground truth. Giữ bản cũ làm oracle độc lập; test AST đối chiếu function/class. Không tự đổi ngưỡng ±2000ms hoặc semantics. Nếu phiên bản verifier thực tế có thay đổi logic, dừng và review.
- `backend/src/soc_graphrag/modules/knowledge_graph/retrieval_v21.py`: EvidenceReader (read-only) với query template cố định, parameters, kiểm target/catalog A/D, kiểm schema và scope kết quả, pagination và retrieval rules.
- `backend/tests/test_fix06f_retrieval_v21.py`: 24 test, actual A–D builders và scripted driver; không phải Cypher interpreter.
- `scripts/fix06f_kg_acceptance.py`: hook nghiệm thu live. Dùng collect/read của D và thống kê C, service E, oracle R.4, không overwrite harness.
- `docs/fix06f_knowledge_graph_acceptance.md`: tài liệu này.

## 3. EvidenceReader contract

Input `driver`, `IsolatedReplayTarget` từ D. Explicit environment/database ID/provenance, projection version; target ổn định, riêng và đã ACK. Các method chạy execute_read, kiểm catalog và database ID trong transaction. Không cung cấp arbitrary Cypher hoặc API cho LLM trực tiếp. Không kiểm toàn bộ journal/readback ở mỗi call; operator phải bảo đảm đồng bộ xong, một owner, không writer ngoài. Nghiệm thu kiểm exact graph trước/sau queries. Không hứa snapshot consistency giữa các page khi target đang biến động.

```python
from soc_graphrag.modules.knowledge_graph.retrieval_v21 import EvidenceReader
access = EvidenceReader(driver, target)
# Scope/id thực lấy từ graph, không đoán token.
page = access.entities(entity_type='Account', value='jhall', limit=10)
for row in page['items']:
    linked = access.entity_events(row['props']['entity_id'], role='HAS_ACCOUNT')
# Các method này nhận UUIDv5 Event.record_id (không phải dataset record ID dạng path:line).
# event = access.event(event_id)
# answer = access.correlate(alert_event_id, 'EC.01')
```

| Method | Output | Ý nghĩa |
|---|---|---|
| `events(class_uid, source_event_type, source_id, scope, start_ms, end_ms, status_id, observed_ip, observed_account, limit, offset)` | Event rows + truncated + next_offset | Lọc theo class/type/status/nguồn, khoảng thời gian ms inclusive. Observed text search yêu cầu scope; chỉ tìm trên observed arrays đã map, không toàn bộ raw. Không coi cùng IP là cùng device. |
| `entities(entity_type, value, scope, limit, offset)` | Entity rows | Exact canonical stored value, không tự normalize hay fuzzy-match; nếu không truyền scope, trả các identity keys riêng biệt trong env/provenance. |
| `entity_events(entity_id, role, limit, offset)` | Distinct Event rows | Một hop incoming, role filter; không merge occurrence. |
| `event(record_id)` | Event, direct relationship occurrences, target Entity props, observations, raw_reference_pins | Kiểm rel_id, role, scope, qualifier, path và correspondence observation. Không bỏ isolate/fallback. Không tự đọc raw storage qua graph. |
| `correlate(record_id, rule)` | seed, match Events, outcome, reason, rule version, fields, candidate counts | Forward Alert/DNS -> Flow hoặc SSH -> Audit. Không triển khai hướng ngược ở API này; strict EC.03/04/05 BLOCKED. |

Các method list có limit 1..50, offset có giới hạn, fetch limit+1 để biết truncated; deterministic Event sort record_time_ms (unknown cuối), record_id; Entity sort entity_id. Tiếp tục bằng next_offset, không kết luận không có evidence từ trang chưa đọc hết. Chỉ dùng offset khi graph không thay đổi. Bounded one-hop, mỗi detail kiểm tối đa 461 occurrences (giới hạn DS.02); vượt budget fail closed, không trả kết quả thiếu mà giả complete. Không public network API, không tự chạy query do LLM sinh, không BFS nhiều hop trong F.

Correlation query-time: Cypher chọn Flow bằng sensor_scope + native_flow_id + class; SSH candidate theo host_scope + account_observation_scope + time ±2000ms + Audit mapping IDs. Sau đó rule R.4 exact protocol, bidirectional tuple, interval hoặc PID/account/IP/time. Giữ multiple matches, không tự chọn một. Seed thiếu field -> INSUFFICIENT_SEED. Không match trong candidate -> NO_MATCH_IN_RETRIEVED_CANDIDATES, kèm candidate outcome counts (không có nghĩa không có bằng chứng). Query giới hạn 266 candidates, vượt -> exception. `EC.03-O` chỉ observation candidate, không xác minh account, không causal. EC.03/04/05 blocked như trước. Không đọc whole graph/Cartesian product trong runtime correlation. Offline verifier dùng toàn bộ 3294 cặp để làm oracle; **so tập match của query live**, không tuyên bố query live đã phân loại từng cặp bị prefilter.

## 4. Nghiệm thu live

Chạy 24 F + 210 A–E = 234 test, Ruff 4 file Python mới, git diff check. Full regression so baseline E: 1507 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtests; 122 lỗi theo ID/status. Không sửa/xóa test cũ. 14 lỗi sync v1 có traceback setup migration 0001–0009 vs 0010; chưa chứng minh logic v1 PASS. Không coi full suite sạch lỗi. Nếu muốn so v1, phải khôi phục fixture/contract lịch sử trước, không tạo kết quả giả định.

Dùng Neo4j 5.26.34 Community mới, container/network/volume/credential/loopback Bolt port riêng, empty graph và DDL v2.1 đã kiểm catalog. Cùng harness `verify-fix05e.py` bản hiện tại, giữ các hook R.4/B/C/D/E đã chỉnh ở máy người dùng. **Không chạy D/E live write hooks lên cùng target F.** Thêm `--kg-acceptance-output`, `--kg-acceptance-journal` và `--kg-acceptance-baseline` (đường dẫn audit E thực tế). Tái sử dụng explicit target args hoặc khai báo riêng cho F. Chạy 266 raw thật qua pipeline và Toolkit, trước đóng SQLite tạm gọi:

```python
from fix06f_kg_acceptance import verify_kg
result = verify_kg(reader, plan.environment_id, dataset, kg_acceptance_output,
                   repo_root=ROOT, driver=driver, target=target,
                   journal=kg_acceptance_journal, baseline=kg_acceptance_baseline)
```

Tên biến điều chỉnh theo harness thật. `baseline` là `docs/fix06e_sync_readback_audit.json` bản nghiệm thu E (file tải lên có hậu tố (1)). Không dùng baseline tạo graph hoặc truy xuất. `verify_kg` pin SHA các module A–E, DDL; engine kiểm compiled OCSF, mapping. D collect kiểm provenance đúng 266 record IDs. E sync sáu lô vào target trống; reopen service, replay sáu lô; 12 ACKED/0 PENDING (khác 18 của E vì F chỉ chạy hai lượt). Kiểm integrity journal; graph đúng snapshot từ handoff. Kiểm trực tiếp trên Neo4j toàn bộ Event list, class/source/subtype/status, observed IP/account scope (kể cả fallback), Entity lookup theo value/scope, traversal theo mỗi Entity và role, detail từng Event, raw pins và field pointer trên normalized payload, timeline của 9 alert, 60 seed correlation (9 alert,22 DNS,29 SSH), 3 strict blocked. So tập live positive matches với oracle R.4 3294 cặp; chỉ đọc ground truth sau predictions. So E exact ID sets/topology/correlation (không yêu cầu fingerprint xuyên ingestion độc lập giống nhau). Kiểm query không đổi graph và journal. Harness kiểm normalized DB/raw count, integrity/FK, warning 10 DNS, 266 READY/STORED/HANDOFF, 266 VERIFIED_REPLAY_SCOPE và 266 ALREADY_STORED, không ghi v1 state. Nếu discrepancy: ghi rõ và fail; không nới rule hoặc hardcode ID để đạt.

### CQ coverage và giới hạn

CQ01/02: scoped Entity và observed-value list; CQ03: lọc status/subtype (không gộp audit thành login success, mẫu không có SSH failure); CQ04/05: match set EC.01/02; CQ06: candidate only; CQ07/08: blocked; CQ09: timeline scoped; CQ10: DNS occurrence; CQ11: HTTP request/response properties (không bịa URL); CQ12: raw-reference pins, verified handoff, field path (không có endpoint tải raw log mới); CQ13: rule-level evidence status, không đánh giá toàn bộ giả thuyết; CQ14: chưa có GraphRAG. `timing_ms` là wall time gồm catalog/target check, median và max trong lượt nghiệm thu, không phải throughput benchmark hoặc so v1. Báo `live_candidate_counts` và 60 seed status thực tế; không đặt trước candidate count. Các CQ PASS trong JSON chỉ được sinh khi checks tương ứng đạt, giới hạn CQ luôn giữ.

Đầu ra `docs/fix06f_knowledge_graph_acceptance_report.md`, `docs/fix06f_knowledge_graph_acceptance_verification.json`, `docs/fix06f_kg_query_audit.json` từ hook, ghi baseline limitations, mọi sửa harness, live timings, CQ status. Nếu so v1 chưa thực hiện, báo NOT_RUN, không chốt T12 tuyệt đối. Không commit hay khởi động production, dọn chỉ test resources sau thu evidence.

## 5. Runtime readiness sau nghiệm thu

Tạo workspace development riêng với raw storage, normalized SQLite, DS.02 plan/dataset và journal v2.1 **được giữ cùng graph**; không chỉ giữ Neo4j khi SQLite tạm đã bị xóa. Khởi tạo target v2.1 độc lập, DDL đã pin, explicit opt-in replay. Cùng reader/engine/target/journal, `ReplaySynchronization(..., initialize=True)` chỉ khi target trống và journal mới; sau restart dùng cùng journal, `initialize` omitted; `synchronize_reader(reader, service)` on-demand. Kiểm pending null và ACK fingerprint khớp exact readback trước tạo EvidenceReader. Không dùng database main/v1, không copy journal sang target khác, không lưu mật khẩu trong báo cáo. Tiếp tục dùng A–E accepted module. Đây là hướng dẫn setup, chưa cài đặt workspace thật trên D: hoặc đăng ký service tự động. Không chạy Research 730082 records với bound 266. Khi GraphRAG phát triển, gọi các API evidence read-only này, giữ scope/time/role/rule và citations; không đưa graph-only dữ liệu thành kết luận tấn công.

## 6. Kết quả tại môi trường tạo gói

Python 3.13.5, actual A–E source hash đúng nghiệm thu, actual OCSF compiled SHA ab3f913a0c94f802b50cfea83514deed7e5da3c83de877647eb06dd28ead99dd và file_lock từ archive. 24 F + 210 A–E = 234 PASS. AST rule promotion PASS, compiler và verifier import PASS. Fixture synthetic + scripted driver, chưa thực thi Cypher Neo4j thật; không có Neo4j driver/server hay Ruff ở đây. Chưa chạy full regression, 266 integration, CQ live, EXPLAIN/PROFILE, đo timing hoặc v1 comparison. Không ghi đè file hiện có. Chỉ nghiệm thu F khi Codex cung cấp evidence live. Không tuyên bố toàn bộ KG acceptance hoàn tất dựa trên test cục bộ.
