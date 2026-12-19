# FIX.06D — Direct Graph Projection v2.1

## Phạm vi và quyết định

Căn cứ: KG.08R.5, FIX.06A/B/C đã nghiệm thu, đặc biệt `fix06c_scoped_identity_matching_report.md` và `fix06c_scoped_identity_matching.md`. Kết quả C trên DS.02: 266 Event, 66 Entity (33 IP,16 Account,12 Domain,5 Device), 437 cạnh; 24 fallback. 54 shared Entity, 4 multi-producer Entity, 9 isolated Event, 31 weak components, largest 84. Đây là baseline để so sánh projection, không phải graph đã tồn tại.

D triển khai writer **snapshot DS.02 cô lập**: toàn bộ snapshot trong một Neo4j managed transaction, graph ban đầu phải trống hoặc khớp chính xác snapshot. Không dùng graph v1, không cập nhật Registry hoặc SQLite, không bật production. Không tạo marker node hay thêm schema/edge types. Thiết kế cố ý giới hạn: không hỗ trợ append từng lô hay xóa/reconcile stale edge; snapshot khác bị từ chối nguyên vẹn. FIX.06E phải triển khai incremental reconciliation, durable intent, retry/ACK, recovery, version/target pinning, và xử lý các test baseline ảnh hưởng sync. Không dùng writer này như worker production hoặc cho 730.082 Research record. Không có lock liên tiến trình: operator phải bảo đảm exclusive target, không có writer khác, không thay đổi DDL đồng thời. Không có cơ chế tự chứng minh một instance là test; cần kiểm soát container/volume/credential bằng operator.

## File mới

- `backend/src/soc_graphrag/modules/knowledge_graph/projection_v21.py`: builder từ trusted ScopedGraphHandoffItem, kiểm chứng từng occurrence, final properties, fingerprint, guard catalog, atomic Cypher writer, exact readback.
- `backend/tests/test_fix06d_projection_v21.py`: test builder và transactional driver double, không phải test Neo4j thật.
- `scripts/fix06d_projection_verification.py`: hook nghiệm thu live Neo4j từ harness hiện tại; đối chiếu với C, rollback probe, commit, replay, conflict rejection, readback, tương quan từ graph properties.
- `docs/fix06d_direct_graph_projection.md`: tài liệu này.

Không ghi đè file hiện có. Hash các source đã đối chiếu với nghiệm thu A/B/C:

| File | SHA-256 |
|---|---|
| schema_v21.py | `0a4989d676644d09ac1867c03677ce532c5f20961f42aef847fd7d54f07b237a` |
| mapping_v21.py | `d6b848abba4af4fcdaed10fd2882725b2c1795f6fd6062ec2b8b0ef5e213c9a4` |
| resolution_v21.py | `c88e2cef1341841eb90640be9997d2a9f4dfe1c2c5cebfa0645a9d56eb08964c` |
| compiled OCSF | `ab3f913a0c94f802b50cfea83514deed7e5da3c83de877647eb06dd28ead99dd` |
| v2.1.cypher | `8724bfe1b928ed124e4842959b622a3823f6d2be2905396c953974e850abb3e8` |

## Contract

`build_snapshot(items, engine, target)` gọi resolver C với opt-in DS02_OBSERVED_LABEL, không nhận ResolutionPreview bên ngoài. Input phải đến từ ReplayScopeReader trên SQLite đã commit; builder không tự xác minh raw bytes hay archived source snapshot lần nữa, không nhận JSON bên ngoài làm trusted handoff. Chỉ nhận VERIFIED_REPLAY_SCOPE đúng environment/provenance target. Missing/rejected scope bị từ chối ở writer replay-only này; policy chung giữ Event/fallback khi thiếu scope vẫn ở B/C. Các fallback occurrence trong verified Event được giữ nguyên, không tạo cạnh. Mỗi Event có đúng một record_id, mỗi entity key có một row, mỗi rel_id riêng; duplicate input/conflict fail closed.

`_final_event` đối chiếu các candidate, quyết định, edge và entity bằng role, pointer, observed/canonical value, qualifiers, ID và validator. Không sửa preview gốc. `observations_json` chuyển trạng thái candidate sang RESOLVED_OBSERVED_LABEL hoặc FALLBACK_ONLY; giữ `extraction_status`, `extraction_reason`, reason cuối, ID chỉ với resolved. Context/diagnostic không biến thành cạnh. Gán `projection_version=replay-projection-2.1.0`. `normalized_lineage_sha256` pin payload, validation report, raw reference JSON, mapping/schema, graph mapping, replay policy/version, scope status/reason/tokens/provenance và snapshot proof (binding/client/record/digest). Đây là digest lineage xác định theo contract D, không phải attestation chữ ký hoặc hash của toàn bộ NormalizedEvent fields. `projection_fingerprint` hash final event (trừ fingerprint) + labels + entity/edge rows; snapshot fingerprint hash toàn bộ sorted event/entity/edge rows. UTC datetime canonical ISO ms, map keys sorted, no NaN. Không tuyên bố fingerprint giống giữa hai lần ingestion độc lập nếu archived lineage khác.

`project_snapshot(driver, items, engine, target)` tự build lại snapshot, không dùng caller-provided plan. `IsolatedReplayTarget` bắt buộc database name/id, environment, provenance digest, allow_isolated_replay=True. Không tự lấy connection từ cấu hình production. Trong transaction, kiểm db.info, Neo4j 5.26.34 Community và đúng 15 constraints/19 managed indexes online (4 độc lập). Đọc tất cả node/edge, bao gồm foreign graph. Graph trống: UNWIND + MERGE Event/Entity bằng canonical IDs, SET toàn bộ properties, tạo Event->Entity edge theo allowlisted type, parameterized values; đọc lại chính xác trước commit. Graph không trống: chỉ ALREADY_PROJECTED nếu toàn bộ graph khớp, không ghi lần hai. Sai database/catalog, foreign/partial/stale graph, property mismatch hoặc lỗi ghi: fail, không ACK. Không xóa hoặc overwrite dữ liệu có sẵn. Neo4j transaction callback tự retry theo driver; commit uncertainty không được chuyển thành success ngoài kết quả driver, FIX.06E xử lý durable intent/recovery. Đọc toàn snapshot và kiểm catalog mỗi lần có chi phí, phù hợp 266 records, chưa đo hiệu năng.

## Nghiệm thu Windows

1. Giải nén 4 file theo path. Kiểm hash A/B/C ở trên. Không ghi đè các verifier hoặc harness Codex đã sửa. Chạy `backend\.venv\Scripts\python.exe -m pytest backend/tests/test_fix06d_projection_v21.py backend/tests/test_fix06c_resolution_v21.py backend/tests/test_fix06b_mapping_v21.py backend/tests/test_fix06a_schema_v21.py -q`. Chạy Ruff ba file Python mới, git diff --check, full pytest so đúng 122 baseline node ID/status (1459 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtest PASS trước D).
2. Khởi tạo container Neo4j `neo4j:5.26.34` riêng, network, volume, credential mới; Bolt loopback port riêng, không chia sẻ volume/chạy writer v1. Xác nhận graph trống, database ID từ `CALL db.info() YIELD id,name RETURN id,name`; áp dụng `resources/graph_schema/v2.1.cypher`, await indexes ONLINE, chạy verifier FIX.06A khi graph còn trống. Không dùng main DB. Lưu ID, catalog, container isolation vào report (không lưu credential).
3. Dùng phiên bản mới nhất `scripts/verify-fix05e.py` có --scope-plan, --correlation-output, --graph-mapping-output, --identity-resolution-output. Thêm --projection-output và các tham số test target rõ ràng (URI, db name/id, user, opt-in, password qua environment). Không replace harness. Sau pipeline, trong block `ReplayScopeReader` thật trước đóng SQLite tạm, gọi (ví dụ `plan` là ScopePlan thực tế và `reader` là reader hiện có):

```python
from neo4j import GraphDatabase
from soc_graphrag.modules.knowledge_graph.projection_v21 import IsolatedReplayTarget
from fix06d_projection_verification import verify_projection

# test_* lấy từ tham số riêng, password từ environment; không có mặc định production.
target = IsolatedReplayTarget(
    database=test_database,
    database_id=test_database_id,
    environment_id=str(plan.environment_id),
    provenance_sha256=plan.provenance_sha256,
    allow_isolated_replay=explicit_test_opt_in,
)
with GraphDatabase.driver(test_uri, auth=(test_user, test_password)) as driver:
    result = verify_projection(reader, plan.environment_id, dataset, projection_output,
                               repo_root=ROOT, driver=driver, target=target)
```

Helper kiểm full 266 record coverage từ provenance pin, không đọc GT lúc build. Trước ghi thật có rollback probe: ghi đủ snapshot trong managed transaction rồi ném sentinel exception, sau đó xác minh graph trống. Ghi thật và đọc lại graph ở transaction khác; replay đảo thứ tự không ghi trùng; test wrong database ID và subset conflict giữ graph không đổi. Helper yêu cầu instance trống lúc bắt đầu; nếu lỗi sau commit, giữ báo cáo lỗi và dọn riêng instance test, không chạy lại trên graph cũ như lần đầu. Không nới điều kiện để ép PASS. Nếu API của verifier B/C hiện tại khác bản đã lưu, điều chỉnh hook tương thích có ghi lại diff, không thay đổi logic B/C. Pair parity sử dụng R.4 engine trên properties đọc từ Neo4j, chưa phải truy vấn Cypher correlation tối ưu hay GraphRAG.

4. Báo cáo 266 Event/66 Entity/437 cạnh, toàn bộ labels, properties và ID exact readback; 0 EntityRef/Endpoint/foreign nodes, 24 fallback và 9 isolates. So event ID set với KG.08R.4/C, entity/relationship ID với C audit; các count/ID ở đây là baseline đã đo, nếu khác phải điều tra. 31 components, 84 largest, 54 shared, 4 multi-source/producer. EC.01 9/9, EC.02 22/22, EC.03-O 6/6 candidate; 3294 pair outcomes equal; EC.03/04/05 BLOCKED. Kiểm SQLite row counts không đổi, zero graph_projection_state/graph_sync_job_items, scope, warning, replay ALREADY_STORED và integrity.
5. Ghi `docs/fix06d_direct_graph_projection_report.md`, `docs/fix06d_direct_graph_projection_verification.json`, `docs/fix06d_projection_readback_audit.json` (hook output). Dọn riêng container/network/volume test sau khi thu evidence; không đụng v1/main. Không commit, không triển khai E. Nêu timeout/retry nếu có, không coi chạy lại thành chứng minh recovery.

## Kết quả tại môi trường tạo gói

Python 3.13.5, actual A/B/C module và compiled OCSF đúng hash. 27 test D + 162 test A/B/C = 189 PASS. 3 file Python compile PASS, verifier import PASS. Handoff fixture synthetic, driver double kiểm branching/rollback simulation, không thực thi Cypher thật. Không có Neo4j driver/server hoặc Docker/Ruff tại đây. Chưa chạy full regression, dataset tích hợp, DDL/transaction live, hay đo hiệu năng. Chờ Codex nghiệm thu thực tế; không tuyên bố đã tạo 332 nodes trên Neo4j.
