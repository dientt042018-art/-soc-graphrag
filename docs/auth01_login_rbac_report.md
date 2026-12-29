# AUTH.01 — Đăng nhập và phân quyền Workspace

AUTH.01 đưa đăng nhập, quản lý tài khoản và ownership của investigation vào luồng Workspace hiện có. Workspace API xác thực mật khẩu và phát hành phiên. Explorer API đọc phiên đó trực tiếp từ SQLite chung. Hai API vẫn áp dụng các giới hạn loopback, target, environment, source, scope và thời gian hiện hành.

## Implementation map

| Điểm tích hợp | File | Trách nhiệm |
|---|---|---|
| Khởi động Workspace | `backend/src/soc_graphrag/main.py`, `api/__init__.py` | Gắn auth vào app chính, dùng SQLite từ bootstrap chung và quy về cùng entry point |
| Khởi động Explorer | `api/graph_explorer.py`, `scripts/run-graph-explorer.py` | Xác thực cùng cơ sở dữ liệu với repository investigation, kiểm target và policy pin trước khi phục vụ |
| Phiên và quyền | `api/auth.py`, `api/users.py`, `modules/auth/{models,repository,service,cli}.py` | Cookie, CSRF, kiểm phiên, quản lý tài khoản và các lệnh quản trị cục bộ |
| Schema | `infrastructure/migrations/0013_workspace_auth.sql`, `core/config.py`, `.env.example` | Người dùng, phiên, ownership, binding evidence và cấu hình thời hạn |
| Investigation | `api/investigation_graph.py`, `modules/investigation_graph/{repository,service}.py` | Kiểm owner khi list, mở, hydrate, import, lưu và xóa. Kiểm lại phiên trong transaction ghi |
| Evidence | `api/graphrag.py`, `modules/graphrag/{workspace,evidence_exchange,archive}.py` | Gắn phiên với manifest, receipt và archive grant, tái xác minh origin bằng authority của evidence |
| Quản trị nguồn và nạp log | `api/{source_registry,acquisition}.py`, `modules/acquisition/service.py` | Kiểm Admin khi ghi cấu hình hoặc nạp log bằng phiên browser. Đường nạp log bằng bearer của agent giữ nguyên kiểm tra client và source binding |
| Giao diện | `frontend/src/features/{auth,users}`, router, layout, API client chung, các trang Data Sources và Graph Explorer | Login, Users, role guard, cookie và CSRF cùng origin, logout với draft và dọn state theo phiên |
| Proxy và Explorer tĩnh | `frontend/vite.config.ts`, `frontend/graph-explorer/app.js` | Workspace giữ Host gốc. Explorer xác minh yêu cầu từ preview trước khi đổi Origin theo listener loopback. Explorer tĩnh lấy CSRF qua endpoint cùng origin và yêu cầu phiên đã mở trên cùng hostname |

Dependency mới `argon2-cffi` trong `backend/pyproject.toml` và `backend/uv.lock` cung cấp Argon2id và kiểm tra mật khẩu.

## Ma trận quyền

| API | Quyền |
|---|---|
| `POST /api/v1/auth/login` | Có thể gọi trước login với Host/Origin loopback hợp lệ và JSON |
| `GET /api/v1/auth/me`, `POST /api/v1/auth/logout` | Phiên hiện tại. Logout kiểm CSRF khi phiên còn hiệu lực và trả 204 để dọn cookie hết hạn |
| `GET/POST /api/v1/users`, `PATCH /api/v1/users/{id}` | Admin. List tối đa 50 mỗi trang. Khóa, mở khóa và đổi role |
| Context, query, archive của GraphRAG | Admin và SOC Analyst, trong authority hiện hành. Archive Workspace còn cần grant gắn phiên |
| Context, overview, search, explore, timeline, resolve, inspection của Explorer | Admin và SOC Analyst, trong target đã chốt và phạm vi được reader xác minh |
| CRUD, resolve và import investigation | Owner của graph trong đúng workspace, target và environment. Admin cũng theo quy tắc owner |
| Dashboard, pipeline và đọc source registry | Admin và SOC Analyst trong phạm vi workspace chia sẻ |
| Ghi cấu hình nguồn và binding | Admin. Kiểm quyền ở API và trong transaction |
| `POST /api/v1/logs` | Agent dùng bearer theo luồng máy. Request browser cần Admin, CSRF và bearer có binding nguồn |
| `GET /api/v1/health/live`, `GET /api/v1/health/ready`, `GET /health/acquisition` | Trạng thái hệ thống, acquisition yêu cầu loopback. Trang đăng nhập, frontend tĩnh và metadata OpenAPI có thể truy cập trước login |

`401` báo phiên không hợp lệ. `403` báo từ chối role, CSRF hoặc authority. API dùng `404` khi graph không thuộc tài khoản hiện hành. Quyền dữ liệu dùng chung vẫn ở cấp workspace. Ownership bảo vệ graph, ghi chú và evidence handle riêng của từng người dùng.

## Phiên, migration và evidence

- Cookie `soc_session` là token ngẫu nhiên, host-only, `HttpOnly`, `SameSite=Strict`, `Path=/`. HTTPS đặt `Secure`. `SOC_AUTH_SECURE_COOKIE=true` ép gửi thuộc tính Secure khi cấu hình deployment yêu cầu. Nghiệm thu hiện tại dùng HTTP loopback. HTTPS qua reverse proxy chưa được nghiệm thu.
- SQLite giữ digest của cookie và CSRF token riêng cho mỗi phiên. `/me` trả profile và CSRF, không trả bearer, cookie hoặc hash mật khẩu. API đọc trạng thái active và role từ server. Hết hạn mặc định sau 8 giờ hoặc 30 phút không hoạt động. Polling `/me` không kéo dài thời hạn.
- Logout thu hồi phiên. Đổi role hoặc khóa tài khoản thu hồi toàn bộ phiên của tài khoản trong cùng transaction. Điều kiện giữ ít nhất một Admin active cũng được kiểm trong transaction. Mật khẩu mới dài 8–128 ký tự. Hệ thống từ chối mật khẩu quá dài và giữ nguyên mật khẩu đã lưu. Giới hạn thử đăng nhập là 8 lượt theo username và 40 theo nguồn loopback trong một cửa sổ 5 phút trên mỗi process.
- Migration thêm `owner_user_id` và giữ ID, revision, tài liệu, references và origins. Graph chưa gán owner chỉ hiện trong CLI mapping theo legacy owner, target và environment. Preview chỉ đọc. Apply dùng transaction và chạy lại an toàn. Các manifest và receipt trước AUTH.01 bị vô hiệu hóa ngay trong migration.
- Manifest và staging receipt kiểm user, phiên, expiry và binding hiện có. Receipt còn kiểm investigation. Archive grant ký xác thực và gắn danh tính phiên hiện tại, hết hạn sau 15 phút và được xác minh lại trước khi đọc archive. Grant cũ mất hiệu lực khi process phát hành khởi động lại. Origin đã lưu chỉ giữ các tham chiếu và pin cần xác minh. Graph có thể mở lại bằng phiên mới, và evidence vẫn phải vượt kiểm tra dữ liệu nguồn.
- Frontend xác minh phiên trước khi mount routes bảo vệ. Logout và đổi phiên hủy các request có thể hủy và bỏ dữ liệu từ thế hệ UI cũ. Notice giữa tab dùng BroadcastChannel theo origin và được xác nhận qua server. Phiên bị khóa từ browser khác được nhận biết ở request sau, khi lấy lại focus hoặc ở lần polling khi tab đang hiển thị. Abort tại UI không đảm bảo provider đã dừng xử lý.

## Nghiệm thu

| Phạm vi | Kết quả |
|---|---|
| Backend cục bộ | 367 test đạt trong bộ AUTH.01 và regression liên quan. SQLite fixture thật, Kafka và các provider được thay bằng fixture trong các bài liên quan |
| Neo4j container biệt lập | 20 bài đạt trong suite backend về authority, archive, cancellation, manifest, receipt, traversal, Explorer và persistence. Browser chạy riêng |
| Chrome với React production build | Đạt cả bốn pha quản lý tài khoản, điều tra và Save, phản hồi muộn và thu hồi phiên, rồi mở lại và xử lý bản nháp |
| Frontend và tooling | Typecheck, ESLint, Vite build, Ruff trên phần Python liên quan và `uv sync --locked --offline` đều đạt |
| LLM và môi trường vận hành | 0 lượt gọi DeepSeek thật. Nghiệm thu dùng scripted provider và dữ liệu tổng hợp, chưa áp dụng migration hay mapping lên SQLite vận hành |

- Hai API cùng từ chối request thiếu phiên hoặc dùng lại cookie đã logout. Tests xác minh login sai, tài khoản bị khóa, loại role không hợp lệ, username trùng, rate limit, CSRF sai và login từ origin khác. Thử khóa hai Admin đồng thời chỉ một thao tác thành công.
- Kiểm tra riêng việc A và B dùng cùng target nhưng chỉ thấy graph của mình. B không mở được graph của A bằng ID, không dùng được manifest hoặc archive grant của A. Receipt staging cũ bị từ chối khi dùng bằng phiên mới của A. Request Save và query đang chờ xác minh rồi bị logout không ghi revision hoặc phát hành manifest.
- Browser nhập hai evidence từ GraphRAG, lưu đến revision 3 và mở lại hai origin đã xác minh sau khi Workspace và Explorer khởi động thành hai process hệ điều hành riêng. Resolve mở lại mất 219 ms trong một lượt fixture, 0 model calls. Phép thử đổi sang B không hiện câu hỏi đến muộn hay graph của A. Khóa B từ phiên Admin khác đưa UI về login.
- Browser thử đủ Stay, Discard và Save rồi logout. Conflict giữ draft trên màn hình. Logout 503 hiển thị lỗi và cho thử lại. Sau Save hợp lệ, A mở lại revision 4. Save khi cookie đã bị thu hồi đi theo luồng hết phiên. Tab thứ hai về login sau khi tab thứ nhất logout.
- Lỗi phát hiện trong nghiệm thu gồm proxy sửa Host của request login và thiếu kiểm phiên ở transaction Save, Delete và Stage. Các lần chạy cuối xác nhận Origin còn được kiểm qua proxy thật và việc thu hồi phiên chặn ghi. Vite vẫn báo chunk lớn và Starlette báo deprecation của TestClient với httpx.
- Ảnh fixture [Quản lý tài khoản](../data/auth01-admin.png), [Phiên kết thúc](../data/auth01-session-ended.png) và [Nhập evidence](../data/ge07-import.png). Các ảnh nằm trong thư mục dữ liệu cục bộ.

## Triển khai vào môi trường cục bộ

- SQLite đang cấu hình tại `data/metadata/soc-graphrag.sqlite3` đã áp dụng migrations 0011–0013. Bản sao trước migration ở [data/backups](../data/backups/auth01-before-20261229T004600231083Z.sqlite3).
- `quick_check` đạt. Đối chiếu giữ nguyên 1 environment, 20 source, 266 normalized events và 3 sync job. Cơ sở dữ liệu này có 0 investigation, nên không cần mapping owner.
- Workspace `127.0.0.1:8000` và Explorer `127.0.0.1:8010` đã khởi động với cùng SQLite. Workspace live, Workspace readiness và acquisition readiness đều trả HTTP 200. Hai API trả HTTP 401 khi chưa có phiên.
- Bản React build phục vụ tại [Workspace Login](http://127.0.0.1:4173/login). Proxy trả cùng HTTP 401 từ mỗi API khi chưa đăng nhập. Log tiến trình nằm trong `data/auth01-local/`.
- Tạo Admin đầu tiên `workspace-admin` qua prompt PowerShell không echo. Bước này cần người vận hành nhập mật khẩu.
- Số lượt gọi DeepSeek trong triển khai cục bộ là 0.

### Cập nhật chính sách mật khẩu

Workspace cục bộ đang chạy với giới hạn 8–128 ký tự trong OpenAPI. API tạo tài khoản và CLI bootstrap được kiểm thử trên SQLite riêng tại các mốc 7, 8, 128 và 129 ký tự. Những mật khẩu hợp lệ được kiểm tra nguyên vẹn, kể cả ký tự Unicode và khoảng trắng đầu hoặc cuối. Frontend hiển thị lỗi độ dài mà vẫn giữ nguyên nội dung đã nhập. Cập nhật này không yêu cầu migration hoặc thay đổi mật khẩu hiện có.

13 test Auth và nghiệm thu Chrome riêng cho trang quản lý tài khoản đều đạt. Typecheck, ESLint và build đạt. Trong lượt chạy browser rộng hơn, trang quản lý tài khoản đạt nhưng kịch bản phản hồi GraphRAG đến muộn bị timeout khi tìm nút đăng xuất.

## Chạy cục bộ

Chọn cấu hình Neo4j và target GE.07 đã phê duyệt. Cả hai backend dùng cùng SQLite qua `SOC_SQLITE_PATH`. Dùng cùng hostname loopback `127.0.0.1` cho frontend và cả hai listener. Các lệnh bên dưới giả định đang ở thư mục gốc repo. Thay các giá trị trong dấu ngoặc nhọn bằng pin và đường dẫn của môi trường thử nghiệm.

```powershell
uv sync --locked --project backend
uv run --locked --project backend python -m soc_graphrag.modules.auth.cli migrate
uv run --locked --project backend python -m soc_graphrag.modules.auth.cli bootstrap-admin --username workspace-admin

# Xem trước các graph phù hợp
uv run --locked --project backend python -m soc_graphrag.modules.auth.cli assign-legacy --username workspace-admin --legacy-owner local --target '<target-id>' --environment '<environment-id>'

# Chỉ chạy sau khi đối chiếu danh sách graph và owner
uv run --locked --project backend python -m soc_graphrag.modules.auth.cli assign-legacy --username workspace-admin --legacy-owner local --target '<target-id>' --environment '<environment-id>' --apply

# Terminal Workspace
uv run --locked --project backend soc-graphrag-api

# Terminal Explorer
uv run --locked --project backend python scripts/run-graph-explorer.py --port 8010 --expect-database '<absolute-sqlite-path>' --database-id '<neo4j-database-id>' --target-id '<target-id>' --policy-sha256 '<policy-sha256>' --replay-plan '<replay-plan>' --replay-dataset '<replay-dataset>'

# Terminal frontend
Set-Location frontend
npm ci
npm run build
npm run preview
```

Bootstrap nhập mật khẩu 8–128 ký tự qua terminal không echo. Chạy migration và backup SQLite theo quy trình vận hành trước khi mở phiên trên dữ liệu thật. Giới hạn login hiện nằm trong process Workspace, phù hợp với loopback một tiến trình.

### Demo

Admin đăng nhập, mở **Quản lý tài khoản** và tạo hai SOC Analyst. Analyst A mở Graph Explorer, chọn evidence, đặt câu hỏi trong **Ask AI**, xem trước bản nhập rồi **Lưu đồ thị**. Sau logout và login lại, A mở bản lưu từ library hoặc deep link. Analyst B mở thư viện riêng và không thể mở deep link của A. Khi graph có thay đổi, thử cả **Ở lại**, **Bỏ thay đổi và đăng xuất**, và **Lưu rồi đăng xuất**.

### Tài liệu đối chiếu

- [FastAPI password hashing](https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/)
- [OWASP Session Management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)
- [OWASP CSRF Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)
