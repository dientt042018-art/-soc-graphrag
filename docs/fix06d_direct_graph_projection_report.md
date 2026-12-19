# FIX.06D — Nghiệm thu Direct Graph Projection

**PASS trên Neo4j 5.26.34 Community cô lập.** Dữ liệu đọc lại khớp snapshot mong đợi về toàn bộ ID, label, hướng cạnh và property. Không có lỗi pytest mới ngoài 122 lỗi baseline.

## Source audit và phạm vi

Đã đối chiếu bốn file trong ZIP với working tree. Projection engine, test và tài liệu gốc khớp từng byte. Verifier chỉ bổ sung đối chiếu ID/property với FIX.06C, kiểm tra raw-reference và scope provenance, xác nhận đúng nguyên nhân từ chối, cùng việc sắp xếp import. Schema, Mapping, Resolution, compiled OCSF và DDL v2.1 khớp SHA-256 đã nghiệm thu. Data Pipeline, schema v1 và synchronization v1 được giữ nguyên, gồm compatibility pin v1.

Harness hiện tại bổ sung `--projection-output`, các tham số target và opt-in tường minh. Các tùy chọn scope, correlation, graph mapping và identity resolution vẫn giữ nguyên. Harness gọi live verifier bằng `ReplayScopeReader` khi SQLite tạm còn mở. URI, database ID, user và credential thử nghiệm được cấp riêng. Password được truyền qua biến môi trường dành riêng cho verifier.

## Neo4j thực tế và kiểm tra ghi

Instance dùng image `neo4j:5.26.34`, Bolt loopback `127.0.0.1:54670` và database `neo4j` có ID `9957A47E01DF366ED0DF5F4C95844519900D3F1DAB007FD520F657204A45D514`. Container, network, volume và credential đều riêng. Database ban đầu có 0 node, 0 relationship, 0 constraint và 2 LOOKUP index mặc định. Sau khi áp dụng 19 câu DDL, verifier FIX.06A xác nhận 15 constraint, 4 RANGE index độc lập và 19 managed index ONLINE. Catalog khớp định nghĩa FIX.06A và giữ nguyên sau projection.

| Phép kiểm | Kết quả trên Neo4j thật |
|---|---|
| Rollback | Ghi và đọc đủ snapshot trong transaction thử, chủ động rollback, sau đó xác nhận graph trống |
| Projection | `PROJECTED` trong một managed transaction, đọc lại ở transaction khác |
| Replay đảo thứ tự | `ALREADY_PROJECTED`, graph không đổi |
| Database ID sai | Từ chối với `database identity mismatch`, graph không đổi |
| Snapshot thiếu một Event | Từ chối với `existing graph differs; no mutation permitted`, graph không đổi |

Snapshot fingerprint là `6c056f2f674c8323cd9eea250b01a7538eef1d0a198d1ef390263197f3d5f098`. Verifier đối chiếu toàn bộ graph, kể cả khả năng có node hoặc cạnh ngoài phạm vi. Đối chiếu độc lập với FIX.06C cho các tập ID, Entity properties và từng quyết định occurrence đều khớp. 266 Event giữ ordered raw reference pins và scope/provenance của archived snapshot. Audit lưu fingerprint và lineage digest theo Event.

## Dữ liệu pipeline và đồ thị đọc lại

266 raw record thật qua Source Registry, OCSF Toolkit v0.9.0 và Normalized Storage. 266/266 READY, STORED, HANDOFF và VERIFIED_REPLAY_SCOPE. Replay storage trả 266 ALREADY_STORED. 10 cảnh báo DNS khớp baseline. SQLite integrity/FK PASS. Snapshot toàn bộ bảng ứng dụng trước và sau projection giống nhau. Graph projection state và graph sync job items đều có 0 hàng.

| Chỉ số | Thực tế |
|---|---:|
| Event Node | 266 |
| Entity Node | 66 |
| Relationship | 437 |
| Fallback occurrence | 24 |
| Event cô lập | 9 |
| Thành phần liên thông yếu, gồm cả node cô lập | 31 |
| Kích thước thành phần lớn nhất | 84 |
| Entity được nhiều Event dùng chung | 54 |
| Entity liên kết nhiều source ID | 4 |
| Entity liên kết nhiều producer | 4 |

66 Entity mang ngữ nghĩa `OBSERVED_LABEL`, gồm 33 IPAddress, 16 Account, 12 Domain và 5 Device. 24 fallback gồm 17 IP cần scope mạnh hơn và 7 DNS name không hợp lệ. Các fallback giữ quan sát và lý do, không tạo cạnh. Không phát hiện node `EntityRef`, `Endpoint` hoặc node ngoài snapshot.

## Correlation parity và hồi quy

View tương quan được dựng từ property và scope đọc lại trên Neo4j. So sánh trên 3.294/3.294 cặp cho kết quả giống normalized payload gốc. Ground Truth chỉ được đọc sau khi tạo prediction. EC.01 tìm lại 9/9 cặp, EC.02 22/22 và EC.03-O 6/6 ứng viên quan sát, với 0 missed, additional hoặc unverifiable trong ba quy tắc đã chạy. EC.03, EC.04 và EC.05 vẫn BLOCKED vì thiếu namespace tài khoản có thẩm quyền hoặc network scope và endpoint máy chủ tương ứng.

- 27/27 FIX.06D, 33/33 FIX.06C, 59/59 FIX.06B và 70/70 FIX.06A PASS. Ruff PASS trên ba file Python mới. `git diff --check` PASS.
- Full pytest đạt 1.486 PASS, 61 FAIL, 61 ERROR, 13 SKIP và 803 subtest PASS. 122 ca FAIL/ERROR khớp baseline theo node ID lẫn trạng thái, với 0 lỗi mới.
- Lượt live đầu dừng ở bước so báo cáo FIX.06C vì tuple record ID trong bộ nhớ được so trực tiếp với mảng từ JSON. Verifier đã được sửa để so cùng biểu diễn JSON và kiểm tra rằng record ID sai vẫn bị từ chối. Lượt đạt chạy lại trên một instance trống mới, giữ nguyên rule, pin, Toolkit và writer.

Cả hai container, network và volume thử nghiệm đã được dọn. Database chính và volume v1 không được sử dụng. Không kích hoạt writer production hoặc tạo SQLite synchronization ACK. Nghiệm thu áp dụng cho snapshot DS.02 đầy đủ trên target độc quyền. Incremental update, recovery khi chưa xác định trạng thái commit và hiệu năng chưa được kiểm chứng tại bước này.

[JSON kiểm chứng và catalog](fix06d_direct_graph_projection_verification.json) · [Audit readback và tập ID](fix06d_projection_readback_audit.json)
