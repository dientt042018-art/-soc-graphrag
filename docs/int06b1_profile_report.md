# INT.06B-1 – Source Profile Models, Loader, Registry & Selector

## Interface và kết quả

- `load_profile(path: Path)` trả profile đã xác thực và `ProfileReference` gồm ID, version và SHA-256 của file gốc. Lỗi cấu hình trả qua `ProfileConfigError` với mã cố định.
- `ProfileRegistry.from_directory(directory: Path)` tạo snapshot cấu hình bất biến. `ProfileRegistry(profiles)` nhận các profile đã load để inject trong test. Selector chỉ dùng dữ liệu trong snapshot.
- `ProfileSelector(registry).select(decoded)` trả trạng thái, mã lý do và reference cùng căn cứ khi chọn được đúng một profile. Profile khai báo parser route và producer candidate.
- Các field trong snapshot và cấu hình development khớp `producer_hint` và `source_type_hint`. Các cặp giá trị đối chiếu là `suricata` / `network-flow`, `openssh` / `authentication` và `ansible` / `host-inventory`. Test dùng hint tổng hợp.

## Kiểm thử

| Kiểm tra | Kết quả |
| --- | --- |
| `test_source_profiles.py` | 74/74 PASS. Bao phủ validation, SHA-256, snapshot, RFC 6901, so sánh scalar theo kiểu, các trạng thái chọn profile và chọn qua fixture mới. |
| `test_payload_decoder.py` | 84/84 PASS, gồm hai ca RawRepository dùng SQLite tạm. |
| Ruff | `check` và `format --check` PASS trên 16 file Python liên quan. |

Chạy pytest trên Python 3.12.16. Ca registry và selector dùng file JSON tạm cùng raw record tổng hợp. Ca chọn profile sau khi file bị xóa xác nhận selector không đọc lại file.

## File, giới hạn và blocker

- Thêm `backend/src/soc_graphrag/modules/normalization/source_adapter/{__init__,models,profile_loader,registry,selector,json_pointer}.py` và `backend/tests/test_source_profiles.py`.
- Cập nhật `docs/int06_design.md` và thêm báo cáo này.
- Giới hạn P0 gồm 128 profile, 65.536 byte mỗi file, 64 rule detection mỗi profile và 512 ký tự mỗi pointer. Registry chỉ giữ một version cho mỗi ID. Fixture media và producer chỉ dùng trong test.
- Không có blocker hoặc sai lệch phát hiện. Generic Adapter, Parser và profile sản phẩm thuộc các bước tiếp theo.
