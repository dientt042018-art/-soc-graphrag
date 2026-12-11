# INT.07D – OCSF Event Builder Integration

## Interface và ranh giới

`EventBuilderService(registry).build(mapped: MappingResult) -> EventBuildResult` dùng CDM5 `EventBuilder` gốc. Service chỉ gọi Builder khi Classification là `CLASSIFIED`, execution là `MAPPED` committable, và toàn bộ mapping reference, schema version/compile version/SHA-256, instance `MappingRegistry` và `PreparedMapping` khớp với lần thực thi. Service đối chiếu processing IDs, environment/source và raw refs có thứ tự với `SourceEvidence`. Việc yêu cầu cùng instance snapshot ngăn sử dụng lại kết quả với một registry vừa nạp, kể cả khi hai bộ tài nguyên có cùng ID và digest.

`EventBuildResult.mapping` mang nguyên kết quả upstream và diagnostics. `native` giữ kiểu `EventBuildResult` CDM5 nếu Builder đã chạy, kể cả khi CDM5 trả lỗi cấu trúc. Khi dừng ở boundary, `gate_issue` ghi mã lỗi và kết quả là `REJECTED` / `HOLD`. Lỗi từ Classification và Mapping Runtime vẫn đọc được qua `mapping`. Builder không đọc lại YAML hoặc chạy lại Classification và Mapping Runtime. Candidate là bản sao độc lập do CDM5 trả về. `BUILT` mang `PENDING_VALIDATION`, `NOT_RUN` cho schema validation bằng Toolkit và `NOT_ASSESSED` cho evidence quality.

## Ví dụ candidate

Fixture tổng hợp Suricata IPv6-ICMP có output so khớp độc lập. `cumulative_traffic` là object đúng với mapping revision hiện có. Candidate không có port vì protocol là `58`.

```json
{
  "class_uid": 4001,
  "category_uid": 4,
  "activity_id": 6,
  "type_uid": 400106,
  "metadata": {"version": "1.7.0", "product": {"name": "Suricata"}},
  "severity_id": 0,
  "time": 1642723200000,
  "start_time": 1642723200000,
  "end_time": 1642723201000,
  "src_endpoint": {"ip": "2001:db8::1"},
  "dst_endpoint": {"ip": "2001:db8::2"},
  "connection_info": {"direction_id": 0, "protocol_num": 58},
  "cumulative_traffic": {"bytes": 2, "packets": 1},
  "unmapped": {"suricata_flow_id": "1"}
}
```

OpenSSH fixture kiểm toàn bộ Authentication `3002/1/300201`, category `3`, product `OpenSSH sshd`, user, source endpoint, `status_id=1`, epoch time có evidence và allowlist `openssh_auth_method`. Ansible fixture kiểm toàn bộ Device Inventory Info `5001/2/500102`, category `5`, product `Ansible`, epoch time, hostname, IP, MAC và object OS. Ba mapping thực tế dùng scalar và object lồng. Một mapping fixture tạm kiểm array primitive `metadata.labels` và array object `metadata.extensions`, gồm thứ tự và giá trị rỗng. Sửa candidate trong test vẫn giữ nguyên staged writes, input và các candidate khác.

## Provenance

CDM5 tách `EventBuildProvenance` khỏi JSON, giữ nguyên processing run/unit IDs, environment/source, ordered raw refs, mapping ID/version/SHA-256 và transform revisions. Sidecar SOC giữ schema version/compile version/digest, rule trace, SourceEvidence và preparation trace gồm Ansible aliases. Schema SHA-256 của lượt kiểm chứng là `ab3f913a0c94f802b50cfea83514deed7e5da3c83de877647eb06dd28ead99dd`. Các refs mapping dùng đúng pin INT.07B. [Mapping revisions](int07b_mapping_config_report.md)

## Kiểm chứng dữ liệu thật

Harness tái sử dụng bước đọc pack, đối chiếu archive, provenance và SQLite tạm của INT.07C. Draft opt-in áp dụng ở cả hai chế độ. [Policy archive attribution](int07c_mapping_runtime_report.md)

| Nguồn | Raw | PARSED | MappingInput BUILT | CLASSIFIED | MAPPED | Candidate BUILT | Candidate REJECTED |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Suricata | 100 | 100 | 100 | 100 | 100 | 100 | 0 |
| OpenSSH | 29 | 29 | 29 | 0 | 0 | 0 | 29 |
| Ansible snapshots | 2 | 2 | 2 | 2 | 2 | 2 | 0 |
| Ansible facts fragments | 6 | 0 | 0 | 0 | 0 | 0 | 0 |
| **Tổng, archive attribution bật** | **137** | **131** | **131** | **102** | **102** | **102** | **29** |

Không có Event Builder issue cho 102 candidate thành công. Cả 4 candidate Suricata IPv6-ICMP giữ protocol 58 và không có port. 29 OpenSSH giữ `SOURCE_UNVERIFIED` với `PRODUCER_EVIDENCE_MISSING` và `TRUSTED_SYSLOG_TIME_MISSING`. Event Builder ghi `CLASSIFICATION_REQUIRED` cho các kết quả này. Sáu fragments dừng trước Builder với `INVALID_RECORD_STRUCTURE`.

| Nguồn, archive attribution tắt | PARSED | MappingInput BUILT | SOURCE_UNVERIFIED | CLASSIFIED | MAPPED | Candidate BUILT | Candidate REJECTED |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Suricata | 100 | 100 | 100 | 0 | 0 | 0 | 100 |
| OpenSSH | 29 | 29 | 29 | 0 | 0 | 0 | 29 |
| Ansible snapshots | 2 | 2 | 2 | 0 | 0 | 0 | 2 |
| Ansible facts fragments | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Khi attribution tắt, cả 131 MappingInput bị chặn với `CLASSIFICATION_REQUIRED` và 6 fragments vẫn dừng tại Parser. Raw bytes, receipts và trạng thái `PENDING` của 137 raw records giữ nguyên ở cả hai chế độ. `PENDING_VALIDATION` của candidate là trạng thái trả về trong tiến trình.

## Regression

| Kiểm tra | PASS | FAIL | BLOCKED |
| --- | ---: | ---: | ---: |
| SOC Event Builder unit tests | 20 | 0 | 0 |
| SOC Event Builder integration tests | 9 | 0 | 0 |
| Full backend pytest, gồm 29 test mới | 808 | 0 | 0 |
| CDM5 Event Builder suite MP.04 | 26 | 0 | 0 |
| CDM5 Mapping Runtime, Classification, RuleIndex, ConfigValidator và PreparedMapping | 76 | 0 | 0 |
| Script với và không archive attribution | 2 | 0 | 0 |
| Ruff check/format | 2 | 0 | 0 |
| uv lock check và cài đặt sạch từ lockfile | 2 | 0 | 0 |

Ca âm bao gồm thiếu execution, upstream không Classified, mapping `MISSING_DATA` / `INVALID_DATA` / `CONFLICT`, mismatch ở snapshot, schema, mapping ref và provenance, required field vắng, kiểu đích sai và đích ngoài writer plan. Kiểm thử chạy CDM5 và SQLite thật trong môi trường cục bộ. Fixture dùng dữ liệu tổng hợp. Các ca guard dùng mock để xác nhận Builder không truy cập file hoặc chạy lại Classification/Mapping Runtime. Không gọi dịch vụ mạng hoặc Toolkit. Cảnh báo deprecation của Starlette TestClient về HTTPX vẫn xuất hiện trong full pytest.

## Chạy lại và giới hạn

```powershell
uv run --project backend --locked python -B scripts/verify-event-builder.py --allow-draft --allow-archive-attribution
uv run --project backend --locked python -B scripts/verify-event-builder.py --allow-draft
```

Harness cần distribution CDM5, record pack cùng manifest và ZIP chính xác của INT.07C. Có thể truyền `--sample` và `--archive`. OpenSSH thật còn thiếu producer evidence và trusted year/timezone. Ba mapping còn ở draft. INT.07D dừng ở candidate OCSF trong bộ nhớ, trước Toolkit validation, Quality Gate và mọi thao tác lưu trữ. [Thiết kế INT.07](int07_design.md)
