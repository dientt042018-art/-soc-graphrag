# FIX-CDM-01 – Kiểm chứng độc lập khỏi CDM5

## Kết quả

SOC nạp `soc_graphrag.cdm_core`, OCSF schema 1.7.0 và ba mapping từ checkout sản phẩm hoặc wheel. Checkout kiểm chứng nằm trong thư mục tạm, chứa mã nguồn và tài nguyên sản phẩm, có venv mới từ `backend/uv.lock` và không có thư mục `CDM5`. Các artifact đánh giá được cấp bằng đường dẫn tường minh tới một thư mục tạm riêng. Đầu ra harness Candidate Event khớp baseline ở cả hai chế độ.

## Trạng thái khi tiếp tục

Index rỗng. Working tree đã có 23 module kế thừa, schema bản sao đúng SHA-256, bước đổi import, installer và 29 file test/helper thích nghi. Ba ca hồi quy còn lỗi do fixture version `0.2.0` đã trùng revision Suricata đang hoạt động và ca tamper schema chưa cung cấp executable có digest hợp lệ. Lượt tiếp tục sửa hai fixture dùng revision đối chứng `0.3.0` và pin executable fixture trong đúng ca tamper schema. Cả ba ca kiểm thử tập trung đạt trước full regression. Lượt tiếp tục cũng hoàn tất đóng gói sdist và wheel, tài liệu cung cấp artifact và kiểm chứng checkout độc lập.

INT.07E chưa có pipeline validation/quality phía SOC khi rà soát. Core giữ Toolkit Adapter, Evidence Quality và Processing Decision kế thừa để gọi trực tiếp. Điểm kết thúc pipeline SOC hiện tại vẫn là Candidate Event. Các policy producer, trusted time, mapping draft và evidence quality dùng ngữ nghĩa đã kiểm chứng.

## Các dependency đã loại bỏ

| Trước refactoring | Đường dùng hiện tại |
| --- | --- |
| `infrastructure/cdm5.py` tìm distribution qua `SOC_CDM5_ROOT`, sửa `sys.path` | `cdm_core/resources.py` định vị tài nguyên SOC theo vị trí package hoặc checkout. `cdm_core/schema_snapshot.py` xác minh schema digest và compile version. |
| `infrastructure/cdm5_contract.py` và `normalization/mapping_input/cdm5_contract.py` chuyển tiếp top-level import | `soc_graphrag.cdm_core.contracts` dùng chung type identity của `MappingInput`, `SourceEvidence`, `MappingReference` và các kết quả runtime. |
| Backend pytest thêm `../CDM5` vào Python path | Pytest dùng package SOC cài từ lockfile. Suite nội bộ tại `backend/tests/cdm_core/`. |
| Mapping verifier mở draft trong cây research | Registry và các harness dùng `resources/mapping_configs/` của SOC. |
| Verifier tìm ZIP trong cây research và pack trong checkout Simulator | Script cần `--sample` / `--archive` khi dùng dữ liệu thật. Pytest lấy fixture từ hai biến test tường minh. |
| Toolkit Adapter trỏ tới binary và compiled schema bên trong CDM5 | Installer cung cấp binary vào `tools/ocsf-toolkit/bin/` và kèm các thông báo giấy phép. Schema của adapter nằm trong resource SOC. |

Không phát hiện dependency research ở Compose, Settings, file cấu hình mẫu hoặc entrypoint API/worker. Dependency Python vẫn được giải từ lockfile hiện có. Trên Windows, venv kiểm chứng có Python 3.12.16, PyYAML 6.0.4, Pydantic 2.14.4 và tzdata 2026.6.

## Cấu trúc và file

```text
backend/
  hatch_build.py
  src/soc_graphrag/cdm_core/
    contracts.py
    resources.py
    schema_snapshot.py
    mapping_engine/
    schema_registry/
    SOURCE_SHA256SUMS
  src/soc_graphrag/modules/normalization/
  tests/cdm_core/
  tests/conftest.py
  tests/test_cdm_core_resources.py
resources/
  mapping_configs/
  ocsf/
    ocsf-1.7.0.compiled.json
    LICENSE
    NOTICE
tools/ocsf-toolkit/
  install.py
  README.md
evaluation/README.md
```

- **Kế thừa** 23 file Python. Hai module Schema Registry và 21 module mapping gồm contract, config/YAML loader, conditions, reference resolver, preflight, schema checks, Classification, transforms, runtime, Event Builder, reports, Toolkit, evidence và processing decision. Danh sách từng file và digest của bản gốc nằm trong manifest. Các prototype store, graph projection và runtime artifacts của nghiên cứu nằm ngoài package. [Manifest runtime](../backend/src/soc_graphrag/cdm_core/SOURCE_SHA256SUMS)
- **Thích nghi** 29 file test/fixture helper từ Schema Registry và các suite mapping, transform, Toolkit, evidence, decision. Fixture dùng SOC revisions, dữ liệu tạo trong test và adapter mock có artifact pin riêng. Hai bài Toolkit CLI và một bài evidence tích hợp dùng binary thật. Ba test cũ về cơ chế bootstrap research được bỏ khi cơ chế đó được xóa. Một test mới xác nhận type identity nội bộ. [Manifest test](../backend/tests/cdm_core/SOURCE_SHA256SUMS)
- **Tạo hoặc cập nhật** `cdm_core/{contracts,resources,schema_snapshot}.py`, `backend/hatch_build.py`, `backend/pyproject.toml`, `.gitignore`, `.gitattributes`, tài nguyên `resources/ocsf/`, installer và tài liệu Toolkit. Đã chuyển các import tại `normalization/mapping_input/`, `normalization/mapping/`, `normalization/event_builder/` và các test liên quan. Đổi `test_cdm5_runtime.py` thành `test_cdm_core_resources.py`.
- **Sửa các verifier** `verify-source-adapter.py`, `verify-parsers.py`, `verify-mapping-input.py`, `verify-mapping-configs.py`, `verify-mapping-runtime.py` và `verify-event-builder.py`. `verify-mapping-configs.py --allow-draft --resources-only` vẫn kiểm được cấu hình chỉ với tài nguyên sản phẩm. [Cách cấp test artifacts](../evaluation/README.md)
- **Loại khỏi SOC** `backend/src/soc_graphrag/infrastructure/cdm5.py`, `backend/src/soc_graphrag/infrastructure/cdm5_contract.py` và `normalization/mapping_input/cdm5_contract.py`. Cập nhật README và thiết kế INT.06/07. Các báo cáo milestone cũ là lịch sử của những lượt chạy trước.

## Pin và xuất xứ

| Artifact hoặc manifest | SHA-256 |
| --- | --- |
| OCSF 1.7.0 compiled, compile version 1 | `ab3f913a0c94f802b50cfea83514deed7e5da3c83de877647eb06dd28ead99dd` |
| Manifest 23 file runtime gốc CDM5 | `7f6baf66807731291609570b055eb52ee4e3acd0f246d60b7fc7b3d490904783` |
| Manifest 29 file test/helper gốc CDM5 | `25cdca0e6032564bb0920d732507ced3762f14fdb9c9f16bc11b2b7bc716c343` |
| Toolkit v0.9.0 ZIP Windows AMD64 | `57e2dbd412f61bfc8b5940655b8d16f605bb6ee488a502f3dd5a379ac2267cae` |
| Toolkit v0.9.0 executable Windows AMD64 | `0b3e76b00797728baed9a6a351f271b942e1701f59d6442611a8caec4142cd22` |

Đối chiếu AST các định nghĩa hàm/lớp của cả 23 file kế thừa cho kết quả trùng khớp. Những thay đổi ở module kế thừa nằm ở import, đường dẫn/pin tài nguyên và định dạng. Compiled schema lấy từ artifact OCSF đã xác nhận ở INT.07A, giữ nguyên bytes và notices Apache-2.0. ZIP Toolkit khớp SHA-256 công bố. Installer xác minh binary và `--version`, lưu Apache-2.0 `LICENSE`, `NOTICE` và `THIRD_PARTY_LICENSES.md` từ release. Binary nằm ngoài Git. [Cài Toolkit](../tools/ocsf-toolkit/README.md) · [Release assets chính thức](https://github.com/ocsf/ocsf-toolkit/releases/expanded_assets/v0.9.0)

## Regression và parity

| Kiểm tra | PASS | FAIL | BLOCKED |
| --- | ---: | ---: | ---: |
| Full backend trước refactoring | 808 | 0 | 0 |
| Ba ca kiểm thử tập trung sau khi tiếp tục | 3 | 0 | 0 |
| Full backend trong checkout cô lập, gồm suite core | 1086 | 0 | 0 |
| Suite core chạy riêng, gồm 3 ca Toolkit thật | 280 | 0 | 0 |
| Harness kiểm chứng INT.06/07, gồm hai chế độ Candidate Event | 8 | 0 | 0 |
| Ruff check toàn backend, scripts, tools và format check các file liên quan | 2 | 0 | 0 |
| uv lock check, sync sạch, sdist/wheel và cài wheel | 4 | 0 | 0 |

Full regression dùng SQLite tạm. API kiểm liveness trong ASGI lifespan, gọi hai console entrypoint với test doubles cho coordinator, worker và server. Phép thử readiness hiện có kiểm lỗi kết nối Neo4j qua loopback. Toolkit chạy subprocess thật trên artifact test. Full pytest phát một cảnh báo deprecation có sẵn của Starlette TestClient về HTTPX.

| Nguồn | Attribution bật trước / sau | Attribution tắt trước / sau |
| --- | ---: | ---: |
| Suricata | 100 / 100 | 0 / 0 |
| Ansible snapshots | 2 / 2 | 0 / 0 |
| OpenSSH | 0 / 0 | 0 / 0 |
| Ansible fragments | 0 / 0 | 0 / 0 |

Ở cả hai lượt, 29 OpenSSH giữ `SOURCE_UNVERIFIED` và 6 fragments dừng ở Parser. Bảo toàn raw bytes, receipts và `PENDING` trên 137 bản ghi trong SQLite tạm. SHA-256 của JSON summary đã chuẩn hóa khớp toàn bộ trước/sau. Có attribution là `14702e1ab1a1acd1f9889e5d6b6c131362516674821cb43a766175280bc0f7ae`. Không có attribution là `69a136ea55c75e50e24f011328e8965c5b9488f5e369357480ee26ba86868cad`.

## Kiểm chứng độc lập và giới hạn

Checkout tạm chạy Python với `-I`. `__file__` của 26 module con CDM core và 41 module con normalization đều nằm dưới source SOC trong checkout đó. Không có import top-level `mapping_engine` hoặc `schema_registry`. Cài từ lockfile, nạp schema, preflight mapping, full Builder-to-Candidate và các entrypoint đều đạt. Đường build `uv build` tạo sdist, build wheel từ sdist và cài lại wheel. Wheel nạp schema đúng digest cùng ba mapping từ dữ liệu package.

PASS cho runtime SOC độc lập khỏi workspace nghiên cứu trên môi trường Windows đã kiểm chứng. Toolkit CLI mới có pin Windows AMD64. Kiểm chứng theo dữ liệu thật cần record pack, manifest và ZIP evaluation riêng. Các draft vẫn cần phê duyệt production, và OpenSSH thực tế vẫn thiếu producer evidence và trusted year/timezone. Hai hạn chế dữ liệu này không cản trở cài đặt hoặc chạy runtime nội bộ.
