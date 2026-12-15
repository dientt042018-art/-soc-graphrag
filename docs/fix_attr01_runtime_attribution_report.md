# FIX-ATTR.01 – Runtime Producer Attribution

## Contract và đường tin cậy

Người vận hành duyệt một policy trong JSON quản trị. CLI kiểm kiểu dữ liệu, producer/channel và rule được hỗ trợ, environment/source/client/binding cùng cửa sổ hiệu lực. `source_config.producer_attribution` lưu policy trong trường `approval` cùng `applied_at` do CLI cấp. Mỗi source có một approval trong snapshot P0. Thay nội dung của cùng policy ID yêu cầu tăng revision. Cấu hình development mặc định vẫn để trống approval.

| Trường policy JSON | Ý nghĩa |
| --- | --- |
| `policy_id`, `revision` | ID và revision số nguyên dương |
| `producer_type`, `source_channel` | Token theo contract INT.06E |
| `environment_id`, `source_id`, `client_id`, `binding_id` | Bốn UUIDv4 của binding đã được duyệt |
| `parser_reference` | `family`, `implementation_id`, `version` |
| `parser_config_reference` | `config_id`, `version`, `sha256` của bytes file config |
| `semantic_rule` | Rule đã khớp và cung cấp original event type |
| `approval_reference` | Reference truy vết dạng `namespace:identifier` |
| `valid_from`, `valid_until` | ISO 8601 có timezone, gồm đầu cửa sổ và loại trừ cuối |
| `trust_basis`, `scope` | `operator_approved_client_binding` cùng `development_replay` hoặc `production_source`. Client Log Replay Simulator yêu cầu `development_replay`. |

Gateway lấy source config từ Source Registry khi authorize. Raw Storage ghi snapshot đó cùng raw record. Sau Parser, runtime đối chiếu bốn ID, raw ID, SHA-256 của bytes, producer, channel, parser implementation, toàn bộ parser config reference và matched semantic evidence. Thời điểm nhận và authorize phải nằm trong cửa sổ hiệu lực và từ `applied_at` trở đi. Approval thiếu, sai cấu trúc, sai scope, ngoài hiệu lực, sai raw identity/digest hoặc lệch Parser cho diagnostics riêng và đi tiếp theo policy no-attribution hiện có.

Attestation hợp lệ dùng origin `approved_configuration` và được đưa vào `BuildContext`. `SourceEvidence` giữ approval reference và reference có policy ID, revision, scope, SHA-256 của approval đã áp dụng. Preparation trace giữ attestation. Stored event truy ngược snapshot qua raw reference của INT.07F. Retry hoặc restart đọc lại snapshot lịch sử với processing run/unit đã cấp. Đường evaluation có evidence provider riêng vẫn opt-in.

## Thao tác quản trị

Chuẩn bị file JSON theo bảng, lấy các UUID từ Source Registry và duyệt nguồn chứng cứ trước khi chọn `approval_reference`. Ví dụ route Suricata dùng `suricata`, `eve_json`, implementation `structured.generic@1.0.0`, config `suricata.eve.flow@1.0.0` và rule `suricata.flow`. Lấy digest của đúng file đã triển khai bằng `Get-FileHash resources/parser_configs/suricata_eve.json -Algorithm SHA256`, rồi đổi digest thành chữ thường trong JSON. Scope và khoảng hiệu lực do người vận hành quyết định.

```powershell
uv run --project backend --locked python scripts/provision-sources.py --expect-database "$socDb" --producer-approval "$approvalFile" --dry-run
uv run --project backend --locked python scripts/provision-sources.py --expect-database "$socDb" --producer-approval "$approvalFile" --backup "$socBackup"
```

`$socDb` phải khớp SQLite path đã cấu hình, `$approvalFile` là policy JSON và `$socBackup` là đường dẫn backup mới. Dry run kiểm tra binding và policy. Apply giữ nguyên các ID, kiểm tra backup rồi cập nhật source config trong transaction SQLite. Raw records và processing state đã lưu giữ nguyên.

## Kiểm chứng trên dữ liệu thực

Ba lượt dùng 135 RussellMitchell sample records và hai Ansible snapshots đã đối chiếu archive, draft opt-in và SQLite tạm. Runtime dùng hai approval tường minh dành riêng cho binding Suricata và Ansible trong DB kiểm thử. Verifier lấy context từ Source Registry, tạo envelope bằng contract Gateway và lưu bằng Raw Repository. Worker mặc định tự cấp attestation từ snapshot. Khâu Kafka transport dùng envelope kiểm thử trong tiến trình verifier. 102 event lưu được đều đã qua Toolkit CLI v0.9.0 thật.

| Lượt | Suricata READY/HOLD/FAILED | OpenSSH READY/HOLD/FAILED | Ansible READY/HOLD/FAILED | Event lưu |
| --- | --- | --- | --- | ---: |
| Runtime với approval | 100/0/0 | 0/29/0 | 2/0/6 | 102 |
| Runtime thiếu approval | 0/100/0 | 0/29/0 | 0/2/6 | 0 |
| Archive attribution opt-in | 100/0/0 | 0/29/0 | 2/0/6 | 102 |

Không có `RETRY_WAIT` cuối lượt. Sáu Ansible fragments bị Parser từ chối. Cả ba lượt kiểm record được thêm sau khi khởi chạy, tính toàn vẹn bytes và receipt, source/processing lineage và số event sau restart. Lượt runtime có approval lưu 102 event sau 22,984 giây cho 137 raw records, bao gồm polling và Toolkit. Lượt thiếu approval giữ 131 record ở `HOLD`. Ca OpenSSH có approval trong pytest vẫn ghi `TRUSTED_SYSLOG_TIME_MISSING` và không đạt `READY`.

```powershell
uv run --project backend --locked python -B scripts/verify-normalization-worker.py --allow-draft --sample "D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl" --archive "D:\CDM5\russellmitchell_no-pcaps.zip" --use-runtime-approval
```

Bỏ `--use-runtime-approval` để chạy đối chứng hoặc chọn `--allow-archive-attribution` cho lượt evaluation riêng.

## Files và regression

- Thêm `normalization/mapping_input/attribution.py` và `backend/tests/test_runtime_attribution.py`.
- Cập nhật `normalization/mapping_input/source_context.py`, `normalization/pipeline.py`, `source_registry/provisioning.py` và `acquisition/contracts.py` trong package `soc_graphrag`.
- Cập nhật `scripts/provision-sources.py`, `scripts/verify-source-adapter.py`, `scripts/verify-normalization-worker.py`, README và thiết kế INT.07.

| Kiểm thử | Kết quả |
| --- | --- |
| FIX-ATTR.01 pytest | 18 PASS |
| Full backend pytest | 1.135 PASS, 786 subtest PASS, 0 FAIL, 0 SKIP, 1 cảnh báo deprecation từ Starlette TestClient |
| Ruff check backend/scripts, format trên sáu file Python và uv lock check offline | PASS |

Test tập trung dùng SQLite thật, Toolkit mock khi kiểm retry và một CLI provisioning thật trên DB tạm. Verifier dữ liệu thực dùng Toolkit CLI thật. Full regression cần socket loopback cho Windows TestClient và sử dụng hai artifact qua `SOC_TEST_RUSSELL_SAMPLE` và `SOC_TEST_RUSSELL_ARCHIVE`.

Chính sách dựa trên review của người vận hành và độ tin cậy của client, Source Registry và đường transport nội bộ. Phạm vi P0 giữ một approval theo binding và một semantic rule trên mỗi source snapshot. Production cần approval có căn cứ, mapping đủ điều kiện và trusted time cho các nguồn cần thời gian riêng. Triển khai dùng schema SQLite hiện hành.
