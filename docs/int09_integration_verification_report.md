# INT.09A–D — Báo cáo nghiệm thu tích hợp

**Kết luận FAIL ở cổng Ruff.** Toàn bộ kiểm thử chức năng, bốn verifier live, đối chiếu regression và kiểm tra bảo toàn dữ liệu đều đạt. Ruff còn 36 chẩn đoán trên các file INT.09. Do yêu cầu chỉ kiểm thử, mã nguồn được giữ nguyên và chưa chuyển sang INT.09E.

## Môi trường và preflight

- Workspace `D:\soc-graphrag`, Python 3.12.16 từ `backend\.venv\Scripts\python.exe`, SQLite 3.54.1, Neo4j 5.26.34 Community. Kafka và Neo4j hiện có đều healthy. Kiểm tra tiến trình trước và sau không phát hiện writer của ứng dụng. Git HEAD `2a07ebfb762c59fe57e577c9e3395c68fa3f256a`, working tree có thay đổi có sẵn.
- Đã đọc thiết kế INT.09A–D, xác nhận đủ module, test và verifier. Database ID `D3476FF96A48F1AA899E368362DEEEBFAB68D9564D41DF714E5EB9924034ADC1`, target ID `60a50675-09bb-453e-9d62-1025f7c16aff`, environment ID `0e94a8d0-f33d-4732-a903-000000000001`.
- Runtime policy `e44339243b16d178f3dea9f6ebf74d3183cb6e1d99000870599e263a19f528c4` và 13 module pin khớp KG.INT.01D. Catalog SQLite có migration 0001–0010, `integrity_check` trả `ok`, không có lỗi khóa ngoại. Catalog Neo4j có 15 constraint, 4 range index độc lập, 19 managed index ONLINE. Không chạy DDL.

## Kiểm thử chức năng

| Milestone | Pytest | Verifier trên dữ liệu thật |
| --- | --- | --- |
| INT.09A — Data Access | 22/22 PASS | PASS. 266 normalized, 266 raw, 266 đối chiếu provenance digest và scope read. |
| INT.09B — Graph Query | 22/22 PASS | PASS. Khớp toàn bộ 266 Event ID và fingerprint, 66 Entity, 437 relationship. Kiểm chứng 66 filtered expansion, nhóm aggregate và từ chối vượt budget. |
| INT.09C — Evidence Bundle | 18/18 PASS | PASS. Khớp graph và raw references, 60 seed với 37 cặp ID đúng baseline. |
| INT.09D — Evidence Inspector | 18/18 PASS | PASS. 266 Event, 266 raw record, 266 lineage hash tái tính, 266 `VERIFIED_REPLAY_SCOPE`. |

Bốn file chạy chung đạt **80/80 PASS**. Kiểm tra tích hợp chỉ đọc cũng nối Graph Query → Evidence Retrieval → JSON Evidence Bundle → Evidence Inspector → Normalized Event → Raw Record trên **5/5 lớp Event**. Kiểm tra cùng ID, scope, provenance, fingerprint theo baseline, normalized JSON và SHA-256 của raw bytes. Kiểm thử tổng hợp không xuất payload.

Các cặp tương quan đúng tập ID đã nghiệm thu, gồm EC.01 **9**, EC.02 **22**, EC.03-O **6** ứng viên quan sát. Kết quả EC.03-O không xác nhận cùng danh tính tài khoản. EC.03, EC.04 và EC.05 vẫn BLOCKED. Traceability xác minh tính nhất quán của chuỗi bằng chứng giữa các kho.

## Regression và lỗi

- Focused regression đạt **424/424 PASS**. Full backend ghi nhận **1.671 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtest PASS**, 1 warning và exit 1. So sánh **122/122** mục khớp FIX.07A theo cả node ID và trạng thái. Có 0 lỗi mới, 0 lỗi biến mất, 0 đổi trạng thái và 0 lỗi môi trường mới. Skip gồm 5 case yêu cầu Neo4j container riêng và 8 case yêu cầu fixture archive/sample tùy chọn. Fixture DS.02 Development đã bật.
- Ruff exit 1 với **9 I001** về tổ chức import, **23 F811** tập trung ở cách khai báo fixture trong test Inspector và **4 FURB192** ở verifier. JSON ghi từng file, dòng và chẩn đoán. Đề xuất xử lý import, cách đưa fixture dùng chung vào test và các phép kiểm tra tập hợp bị lint báo trong một bước sửa riêng, rồi chạy lại Ruff và các test liên quan. `git diff --check` và `git diff --cached --check` đều đạt.
- Bốn verifier live không có traceback. Hai phép đối chiếu bổ sung ban đầu trả `AssertionError` ở biểu diễn dữ liệu của harness. Sau khi đối chiếu đúng contract, phép kiểm tra 5 lớp Event đạt. Cụ thể, bundle chuyển raw pins và observations sang các trường riêng, đồng thời xuất thời gian Neo4j dạng ISO. Chỉ chỉnh phép đối chiếu tạm trong phiên, không sửa test hoặc module trong repo. Traceback được giữ trong JSON. Full suite dùng `--tb=no` vì mục tiêu là đối chiếu 122 node ID đã biết.

## Postflight

**`durable_state_preserved = true`.** Snapshot trước và sau khớp toàn bộ logical SQLite dump digest, graph node/relationship property digest, fingerprint, ACK, migration catalog và policy pins. Catalog v2.1 đạt cả hai lần kiểm tra. Tập Event ID/fingerprint, Entity ID và relationship ID khớp chính xác KG.INT.01D.

| Kho | Trạng thái trước và sau |
| --- | --- |
| SQLite | 266 raw, 266 normalized, 267 receipt, 0 quarantine, 266 ACK. Validation gồm 256 VALID và 10 VALID_WITH_WARNINGS. |
| Neo4j | 266 Event, 66 Entity, 1 GraphSyncTarget, tổng 333 node, 437 relationship, 0 pending. |

Không tạo cơ sở dữ liệu vận hành hoặc container mới, không replay, không thay đổi schema, policy hay dữ liệu chính. Không commit.

## Các lệnh chính

- Preflight và postflight dùng `docker compose ps`, `Get-CimInstance Win32_Process`, `git status`, `git rev-parse HEAD`, `scripts/init-graph-schema.py --database neo4j --schema-version 2.1 --check` và snapshot chỉ đọc qua Python.
- `python -B -m pytest` chạy bốn file INT.09A–D với `-q -ra` và `-v -ra`; focused regression chạy 344 case trước đó cùng bốn file INT.09. Full regression chạy `python -B -m pytest -q -ra --tb=no -p no:cacheprovider backend/tests`.
- Chạy lần lượt `scripts/verify-int09a-data-access.py`, `scripts/verify-int09b-graph-query.py`, `scripts/verify-int09c-evidence-retrieval.py` và `scripts/verify-int09d-evidence-inspector.py` bằng Python của backend. Lệnh và tham số thực tế có trong JSON.
- Chạy `ruff check --output-format json` trên module evidence access, bốn test và bốn verifier. Kiểm tra whitespace bằng `git diff --check` và `git diff --cached --check`.

[JSON nghiệm thu](int09_integration_verification.json)
