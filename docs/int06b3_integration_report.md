# INT.06B-3 – Source Profiles & Integration Verification

## Profile và điều kiện nhận diện

Cả ba profile dùng schema 1, version `1.0.0`, pointer root và giữ nguyên kind. Selector so khớp chính xác cả hai hint trong source snapshot. Producer vẫn là candidate.

| Profile | Producer / Source type | Payload / Parser | Detection kiểm chứng trên mẫu |
| --- | --- | --- | --- |
| `suricata.eve` | `suricata` / `network-flow` | `JSON_OBJECT` / `structured` | `/flow` tồn tại và `/event_type` bằng chuỗi `flow`. Cả 100 record có `/flow` là object. |
| `openssh.auth` | `openssh` / `authentication` | `TEXT` / `text` | Dựa vào metadata và kind. Chưa kiểm chứng cú pháp OpenSSH ở bước này. |
| `ansible.facts` | `ansible` / `host-inventory` | `JSON_OBJECT` / `structured` | Dựa vào metadata và kind. Ba object `lsb` và ba object `memory_mb` có hai tập key rời nhau, nên profile chưa phân biệt được một object JSON bất kỳ nếu mang đúng source hints. |

## Kết quả tích hợp

Đọc file `records.jsonl` mẫu RussellMitchell ở project Simulator, SHA-256 `8d8f4a6d22185f09a3ea24bd019bb99256707370eeb53278fb6f29c81c0c964a`. Đối chiếu canonical Base64 và 135 digest provenance trước khi archive. Harness dùng SQLite tạm, migration 0001/0002, cấu hình Source Registry development, credential tạm và tọa độ delivery fixture trong tiến trình.

| Nguồn | Raw bytes | Archived | DECODED | SELECTED | ADAPTED | Lỗi Decoder / Selector / Adapter |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `suricata-01` | 50.573 | 100 | 100 | 100 | 100 | 0 / 0 / 0 |
| `linux-auth-01` | 4.612 | 29 | 29 | 29 | 29 | 0 / 0 / 0 |
| `ansible-01` | 1.467 | 6 | 6 | 6 | 6 | 0 / 0 / 0 |
| **Tổng** | **56.652** | **135** | **135** | **135** | **135** | **0 / 0 / 0** |

RawRepository đọc lại bytes, SHA-256, ID, metadata và source snapshot đúng với đường archive. Kết quả adaptation giữ reference và root pointer theo profile. So sánh snapshot trước và sau xác nhận 135 raw records, 135 receipts và 135 trạng thái `PENDING` giữ nguyên.

## Mở rộng bằng cấu hình

Provision nguồn fixture rồi nạp profile tạm `fixture.wrapper` với pointer `/wrapper/payload`. Cùng raw record trả `PROFILE_NOT_FOUND` với registry ban đầu và `ADAPTED` sau khi thêm profile. Sửa mảng trong payload đầu ra giữ nguyên wrapper đã decode và raw record. Năm trạng thái `PENDING` và receipts của fixture giữ nguyên.

| Ca âm | Mã và stage |
| --- | --- |
| Source hint khác | `SELECTION/PROFILE_NOT_FOUND` |
| Payload kind khác | `SELECTION/PAYLOAD_KIND_MISMATCH` |
| Detection sai | `SELECTION/STRUCTURE_MISMATCH` |
| Hai profile khớp | `SELECTION/PROFILE_AMBIGUOUS` |
| Pointer thiếu đích | `ADAPTATION/PAYLOAD_PATH_NOT_FOUND` |

## Regression

| Kiểm tra | PASS | FAIL | BLOCKED |
| --- | ---: | ---: | ---: |
| Decoder, Source Profile, Generic Adapter và tích hợp B-3 | 192 | 0 | 0 |
| Full backend pytest, đã bao gồm các ca trên | 528 | 0 | 0 |

Script `scripts/verify-source-adapter.py` chạy thành công. Ruff lint và format check đạt trên hai file Python mới. Full pytest có một cảnh báo deprecation từ Starlette TestClient.

## File, giới hạn và blocker

Thêm ba JSON trong `resources/source_profiles/`, `backend/tests/test_source_adapter_integration.py`, `scripts/verify-source-adapter.py` và báo cáo này. Cập nhật `docs/int06_design.md`.

Mẫu cục bộ có sẵn nên không trích lại archive. Script tích hợp dùng SQLite thật trong thư mục tạm và delivery fixture trong tiến trình. Kiểm chứng này kết thúc tại `AdaptResult`. Parser, MappingInput Builder và Normalization Worker thuộc các bước sau. Không có blocker.
