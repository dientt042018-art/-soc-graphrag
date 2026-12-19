# INT.09E — Báo cáo nghiệm thu Graph Explorer

**Kết luận PASS.** Explorer chạy chỉ đọc trên [127.0.0.1:8010](http://127.0.0.1:8010/explorer/) với SQLite và Neo4j hiện có. API cung cấp sáu thao tác typed, giữ nguyên Evidence Bundle v1. Inspector dùng INT.09D để kiểm chứng lineage. Raw log chỉ tải khi người dùng chỉ định ordinal.

## File bàn giao

- `backend/src/soc_graphrag/api/graph_explorer.py` kiểm tra request loopback và điều phối sáu thao tác.
- `frontend/graph-explorer/index.html`, `styles.css` và `app.js` triển khai ba vùng Search, Knowledge Graph và Evidence Inspector.
- `frontend/graph-explorer/graph-data.mjs` áp dụng giới hạn hiển thị và giữ nguyên ID/cạnh đã xác minh.
- `frontend/graph-explorer/vendor/cytoscape-3.33.1.min.js` và `LICENSE.cytoscape.txt` cung cấp Cytoscape.js 3.33.1 local cùng MIT license.
- `scripts/run-graph-explorer.py` khởi chạy với target, dataset và policy pin phía server.
- `backend/tests/test_int09e_graph_explorer.py` và `frontend/tests/graph-explorer.test.mjs` kiểm thử API, fixture và giới hạn đồ thị.
- `scripts/verify-int09e-graph-explorer.py` đối chiếu HTTP thực tế với baseline Development. `scripts/verify-int09e-browser.mjs` chạy smoke test Chrome.
- `docs/int09e_graph_explorer.md` chứa thiết kế, hướng dẫn chạy và lệnh kiểm chứng. Báo cáo và JSON nghiệm thu đi kèm.

Mã INT.09A–D vẫn khớp SHA-256 của 17 file theo trạng thái sau FIX.08A.

## Kiểm thử

| Kiểm tra | Kết quả |
| --- | --- |
| INT.09E | 25/25 pytest và 5/5 Node test PASS |
| INT.09A–D | 80/80 PASS |
| Focused regression | 424/424 PASS |
| Full backend | 1.696 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtest PASS |
| Bốn verifier A–D và verifier HTTP E | 5/5 PASS |
| Chrome headless thực tế | PASS |
| Ruff và Git whitespace | PASS |

Cả **122/122** lỗi baseline khớp node ID và trạng thái FAIL/ERROR. Không có lỗi mới, lỗi biến mất hoặc đổi trạng thái. Full pytest trả mã 1 với các lỗi baseline đã biết. Các bài kiểm thử ghi dữ liệu dùng fixture riêng. Các test yêu cầu container Neo4j mới giữ trạng thái SKIP như baseline.

Chrome đã kiểm chứng tìm Event và Entity, tải cạnh xác minh, mở rộng Entity, normalized JSON, raw log opt-in, traceability và tương quan. Bốn request đồng thời đều trả kết quả hợp lệ và không có request ngoại mạng. Kiểm thử Node xác nhận guard 100 node và 200 cạnh từ chối cả tập bổ sung khi vượt giới hạn, giữ nguyên ID và giữ correlation ngoài tập cạnh.

## Live và bảo toàn trạng thái

- Verifier HTTP khớp tập 266 Event ID và fingerprint, cùng 66 Entity ID. Đã kiểm tra Event thật ở cả năm lớp 2004, 3002, 4001, 4002 và 4003, gồm raw opt-in, provenance và SHA-256.
- Inspector D tái tính 266 lineage hash. Cả 266 bản ghi có `VERIFIED_REPLAY_SCOPE`. Tương quan khớp chính xác tập 37 cặp baseline, gồm EC.01 = 9, EC.02 = 22, EC.03-O = 6 ứng viên quan sát. EC.03, EC.04 và EC.05 vẫn BLOCKED.
- **`durable_state_preserved = true`**. SQLite giữ 266 raw, 266 normalized, 267 receipt và 0 quarantine. Neo4j giữ 266 Event, 66 Entity, 437 relationship, 266 ACK và 0 pending. Logical digest, graph membership/properties, migration catalog, runtime policy và 13 module pin khớp trước và sau.

## Sai lệch và giới hạn

Verifier B ban đầu gặp `SyncBlocked` vì chạy song song với lượt đọc HTTP trên cùng target. Lượt chạy tuần tự sau đó đạt. Explorer tuần tự hóa query trong tiến trình và vẫn tạo reader riêng mỗi request. Do kênh trình duyệt tương tác không mở được localhost, smoke test dùng Chrome đã cài ở chế độ headless. Lượt TestClient đầu bị treo trong sandbox mặc định. Lượt fixture riêng có loopback thay thế đạt 25/25. Starlette có cảnh báo deprecation cho TestClient.

Explorer phục vụ phát triển local. Traceability xác minh tính nhất quán của chuỗi bằng chứng trong phạm vi kiểm tra. EC.03-O vẫn chỉ là ứng viên quan sát. Dữ liệu chính, schema, migration, Docker và runtime policy được giữ nguyên. Không commit và không bắt đầu INT.10.

[Thiết kế và hướng dẫn chạy](int09e_graph_explorer.md) · [JSON kiểm chứng](int09e_graph_explorer_verification.json)
