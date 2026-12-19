# INT.09E — Minimal Read-only Graph Explorer

Explorer là app FastAPI riêng trên loopback. App dùng cùng driver, SQLite, target, replay plan và policy pin đã nghiệm thu. Nó không khởi tạo API ingestion, Kafka producer, worker hay graph target.

## Khởi chạy

Chạy từ thư mục gốc. Ví dụ dưới đây trỏ đến target Development đã nghiệm thu KG.INT.01D. Chỉ đổi giá trị nếu quản trị viên đã kiểm chứng target khác.

```powershell
$py = 'backend\.venv\Scripts\python.exe'
& $py scripts/run-graph-explorer.py `
  --expect-database data/metadata/soc-graphrag.sqlite3 `
  --database-id D3476FF96A48F1AA899E368362DEEEBFAB68D9564D41DF714E5EB9924034ADC1 `
  --target-id 60a50675-09bb-453e-9d62-1025f7c16aff `
  --policy-sha256 e44339243b16d178f3dea9f6ebf74d3183cb6e1d99000870599e263a19f528c4 `
  --replay-plan resources/source_registry/development-ds02-scopes.json `
  --replay-dataset D:/SOC-Datasets/russellmitchell_development
```

Mở [Graph Explorer](http://127.0.0.1:8010/explorer/). Dùng `--port` nếu cần đổi cổng loopback. Chọn loại Event hoặc Entity và nhấn **Search graph**. Tìm theo observed IP/account cần source UUID hoặc verified scope token. Source UUID tìm thấy trong kết quả được gợi ý cho lượt tìm sau. Trường thời gian dùng giờ local của trình duyệt và được chuyển thành Unix milliseconds.

Chọn Event để đọc thuộc tính và cạnh đã xác minh. Chọn một Entity trên canvas hoặc trong Inspector rồi nhấn **Expand entity**. Khi chọn một Event trong kết quả mở rộng, Explorer mới đọc các cạnh của Event đó. Dùng **Fit view** để nhìn toàn cảnh hoặc **Clear** để thu hẹp tập hiển thị khi chạm giới hạn 100 node hoặc 200 relationship.

**Load normalized evidence** gọi Inspector để đọc JSON chuẩn hóa và kiểm chứng lineage. **Load raw log** yêu cầu rõ ordinal 0–31. Raw bytes được giữ nguyên ở dạng Base64 qua API và trình duyệt hiển thị thành văn bản UTF-8 nếu hợp lệ. Các trạng thái validation, traceability và tương quan hiển thị riêng. Kết quả tương quan không xuất hiện dưới dạng cạnh.

## API và an toàn

`POST /api/explorer` là thao tác chỉ đọc nhận JSON có discriminator `operation`. Allowlist gồm `FindEvents`, `FindEntities`, `GetEvent`, `ExpandEntity`, `CorrelateEvent` và `InspectEvidence`. Request cấm key dư và kiểm tra kiểu, ID, giới hạn phân trang 1–50, ordinal, loại Entity và rule. `scope` và điều kiện domain tiếp tục được kiểm tra bởi reader hiện có. Context được cố định từ tham số của launcher phía server.

Mỗi request tạo `GraphQueryService` riêng và nối với `EvidenceRetrievalService` hoặc `EvidenceInspector`. FastAPI tuần tự hóa các query trong tiến trình để tránh tranh chấp target lock của runtime. Không chạy verifier hoặc writer khác đồng thời nếu cần đọc ổn định. Evidence Bundle v1 được trả nguyên với `FOUND`, `EMPTY`, `PARTIAL`, `UNAVAILABLE` hoặc `ERROR`. Request ngoài contract trả lỗi HTTP 422 với thông báo đã sanitize.

Chỉ bind `127.0.0.1`, tắt proxy headers và access log. App kiểm tra peer IP, Host, Origin và Fetch Metadata, không mở CORS. Response dùng `no-store` và CSP. UI đưa dữ liệu vào DOM bằng `textContent`. Đây là công cụ development local. Tracker phiên người dùng và phân quyền đa người dùng thuộc phạm vi triển khai khác.

## Phụ thuộc frontend

Cytoscape.js **3.33.1** dùng bản UMD đã phát hành trên npm, phân phối local cùng license MIT. Runtime không gọi CDN và không cần npm để khởi chạy. SHA-256 của `cytoscape-3.33.1.min.js` là `f55947f3daa3bae53209d4b885c195c157f595c225e508a6b382598d9452d6e2`. [Cytoscape.js](https://js.cytoscape.org/) · [Gói bản 3.33.1](https://registry.npmjs.org/cytoscape/-/cytoscape-3.33.1.tgz)

## Kiểm thử lặp lại

```powershell
& $py -m pytest backend/tests/test_int09e_graph_explorer.py -q
node --test frontend/tests/graph-explorer.test.mjs
& $py scripts/verify-int09e-graph-explorer.py
npm install --prefix data/.int09e-browser --no-save --package-lock=false playwright-core@1.58.2
node scripts/verify-int09e-browser.mjs 'C:/Program Files/Google/Chrome/Application/chrome.exe' data/.int09e-browser/node_modules/playwright-core/index.mjs
```

Chạy hai verifier cuối trong lúc Explorer đang phục vụ. Playwright Core là công cụ kiểm thử tùy chọn dùng Chrome đã cài. Verifier HTTP sử dụng baseline Development để so khớp ID/fingerprint và cặp tương quan; launcher và UI dùng graph runtime đã cấu hình.
