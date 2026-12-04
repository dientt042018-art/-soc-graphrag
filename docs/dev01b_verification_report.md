# DEV.01B – Báo cáo xác minh project foundation

**Ngày xác minh lại:** 04/12/2026 (Asia/Saigon)  
**Workspace:** `D:\soc-graphrag`  
**Kết luận:** PASS. Các tiêu chí bắt buộc của DEV.01B đã được kiểm chứng. Không còn blocker để chuyển sang DEV.02 khi milestone đó được giao.

## Cấu trúc repository và file bàn giao

```text
soc-graphrag/
├── .env.example
├── .gitignore
├── AGENTS.md
├── README.md
├── compose.yaml
├── CDM5/                          # Có sẵn trước DEV.01B
├── backend/
│   ├── .python-version
│   ├── pyproject.toml
│   ├── uv.lock
│   ├── src/soc_graphrag/
│   │   ├── __init__.py
│   │   ├── main.py
│   │   ├── bootstrap.py
│   │   ├── api/                   # __init__.py, health.py
│   │   ├── core/                  # __init__.py, config.py
│   │   ├── infrastructure/        # __init__.py, sqlite.py, neo4j.py
│   │   └── worker/                # __init__.py, __main__.py
│   └── tests/                     # test_health.py, test_sqlite.py
├── frontend/
│   ├── index.html
│   ├── package.json
│   ├── package-lock.json
│   ├── tsconfig.json
│   ├── vite.config.mts
│   └── src/                       # main.tsx, style.css
├── data/                          # .gitkeep
├── docs/
│   ├── SOC_GraphRAG_Tong_hop_Nghien_cuu_va_Kien_truc.docx
│   └── dev01b_verification_report.md
├── evaluation/                    # .gitkeep
├── infra/                         # README.md
├── resources/                     # .gitkeep
└── scripts/                       # verify-neo4j.py
```

- Đợt khởi tạo tạo các file foundation liệt kê ở trên, trừ `CDM5/`, tài liệu `.docx` đã có và báo cáo này. Git được khởi tạo trên nhánh `main`. Chưa tạo commit.
- Đợt xác minh lại bổ sung `docs/dev01b_verification_report.md`. Mã nguồn, manifest và lockfile foundation đã đủ cho các kiểm tra của bản yêu cầu đầy đủ.
- `.env` tại root, môi trường `backend/.venv`, `frontend/node_modules`, bản build và dữ liệu chạy thử là file cục bộ. Đã kiểm tra quy tắc Git ignore đối với `.env`, dữ liệu SQLite và bản build.

## Phiên bản thực tế

| Nhóm | Phiên bản |
|---|---|
| Hệ điều hành và shell theo DEV.01A | Windows 11 x64, PowerShell 7.6.9 |
| Git và uv | Git 2.53.0.windows.2, uv 0.13.12 |
| Backend runtime | CPython 3.12.16 do uv quản lý, SQLite 3.54.1 |
| Backend application | FastAPI 0.165.1, Starlette 1.10.0, Uvicorn 0.55.0, Pydantic 2.14.4, pydantic-settings 2.16.4, Neo4j Python Driver 6.4.1 |
| Backend development | HTTPX 0.29.0, pytest 9.2.0, Ruff 0.17.6 |
| Frontend runtime | Node.js 24.16.0 LTS, npm 11.13.0, React và React DOM 19.3.1 |
| Frontend development | TypeScript 5.9.3, Vite 8.4.1, `@vitejs/plugin-react` 6.3.1, `@types/react` 19.3.3, `@types/react-dom` 19.3.0 |
| Hạ tầng | Docker Engine 29.4.3 (`linux/amd64`), Docker Compose 5.1.3, Neo4j Community 5.26.34 |

`backend/uv.lock` và `frontend/package-lock.json` lưu phiên bản các dependency được giải quyết, gồm cả dependency bắc cầu.

## Kết quả kiểm thử backend và hạ tầng

| Kiểm tra | Loại kiểm tra | Kết quả | Quan sát |
|---|---|---|---|
| Configuration loading | Smoke test cấu hình local và unit test đường dẫn | PASS | `Settings()` chạy từ `frontend/` vẫn đọc `.env` ở root và xác định đúng đường dẫn SQLite. Biến môi trường ghi đè giá trị từ file. Giá trị mật khẩu được che khi biểu diễn. |
| Application startup | Tích hợp HTTP thật | PASS | Entry point `soc-graphrag-api` khởi động từ `backend/`. Uvicorn phục vụ tại `127.0.0.1:8000`. |
| Liveness | Tích hợp ASGI và HTTP thật | PASS | `GET /api/v1/health/live` trả `200` và `status=alive`. Khi Neo4j được dừng trong đợt khởi tạo, liveness vẫn trả `200`. |
| Readiness khi dependency sẵn sàng | Tích hợp SQLite thật, Neo4j thật và HTTP | PASS | `GET /api/v1/health/ready` trả `200` và báo cả hai dependency `available`. Lần chạy lại dùng file SQLite riêng dưới `data/.dev-check/`. |
| Readiness khi dependency không khả dụng | Tích hợp ASGI và kiểm thử gián đoạn thật | PASS | Lần chạy lại xác minh Neo4j driver qua cổng loopback không lắng nghe và SQLite qua đường dẫn không dùng được. API trả `503` với trạng thái theo từng dependency. Đợt khởi tạo cũng đã dừng riêng container Neo4j, quan sát `503` qua Vite rồi khởi động lại và xác nhận `200`. |
| SQLite read/write/rollback | Tích hợp SQLite local | PASS | Tạo bảng thử nghiệm, ghi, commit, đọc lại và xác nhận bản ghi trong transaction lỗi được rollback. Kiểm tra đóng connection và file SQLite không hợp lệ. |
| SQLite WAL và nhiều connection | Tích hợp SQLite local | PASS | Kiểm tra `journal_mode=wal`, `foreign_keys=1`, `busy_timeout=2000` và reader không thấy dữ liệu chưa commit của writer trên file thử nghiệm riêng. |
| Neo4j driver và server | Tích hợp thật | PASS | `verify_connectivity()` thành công, server báo `5.26.34 community`, `RETURN 1 AS ok` trả về `1`. |
| Docker Engine, Compose, image và volume | Tích hợp Docker thật | PASS | Engine trả về phiên bản và OS, `compose config --quiet` hợp lệ, manifest Docker Hub xác nhận tag Community cho `linux/amd64`. Container `healthy`, có volume riêng và hai cổng bind loopback. |
| Worker startup/shutdown | Kiểm thử tiến trình Windows | PASS | Worker chạy độc lập, ghi log startup và shutdown, nhận Ctrl+Break và thoát với mã `0`. |
| pytest | Bộ kiểm thử tự động | PASS | 5/5 bài đạt. Bộ test dùng một unit test cấu hình đường dẫn và các kiểm thử tích hợp ASGI, SQLite local và lỗi kết nối Bolt thật. Không mock dependency. |
| Ruff | Kiểm tra tĩnh | PASS | `ruff check backend scripts` đạt. |
| Dependency consistency | Kiểm tra manifest, lockfile và môi trường cài đặt | PASS | `uv lock --check` và `uv sync --locked` thành công. `uv pip check` xác nhận 29 package đã cài tương thích. |

## Kết quả kiểm thử frontend

| Kiểm tra | Loại kiểm tra | Kết quả | Quan sát |
|---|---|---|---|
| Cài từ lockfile | Cài đặt local | PASS | `npm ci` cài 24 package. `npm ls --all --depth=0` trả mã `0`. |
| TypeScript checking | Kiểm tra tĩnh | PASS | `npm run typecheck` chạy `tsc --noEmit` thành công. |
| Production build | Build local | PASS | `npm run build` tạo `frontend/dist/`. |
| Vite development server | Tích hợp HTTP thật | PASS | `GET http://127.0.0.1:5173/` trả `200` với tiêu đề System Status. |
| HTTP qua Vite proxy | Tích hợp HTTP thật | PASS | Cả hai health endpoint qua cổng `5173` trả `200` với API đang chạy. Khi API dừng, Vite trả `502`. |
| System Status và Check again | Trình duyệt trên ứng dụng thật | PASS | Trang hiển thị ba dịch vụ `Available`. Nút **Check again** gửi lại health request. Sau khi dừng API, nút hiển thị API `Unavailable` và hai dependency `Unknown`. Đợt khởi tạo đã kiểm tra thêm Neo4j `Unavailable` khi API và SQLite vẫn `Available`. |

Không có kiểm tra bắt buộc ở trạng thái FAIL, BLOCKED hoặc NOT TESTED. Triển khai production, ingestion và nghiệp vụ nằm ngoài DEV.01B.

## Lệnh đã thực thi

Các lệnh dưới đây được chạy từ root, trừ khối npm chạy trong `frontend/`. Lệnh khởi tạo được chạy ở đợt đầu. Đợt xác minh lại dùng container và image sẵn có.

```powershell
git init --initial-branch=main
git status --short --branch
git branch --show-current
git check-ignore .env data/metadata/soc-graphrag.sqlite3 data/.dev-check/recheck.sqlite3 frontend/dist/index.html

uv lock --check --project backend --managed-python --no-python-downloads
uv sync --locked --project backend --managed-python --no-python-downloads
uv pip check --python backend/.venv/Scripts/python.exe
backend/.venv/Scripts/ruff.exe check backend scripts
backend/.venv/Scripts/python.exe -m pytest backend -vv
backend/.venv/Scripts/python.exe scripts/verify-neo4j.py

docker version --format '{{.Server.Version}} {{.Server.Os}}/{{.Server.Arch}}'
docker compose version
docker buildx imagetools inspect neo4j:5.26.34
docker compose -p soc-graphrag-dev config --quiet
docker compose -p soc-graphrag-dev up -d --wait neo4j
docker compose -p soc-graphrag-dev ps --all
docker volume ls --filter 'label=com.docker.compose.project=soc-graphrag-dev' --format '{{.Name}}'
```

```powershell
npm.cmd ci --no-audit --no-fund --cache ../.npm-cache
npm.cmd ls --all --depth=0
npm.cmd run typecheck
npm.cmd run build
```

- Đọc phiên bản runtime và package bằng Python trong `.venv` qua `sys.version`, `sqlite3.sqlite_version` và `importlib.metadata.version()`.
- Dùng `Push-Location frontend` và Python qua stdin để kiểm tra `Settings()`, `.env` tại root, đường dẫn SQLite và độ ưu tiên cấu hình. Kiểm tra không in thông tin xác thực.
- Dùng `Start-Process` cho `backend/.venv/Scripts/soc-graphrag-api.exe` và `node node_modules/vite/bin/vite.js`. Gọi `Invoke-WebRequest` tới `/api/v1/health/live` và `/api/v1/health/ready` trực tiếp qua cổng `8000` và qua Vite cổng `5173`. Mở System Status trên trình duyệt và dùng nút **Check again** để xác minh kết quả hiển thị.
- Chạy `backend/.venv/Scripts/python.exe -m soc_graphrag.worker` trong nhóm tiến trình riêng và gửi Windows `CTRL_BREAK_EVENT` cho nhóm đó. Kiểm tra log startup, shutdown và mã thoát.
- Dùng `Get-NetTCPConnection`, `Get-CimInstance Win32_Process` và `Stop-Process` để xác minh và dừng đúng tiến trình thử nghiệm API/Vite. Đợt khởi tạo dùng `docker compose -p soc-graphrag-dev stop neo4j` và `up -d --wait neo4j` để kiểm tra gián đoạn và phục hồi Neo4j.

## Trạng thái cuối, sai lệch và blocker

| Thành phần | Trạng thái |
|---|---|
| Neo4j | `soc-graphrag-dev-neo4j-1` vẫn chạy, `healthy`. HTTP `127.0.0.1:7474`, Bolt `127.0.0.1:7687`. Volume giữ dữ liệu là `soc-graphrag-dev_neo4j-data`. |
| API và Vite | Tiến trình xác minh đã dừng. Không có listener trên `127.0.0.1:8000` và `127.0.0.1:5173` khi kết thúc. |
| Worker | Đã graceful shutdown trên Windows với mã thoát `0`. |
| Git | Nhánh `main`, chưa có commit. `.env` và dữ liệu chạy thử được ignore. |

Không có sai lệch so với các tiêu chí bắt buộc. Đợt xác minh lại giữ service Neo4j hiện có và dùng kết quả gián đoạn thật đã ghi nhận từ đợt khởi tạo, cùng các ca readiness lỗi chạy lại bằng pytest. Không có blocker tồn tại.

## Tái lập trên Windows PowerShell

Từ root repository, nếu chưa có `.env`, sao chép từ `.env.example` và đặt `SOC_NEO4J_PASSWORD` riêng cho môi trường phát triển. Khi dùng volume Neo4j đã khởi tạo, mật khẩu cấu hình phải khớp mật khẩu đang có trong volume.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv sync --project backend --locked --managed-python --no-python-downloads
npm.cmd --prefix frontend ci
docker compose -p soc-graphrag-dev up -d --wait neo4j
```

Mở một terminal tại root cho mỗi tiến trình và chạy lệnh tương ứng.

```powershell
uv run --project backend --locked --no-python-downloads soc-graphrag-api
uv run --project backend --locked --no-python-downloads soc-graphrag-worker
npm.cmd --prefix frontend run dev
```

Mở `http://127.0.0.1:5173` để kiểm tra System Status. Xem thêm [README](../README.md) để chạy kiểm thử và dừng service.

## Điều kiện chuyển sang DEV.02

DEV.01B đã đạt các điều kiện bàn giao. Hai lockfile đồng bộ được, API và worker khởi động độc lập, SQLite đọc/ghi và rollback được, Neo4j thật trả kết quả truy vấn, frontend lấy health qua proxy và bộ kiểm thử đạt. Dừng tại DEV.01B và chờ yêu cầu riêng cho DEV.02.
