# INT.07A – CDM5 Runtime Integration

## Kết quả

Boundary dùng chung ở `backend/src/soc_graphrag/infrastructure/cdm5.py` và `cdm5_contract.py`. MappingInput Builder dùng lại boundary này. Python dùng import chuẩn `schema_registry` và `mapping_engine`. Package root mặc định là `<workspace>/CDM5`, tính từ vị trí source SOC. `SOC_CDM5_ROOT` có thể trỏ tới một distribution khác bằng đường dẫn tuyệt đối. Tất cả package CDM5 trong một tiến trình phải đến từ cùng root. Chọn root trước lần import đầu tiên.

`load_schema()` mở `ocsf-1.7.0.compiled.json` dưới root đã chọn. SOC đối chiếu SHA-256 `ab3f913a0c94f802b50cfea83514deed7e5da3c83de877647eb06dd28ead99dd`, CDM5 kiểm OCSF 1.7.0 và compile version 1. Một instance upstream được tái sử dụng trong snapshot. Kiểm tra class, activity, type UID, `network_endpoint`, `user`, `os` và enum `device.os.type_id` thành công.

Python 3.12.16, Pydantic 2.14.4, PyYAML 6.0.4 và tzdata 2026.6 trên Windows được xác nhận với môi trường tạm mới từ `backend/uv.lock`. `ZoneInfo("Europe/Vienna")` resolve được. INT.07A/B dùng lại khai báo dependency INT.06E.

## Tái lập workspace

Git bỏ qua `CDM5/`. Để dựng runtime từ clone, cung cấp distribution CDM5 đã đối chiếu gồm `mapping_engine/`, `schema_registry/` và file schema compiled ở root. Các SHA-256 dưới đây là dấu vân tay kiểm chứng của distribution đã chạy. Mỗi dòng đầu vào manifest gồm đường dẫn POSIX tương đối, một dấu cách và SHA-256 của file, kết thúc LF. Dòng được xếp theo tên file `*.py` trong từng package.

| Package | Số file | SHA-256 manifest |
| --- | ---: | --- |
| `mapping_engine/` | 26 | `72c5f8bd607d44ca65ffd29ec5e7b9a62de608aa9d27660238fe0723d409f579` |
| `schema_registry/` | 2 | `99c7864a81ca3a613e9b86c56e0f15cb2532f6e54abf5dee5f056db427a6843a` |

Đã kiểm chứng từ thư mục tạm với `PYTHONPATH` bỏ trống trong hai cấu hình. Cấu hình thứ nhất dùng CDM5 mặc định của checkout. Cấu hình thứ hai dùng bản sao gồm hai package và một file schema qua `SOC_CDM5_ROOT`. Cả hai import được Builder và nạp cùng schema digest. Git clone và lockfile cần thêm distribution này mới tái lập được runtime. Kiểm chứng dữ liệu thật còn cần record pack và archive cục bộ.

Từ root checkout, dùng môi trường lockfile để kiểm tra riêng tài nguyên.

```powershell
uv run --project backend --locked python -B scripts/verify-mapping-configs.py --allow-draft --resources-only
```

## Kiểm thử

| Kiểm tra | PASS | FAIL | BLOCKED |
| --- | ---: | ---: | ---: |
| Probe môi trường sạch, root mặc định và root ngoài checkout | 2 | 0 | 0 |
| Backend runtime tests | 8 | 0 | 0 |
| CDM5 Schema Registry suites | 22 | 0 | 0 |

Venv tạm được dọn sau kiểm chứng. Các phép thử dùng schema thật và không gọi dịch vụ mạng hoặc kho dữ liệu SOC. [Regression tích hợp](int07b_mapping_config_report.md)
