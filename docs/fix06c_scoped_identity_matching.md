# FIX.06C — Scoped Identity Matching

## Phạm vi và trạng thái

Bản triển khai resolver chỉ đọc, chưa kết nối projection hoặc synchronization. Baseline: `Graph_Schema_v2.1_KG08R5.md` mục 4–5, 7–8; nghiệm thu FIX.06A và FIX.06B. R.4 đã được nghiệm thu trên Graph Handoff thật: EC.01 9/9, EC.02 22/22 tại ms, EC.03-O 6/6 ứng viên; EC.03/04/05 BLOCKED. FIX.06B ghi nhận 266 Event Preview, 461 occurrence (437 pending, 24 fallback), 3294 kết quả tương quan không đổi. Không suy ra số entity duy nhất từ số occurrence.

Schema và mapping engine lấy từ các gói đã nghiệm thu, SHA-256 chính xác:
- schema_v21.py: `0a4989d676644d09ac1867c03677ce532c5f20961f42aef847fd7d54f07b237a`
- mapping_v21.py: `d6b848abba4af4fcdaed10fd2882725b2c1795f6fd6062ec2b8b0ef5e213c9a4`
- compiled OCSF 1.7.0: `ab3f913a0c94f802b50cfea83514deed7e5da3c83de877647eb06dd28ead99dd`

## Quyết định chính sách

`ObservationPolicy.DISABLED` mặc định. `ObservationPolicy.DS02_OBSERVED_LABEL` là opt-in rõ ràng cho DS.02 Development replay, phiên bản `replay-identity-1.0.0`. Chấp nhận triển khai khả năng biểu diễn nhãn quan sát, không tự kích hoạt production. Người triển khai phải chọn rõ policy khi thử và khi duyệt projection sau này. Chỉ dùng scoped handoff đã kiểm chứng bởi ReplayScopeReader; resolver không xác minh lại source snapshot từ JSON tùy ý. Không thêm metadata, namespace hoặc schema mới.

| Entity | Scope | identity_kind | Điều kiện |
|---|---|---|---|
| IPAddress (Suricata) | sensor_scope | observed_ipv4 / observed_ipv6 | IP canonical, không special IP khi scope yếu |
| IPAddress (SSH/Audit/HTTP) | host_scope | observed_ipv4 / observed_ipv6 | không join với sensor dù partition cùng tên |
| Account | account_observation_scope | observed_username | username case-sensitive; UID không merge |
| Device | host_scope | observed_hostname | chỉ OBSERVED_ON từ /unmapped/openssh_observed_hostname của SSH; không dựng từ archive partition hoặc PAM hostname |
| Domain | sensor_scope | observed_dns_name | DNS canonical hợp lệ theo B; loại placeholder sau canonical |
| URL | không có | không cấp | không đủ resource namespace; giữ fallback |

`SCOPED_IDENTIFIER` đã có ở schema/key serializer nhưng không được resolver replay tạo ra. Namespace có thẩm quyền cần policy và bằng chứng riêng trong tương lai. Hai ngữ nghĩa không dùng chung key. Không đồng nhất Account Label với tài khoản thực, hostname với thiết bị vật lý, IP với thiết bị, hay domain với cùng DNS view toàn cục.

## Cách dùng

```python
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.resolution_v21 import (
    ObservationPolicy, ScopedIdentityResolver,
)
engine = GraphMappingEngine(
    repo_root / 'resources/graph_mappings',
    repo_root / 'resources/ocsf/ocsf-1.7.0.compiled.json',
)
resolver = ScopedIdentityResolver(engine, policy=ObservationPolicy.DS02_OBSERVED_LABEL)
# item lấy từ ReplayScopeReader.read_graph_events(), không tự dựng từ JSON.
plan = resolver.resolve(item)
```

`resolve()` chạy FIX.06B mapping qua engine đã pin, sau đó áp dụng scope policy, kiểm canonical, dùng `schema_v21.entity_id()` và `relationship_id()` và validate từng entity/edge. Không thực hiện truy vấn Neo4j; không tạo EntityRef. Mỗi plan chỉ chứa các Entity duy nhất trong Event; cùng key ở Event khác cho cùng entity_id. Global MERGE/dedup transaction sẽ do D thực hiện. Cạnh riêng theo record_id, relationship type, field_path, entity_id; qualifiers giữ nguyên. Tất cả kết quả có writable=False. Mapping preview, kể cả projection_version và observations_json (trạng thái extraction), giữ nguyên. `decisions` ghi trạng thái resolution riêng, không nhầm PENDING_RESOLUTION của extraction với kết quả phân giải. FIX.06D phải chuyển quyết định resolution thành projection metadata/observations phù hợp và gán projection version thật; không đưa preview thẳng vào writer. FIX.06E phải pin policy version, scope evidence và fingerprint theo đặc tả.

Missing/rejected scope, candidate fallback và không đủ căn cứ: giữ Event, observed values, reason, không cấp ID/cạnh. Integrity lỗi (payload/validation digest, binding/scope/handoff, sai token, mapping pin) fail closed. Không backfill scope hoặc đọc registry hiện tại. Không gộp fuzzy, dùng LLM, hoặc tìm alias.

## Kiểm thử tại môi trường tạo gói

Python 3.13.5; sử dụng FIX.06A/B đã nghiệm thu và compiled OCSF thật đúng SHA. 33 test mới + 59 mapping + 70 schema = 162 PASS. Fixture handoff là synthetic, không phải dữ liệu pipeline thật. Smoke test verifier trên 6 event fixture thuộc 5 class (6 event, 4 entity, 8 cạnh), kiểm được audit key/occurrence và thống kê; không phải kết quả DS.02. Cả 3 file Python compile/import cần thiết PASS. Không có Ruff tại môi trường tạo gói. Chưa chạy full regression, Neo4j, hay 266 event tích hợp. Không ghi đè bất kỳ file production hiện có nào. Số Entity duy nhất và số cạnh thực tế chưa biết.

## Nghiệm thu trên repository Windows

1. Giải nén theo đúng path. So hash 2 file A/B hiện tại; không ghi đè harness Codex đã mở rộng. Chạy `backend\.venv\Scripts\python.exe -m pytest backend/tests/test_fix06c_resolution_v21.py backend/tests/test_fix06b_mapping_v21.py backend/tests/test_fix06a_schema_v21.py -q` (162 test). Ruff 3 file mới; git diff check; full pytest và so 122 node ID/status baseline của FIX.06B (1426 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtest PASS). Không sửa baseline tùy tiện.
2. Thêm `--identity-resolution-output` cho `verify-fix05e.py` bản hiện tại. Import `verify_resolution` từ `scripts/fix06c_resolution_verification.py`, gọi `verify_resolution(reader, environment_id, dataset, output, repo_root=ROOT)` trong block scoped replay trước đóng SQLite tạm. Giữ cả --scope-plan, --correlation-output, --graph-mapping-output. Không thay bản harness bằng bản cũ. Dùng 266 raw DS.02 thật, 17 binding, OCSF Toolkit thật, archived snapshot và actual normalized storage.
3. Verifier độc lập đối chiếu từng occurrence, key serializer, scope matrix, decision, role, pointer, qualifiers. Kiểm explicit policy và mặc định disabled, deterministic replay, global duplicate key, không cấp authoritative namespace, không promote fallback. Đối chiếu 266 event, 461 occurrence với baseline; không ép số node duy nhất. Báo thống kê số Entity theo type, semantics, số cạnh theo role, số Event không cạnh, shared Entity, multi-source-ID/multi-producer Entity, weak components. `linux_auth` và `linux_audit` là hai producer group (mapping prefix). Các thống kê chỉ là projection plan, chưa phải dữ liệu Neo4j. Tính exact pair parity từ event properties và giữ nguyên 31 identifier match, 6 observation candidates, strict blocked rules; ground truth sau predictions. Không xem observed join là identity truth hoặc precision tổng thể.
4. Ghi `docs/fix06c_scoped_identity_matching_report.md`, `docs/fix06c_scoped_identity_matching_verification.json` và JSON audit từ --identity-resolution-output. Giữ nguyên main DB, v1, pipeline, mapping, schema; không ghi Neo4j, không commit. Nêu lỗi, giới hạn và mọi sửa verifier. Kiểm kết quả thật trước D.
