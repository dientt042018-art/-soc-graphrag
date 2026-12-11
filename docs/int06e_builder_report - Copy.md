# INT.06E – MappingInput Builder Implementation

## Interface và mã nguồn

`MappingInputBuilder().build(parsed: ParseResult, context: BuildContext) -> BuildResult` tạo `mapping_engine.models.MappingInput` và `mapping_engine.evidence_quality.SourceEvidence` thật. Caller cấp ID phiên chạy và đơn vị xử lý. SourceEvidence giữ chính đối tượng context và provenance của MappingInput. Builder chỉ đọc dữ liệu parser và tạo bản sao JSON trước khi chiếu các field.

| Trạng thái | Ý nghĩa |
| --- | --- |
| `BUILT` | Có MappingInput, SourceEvidence, preparation trace và issues. Producer hoặc time chưa có bằng chứng có thể để vắng. |
| `UPSTREAM_FAILED` | ParseResult không thành công. |
| `INVALID_INPUT` | Không qua validation đầu vào CDM5 hoặc bằng chứng thời gian P0. |
| `CONFIGURATION_ERROR` | Record nằm ngoài policy kênh hoặc phạm vi alias đã cấu hình. Alias file lỗi thì constructor báo lỗi cấu hình lúc nạp. |
| `EVIDENCE_CONFLICT` | Attestation khác raw/semantic scope, dữ liệu thời gian mâu thuẫn, hoặc alias xung đột. |

Thêm `normalization/mapping_input/` gồm Builder, model đầu vào/kết quả, alias JSON có version, source-channel policy, evidence, provenance và module duy nhất import CDM5. Thêm hai bộ test, `scripts/verify-mapping-input.py` và báo cáo này. Cập nhật thiết kế, `backend/pyproject.toml` và lockfile. PyYAML `6.0.4` và tzdata `2026.6` trên Windows vừa được khóa. Pydantic giữ `2.14.4`.

## BuildContext, nguồn và thời gian

- Policy `soc.source-channel@1.0.0` ánh xạ ba route P0 đã pin sang `eve_json`, `syslog_text`, `gathered_facts_json`. Kiểm profile/version, parser implementation/version, config/version, loại payload, root pointer và physical record. `original_event_type` cần token, rule ID và field evidence phù hợp.
- `ProducerAttestation` được cấp qua cấu hình đã phê duyệt hoặc caller nội bộ được tin cậy. Kiểm raw ID, digest, environment/source, binding khi được cung cấp, parser config reference và semantic rule. Khoảng hiệu lực dùng `[valid_from, valid_until)` so với `received_at` để kiểm phạm vi attestation. Thời điểm nhận không được sử dụng để suy ra thời gian sự kiện. Các ref opaque chỉ định bằng chứng đã được caller kiểm. Builder chưa có hệ thống xác thực người cấp, PKI hoặc resolver cho ref attestation.
- SSH cần năm và đúng một offset hoặc IANA zone. Với giờ lặp, fold phải có ref riêng. Giờ địa phương không tồn tại bị chặn. Offset kiểm cả miền giờ và phút. Snapshot time tùy chọn của Ansible phải do `collection_system` cung cấp, có offset, tối đa sáu chữ số thập phân và nhất quán với thời gian hiện có của record. Suricata dùng nguyên timestamp nguồn. Builder chưa chuyển epoch.
- Alias Ansible `soc.ansible.host-facts.aliases@1.0.0` được nạp một lần. SHA-256 tính trên bytes file. Tám path tương ứng hostname, ISO timestamp, IPv4 address/interface/macaddress, system, distribution và distribution version. Missing được bỏ qua, null tường minh vẫn có thể được chiếu. Alias sẵn có chỉ được dùng khi khớp kiểu và giá trị nếu nguồn cũng hiện diện. Xung đột dừng build và trả issue `CONFLICT`. Payload gốc và token Suricata `IPv6-ICMP` giữ nguyên.

## Ví dụ fixture

Đây là wire shape minh họa cho một SSH record đã parse với producer và trusted time vắng. Các ID và SHA-256 dưới đây chỉ minh họa hình dạng.

```json
{
  "parsed_record": {
    "kind": "physical_record",
    "data": {
      "program": "sshd",
      "result": "Accepted",
      "timestamp_text": "Jan  7 13:02:09",
      "hostname": "fixture-host",
      "method": "password",
      "user": "fixture",
      "address": "192.0.2.5",
      "port": 1010
    }
  },
  "source_context": {
    "environment_id": "00000000-0000-4000-8000-000000000001",
    "source_id": "00000000-0000-4000-8000-000000000002",
    "source_type": "syslog_text",
    "original_event_type": "ssh_login_accepted"
  },
  "provenance": {
    "processing_run_id": "fixture-run",
    "processing_unit_id": "fixture-unit",
    "raw_refs": [{
      "kind": "cdm.raw.record.v1",
      "raw_record_id": "00000000-0000-4000-8000-000000000003",
      "environment_id": "00000000-0000-4000-8000-000000000001",
      "source_id": "00000000-0000-4000-8000-000000000002",
      "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "adaptation_pointer": ""
    }]
  }
}
```

`SourceEvidence` của fixture giữ `context` và `provenance` trên, `attribution_refs=()`, `time=None` và hai issue `PRODUCER_EVIDENCE_MISSING`, `TRUSTED_SYSLOG_TIME_MISSING`, đều `INSUFFICIENT`. Trace giữ profile `openssh.auth@1.1.0`, implementation `text.generic@1.0.0`, config `openssh.auth.accepted@1.0.0` cùng digest, matched rule `openssh.accepted.password` và raw ref. Với Ansible có thêm alias trace như `/hostname` → `/ansible_hostname`, action `copied`, alias config ref và cùng raw ref.

## Kiểm chứng dữ liệu thật

Harness dùng SQLite thật trong thư mục tạm, Source Registry development và Kafka record DTO trong tiến trình. Pack và hai lát byte `ansible_facts` của ZIP được đọc giống INT.06D. Harness kiểm sidecar identity, raw ID, digest, source snapshot và provenance, rồi đọc lại SQLite để xác nhận trạng thái và receipts giữ nguyên. [Provenance ZIP từ INT.06D](int06d_parsing_report.md)

| Nguồn | ARCHIVED | DECODED | ADAPTED | PARSED | BUILT | Lỗi build | Classification |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| Suricata | 100 | 100 | 100 | 100 | 100 | 0 | 100 `SOURCE_UNVERIFIED` |
| OpenSSH | 29 | 29 | 29 | 29 | 29 | 0 | 29 `SOURCE_UNVERIFIED` |
| Ansible fragments | 6 | 6 | 6 | 0 | 0 | 6 `UPSTREAM_FAILED/INVALID_RECORD_STRUCTURE` | Không gọi |
| Ansible snapshot bổ sung | 2 | 2 | 2 | 2 | 2 | 0 | 2 `SOURCE_UNVERIFIED` |
| **Tổng** | **137** | **137** | **137** | **131** | **131** | **6** | **131 `SOURCE_UNVERIFIED`** |

Có 131 issue thiếu producer và 29 issue SSH thiếu trusted time trên các build thành công. Sáu fragment có issue `UPSTREAM_PARSE_FAILED`. Hai SQLite tạm giữ nguyên tổng 137 raw records, receipts và `PENDING`. Ba fixture tổng hợp có attribution hợp lệ được Classification chọn lần lượt class UID 4001, 3002 và 5001. Draft chỉ opt-in khi kiểm chứng với `allow_draft=True`.

## Chạy và xác minh dependency

Từ root workspace, sau khi dựng môi trường từ lockfile, dùng package CDM5 gốc trên `PYTHONPATH`. Test discovery của backend cũng được cấu hình path tại `backend/pyproject.toml`.

```powershell
$env:PYTHONPATH = (Resolve-Path .\CDM5).Path
uv run --project backend --locked python -B scripts/verify-mapping-input.py
```

Harness hỗ trợ `--sample` và `--archive` cho hai đầu vào chỉ đọc. Trong lượt này, `uv sync --locked --no-python-downloads --offline` dựng venv tạm sạch trên Python 3.12.16 Windows. Kiểm import chuẩn xác nhận Pydantic 2.14.4, PyYAML 6.0.4 và tzdata 2026.6. API và `.venv` backend hiện hữu được giữ nguyên. Một lượt thử trực tiếp bằng `.venv` cũ dừng ở bước thu thập test vì môi trường đó chưa có PyYAML. Kết quả dưới đây đến từ môi trường sạch đã đồng bộ lockfile.

| Kiểm tra trong môi trường phù hợp | PASS | FAIL | BLOCKED |
| --- | ---: | ---: | ---: |
| Builder unit tests | 35 | 0 | 0 |
| Builder integration tests | 5 | 0 | 0 |
| Full backend pytest, gồm 40 test Builder | 728 | 0 | 0 |
| CDM5 Classification và audit evidence | 24 | 0 | 0 |
| Script tích hợp trên mẫu thật | 1 | 0 | 0 |
| Ruff check và format check | 2 | 0 | 0 |
| uv lock check và import từ môi trường sạch | 2 | 0 | 0 |

Backend pytest phát một cảnh báo deprecation của Starlette TestClient về HTTPX.

## Hạn chế và công việc còn lại

INT.07 còn cần review và phê duyệt mapping resources, bổ sung `ipv6-icmp` vào bảng protocol theo revision, cung cấp bằng chứng producer và SSH time thực, cùng resolver và lifecycle processing IDs. Chưa có Mapping Runtime SOC, Event Builder, Toolkit, Quality Gate, normalized storage hoặc Worker trong bước này. Lượt chạy kết thúc ở contract MappingInput, sidecar và Classification kiểm chứng.
