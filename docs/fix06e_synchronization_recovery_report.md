# FIX.06E — Nghiệm thu Synchronization & Recovery

**PASS trong phạm vi DS.02 replay trên Neo4j 5.26.34 Community cô lập.** Sáu lô có exact readback. Journal có **18 ACKED, 0 PENDING** sau lần ghi đầu và hai lượt replay. Tiến trình mới đã phục hồi sau hard-kill giữa commit và ACK.

## Source audit và môi trường

Đã đọc tài liệu FIX.06E và đối chiếu bốn file với ZIP. Module synchronization v2.1 và tài liệu gốc khớp từng byte. Thay đổi ngoài gói gồm hook harness và báo cáo. Trong gói, chỉ verifier được mở rộng và file test được chỉnh cách import fixture để Ruff sạch. SHA-256 của Schema, Mapping, Resolution, Projection, compiled OCSF và DDL khớp các bản đã nghiệm thu. Compatibility pin v1 giữ nguyên. Không sửa Data Pipeline, schema v1 hoặc synchronization v1.

Harness giữ các hook trước và bổ sung `--sync-output`, `--sync-journal` cùng target, credential và opt-in tường minh. Nó gọi `verify_sync()` bằng cùng `ReplayScopeReader`, trước khi đóng SQLite tạm. Hook D không chạy lên target E. Container, network, volume, credential và Bolt loopback `127.0.0.1:50077` đều riêng. Database `neo4j` có ID `02A65DFBD7CD2165B71B50703EBC8AF82F2CEE5BC907FB01AF24A9FFA1CB84E5`, ban đầu trống. DDL v2.1 và verifier catalog xác nhận 15 constraint, 4 RANGE index độc lập và 19 managed index ONLINE.

## Sáu lô dữ liệu thật

Đã dùng 266 raw record DS.02, Source Registry 17 nguồn, OCSF Toolkit, normalized storage và archived Source Snapshot thật. Cả 266 đạt READY, STORED, HANDOFF và VERIFIED_REPLAY_SCOPE. Replay normalized trả 266 ALREADY_STORED. 10 cảnh báo DNS khớp baseline. SQLite tạm qua integrity và foreign-key checks. Tất cả bảng ứng dụng khớp trước và sau sync, gồm 0 hàng graph projection state và graph sync job items.

| Lô | Event trong lô | Event tích lũy | Entity | Relationship | Kết quả sau recovery |
|---|---:|---:|---:|---:|---|
| 1 | 50 | 50 | 37 | 85 | `PROJECTED` |
| 2 | 50 | 100 | 52 | 170 | `ACK_RECOVERED` |
| 3 | 50 | 150 | 61 | 255 | `ACK_RECOVERED` |
| 4 | 50 | 200 | 63 | 336 | `ACK_RECOVERED` |
| 5 | 50 | 250 | 65 | 414 | `PROJECTED` |
| 6 | 16 | 266 | 66 | 437 | `PROJECTED` |

Mỗi lô khớp exact snapshot ở Neo4j về ID, label, property, hướng cạnh và fingerprint. Sáu lô replay đảo thứ tự và sáu lô quét lại từ reader đều trả ACK_RECOVERED, không tạo bản ghi trùng.

## Recovery đã kiểm chứng

| Kiểm tra | Bằng chứng |
|---|---|
| Durable intent trước Bolt write | Mỗi lô mở lại Journal với PENDING và attempts=0 trong khi graph vẫn bằng trạng thái trước lô |
| Rollback trước commit | Driver thật, exception chèn trong transaction của lô 1. Graph giữ nguyên và lần resume kế tiếp ghi thành công |
| Mất phản hồi sau commit | Exception mô phỏng sau transaction thật ở lô 2. Graph đã có lô mới, Journal còn PENDING |
| Graph drift và fingerprint sai | Chỉnh có kiểm soát một fingerprint trên Neo4j cô lập. Service từ chối, không ACK. Khôi phục giá trị ban đầu và xác nhận exact readback trước resume |
| Lỗi ACK | Exception chèn ngay trước ACK ở lô 3. Service mở lại từ cùng Journal và ACK bằng readback |
| Hard-kill thật | Lô 4 đã commit và parent đọc xác nhận đúng snapshot. Parent gọi kill trên tiến trình con đang dừng trước ACK. Journal vẫn PENDING với một attempt. Tiến trình mới trả ACK_RECOVERED |
| Target pin | Mở lại Journal với database ID sai bị từ chối trước khi tái sử dụng intent |
| Retry budget | Fixture dùng Journal SQLite thật và driver double kiểm giới hạn 5 lượt qua restart, chặn ghi thêm khi hết budget và cho phép ACK chỉ qua readback nếu graph đã ở trạng thái after |

Journal integrity PASS. Tổng 18 ACKED và 0 PENDING được kiểm trực tiếp trên Journal SQLite. Rollback, mất phản hồi, lỗi ACK và drift dùng fault injection có kiểm soát trên Neo4j thật. Hard-kill là lần kết thúc tiến trình riêng ở mức hệ điều hành. Nhánh stale-edge được kiểm bằng fixture. Các ca này không mô phỏng mất điện hoặc phân vùng mạng thực tế.

## Đồ thị cuối và correlation

- **266 Event, 66 Entity, 437 Relationship**, cùng 24 fallback occurrence. Có **9 Event cô lập, 31 thành phần liên thông, 54 shared Entity và 4 multi-producer Entity**. Thành phần lớn nhất có 84 node.
- Tập Event ID, Entity ID, Relationship ID và thống kê topology khớp riêng với FIX.06D. Exact property, ordered raw reference, scope provenance và fingerprint khớp snapshot dựng lại từ chính handoff lượt này. Fingerprint cuối `a384e35690a7ea139371d07f2aeafefcba5509f3cfbfe87dfd957ade6037ace8` cũng là fingerprint đã ACK trong Journal. 0/266 lineage digest trùng với FIX.06D do archived lineage của lượt ingestion độc lập khác nhau. Vì vậy kết quả không yêu cầu fingerprint xuyên lượt trùng nhau.
- **3.294/3.294** pair outcomes giữ nguyên khi dựng view từ Neo4j. Ground Truth chỉ đọc sau prediction. EC.01 9/9, EC.02 22/22 và EC.03-O 6/6 ứng viên quan sát. EC.03, EC.04 và EC.05 vẫn BLOCKED.

## Hồi quy và giới hạn

- **21/21 FIX.06E và 189/189 FIX.06A–D PASS.** Ruff trên ba file Python mới và `git diff --check` PASS.
- Full pytest **1.507 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtest PASS**. Cả 122 lỗi baseline khớp node ID và trạng thái. Không có lỗi mới.
- 14 ERROR synchronization v1 đều phát sinh trước validation và sync v1, tại assertion catalog cũ của fixture dùng chung `prepared`. [Phân tích nguyên nhân và file cần sửa](fix06e_baseline_sync_error_report.md) · [Traceback đầy đủ](fix06e_baseline_sync_traceback.txt)

Chỉ nghiệm thu replay có giới hạn với một Journal và một operator trên target độc quyền. Chưa đo performance hoặc xác nhận production worker. Không ghi database chính hoặc ACK v1. Đã dọn container, network, volume và Journal thử nghiệm.

[JSON kiểm chứng](fix06e_synchronization_recovery_verification.json) · [Audit readback từng lô](fix06e_sync_readback_audit.json)
