# INT.07C – Classification & Mapping Runtime

## Interface

`MappingService(registry, time_zones=...).map(built: BuildResult) -> MappingResult` nhận kết quả INT.06E. Service kiểm envelope CDM5, SourceEvidence, raw reference, evidence scope và digest của envelope đã build. Classification và MappingRuntime gốc dùng chung RuleIndex và SchemaRegistry. Chỉ quyết định `CLASSIFIED` với đầy đủ `MappingReference` khớp snapshot mới được thực thi. Sai reference sau Classification giữ nguyên quyết định và ghi `MAPPING_REFERENCE_MISMATCH`. Runtime giữ nguyên `MAPPED`, `MISSING_DATA`, `INVALID_DATA`, `CONFLICT` và `ERROR`.

`MappingResult.execution` là `MappingExecutionResult` CDM5 gốc, gồm staged writes, rule trace, mapping issues, required targets, source usage và transform revisions. Kết quả cũng giữ schema version, compile version và digest, sidecar và preparation trace. Processing IDs và raw reference `cdm.raw.record.v1` đi từ Builder vào runtime. Runtime trả bản sao raw refs trong provenance. Kiểm thử xác nhận chạy lặp cùng kết quả, input và YAML snapshot không bị sửa, ref có digest sai không thể chọn revision khác.

Cả ba mapping SOC giữ ID, revision, SHA-256 và trạng thái draft của INT.07B. Caller nạp draft qua opt-in, và nếu dùng IANA zone thì cấp trước `ZoneInfo` theo key. [Các revision và SHA-256](int07b_mapping_config_report.md)

## Attribution với phạm vi archive

Policy harness `russellmitchell-archive-v1` chỉ chạy với `--allow-archive-attribution`. Policy đối chiếu manifest, SHA-256 pack `8d8f4a6d22185f09a3ea24bd019bb99256707370eeb53278fb6f29c81c0c964a`, SHA-256 ZIP `51a03f51daea0fbbdcfe9b8abe0dbbe10633716f4f98074f861204a162ee1978`, SHA-256 các tài liệu nguồn và chính xác từng vùng byte. Harness kiểm ranh giới dòng và số dòng với log, JSON pointer với fragments, vùng object `ansible_facts` với hai snapshot. Các refs lưu member/offset/digest để truy lại mà không mang payload.

| Nguồn | Căn cứ và quyết định |
| --- | --- |
| Suricata | `gather/mail/configs/suricata/suricata.yaml` khai báo EVE ghi file `eve.json` dưới `/var/log/suricata`. Cấu hình thu thập host mail liệt kê thư mục log và config của Suricata, còn task fetch mô tả sao chép log/config vào archive. Kết hợp với exact line bytes tại `gather/mail/logs/suricata/eve.json`, harness cấp attribution cho 100 EVE flow của đúng archive. |
| Ansible | Task `kyoushi-gather/tasks/facts.yml` dùng `ansible.builtin.copy` ghi facts template, defaults ràng buộc đích theo host inventory và `facts.json`. Hai object `ansible_facts` nguyên byte khớp host facts snapshot trong archive. Attribution chỉ cấp cho hai snapshot này. |
| OpenSSH | 29 dòng đối chiếu byte chính xác với các member `auth.log` hoặc `auth.log.1`. Đây là syslog dùng chung. Nhãn `sshd` trong dòng và kết quả parsing chưa đủ căn cứ để gắn producer cho từng record. Thiếu năm/múi giờ có chứng cứ. |

ProducerAttestation được cấp từ caller nội bộ có thẩm quyền hoặc cấu hình được quản trị phê duyệt. Builder và service kiểm environment/source, binding của bản ghi đã archive, raw ID, digest, khoảng hiệu lực tại thời điểm nhận, parser config reference và semantic rule. Khoảng hiệu lực một phút của harness chỉ áp dụng cho lần ingest kiểm thử cục bộ. Attestation của harness dựa trên artifact và cấu hình thu thập đi kèm, trong phạm vi bản ZIP đã đối chiếu. Các refs không đại diện cho chữ ký của producer hay quyết định phê duyệt nguồn production.

## Dữ liệu thật

| Nguồn | Raw | PARSED | BUILT | CLASSIFIED | SOURCE_UNVERIFIED | Mapping status / diagnostics |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Suricata | 100 | 100 | 100 | 100 | 0 | 100 `MAPPED`. 55 TCP, 41 UDP, 4 IPv6-ICMP. Cả 4 ICMP cho protocol 58 và bỏ qua port. |
| OpenSSH | 29 | 29 | 29 | 0 | 29 | Không thực thi. 29 `PRODUCER_EVIDENCE_MISSING` và 29 `TRUSTED_SYSLOG_TIME_MISSING`. |
| Ansible snapshots | 2 | 2 | 2 | 2 | 0 | 2 `MAPPED` qua alias trace của Builder. |
| Ansible facts fragments | 6 | 0 | 0 | 0 | 0 | 6 `INVALID_RECORD_STRUCTURE` từ Parser. |
| **Tổng** | **137** | **131** | **131** | **102** | **29** | **102 MAPPED** |

102 lượt thực thi trên artifact không phát mapping issue. Khi tắt archive attribution, 131 input giữ `SOURCE_UNVERIFIED` và không có lượt thực thi nào. SQLite tạm giữ nguyên 137 raw records, receipts và trạng thái `PENDING` ở cả hai chế độ.

## Fixture tổng hợp và staged writes

| Fixture | Trích staged writes hoặc kết quả |
| --- | --- |
| Suricata IPv6-ICMP | `connection_info.protocol_num = 58`, `src_endpoint.ip = 2001:db8::1`, `time = 1642723200000`, `cumulative_traffic.bytes = 2`. S6/S7 `SKIPPED`. Fixture TCP/UDP kiểm riêng hai port, thời gian và traffic. |
| OpenSSH Accepted có year/IANA zone | `user.name = fixture`, `src_endpoint.ip = 192.0.2.5`, `src_endpoint.port = 1010`, `status_id = 1`, `time = 1641556929000`. Capture `method` giữ trong unmapped allowlist. |
| OpenSSH Accepted thiếu trusted time | `MISSING_DATA` giữ staged writes khác, L1 có `INPUT_MISSING` và time có `REQUIRED_TARGET_MISSING`. |
| Ansible host facts | `device.hostname = fixture`, `device.ip = 192.0.2.1`, `device.mac = 02:00:00:00:00:0a`, `device.os.type_id = 200`, `time = 1641560529000`. A4 ghi ref alias cho MAC. |

Các fixture kiểm đủ bốn kết quả Classification không cho phép thực thi, đồng thời kiểm lỗi data qua normalize IP, `CONFLICT` qua coalesce, `ERROR` do prepared config lỗi và mismatch ở ranh giới snapshot. Hai phép thử mở rộng dùng cấu hình tạm. Một producer Suricata với hai event token chọn hai mapping. Suricata và Ansible cùng đến class `4001` qua hai mapping khác nhau.

## Chạy kiểm chứng

```powershell
uv run --project backend --locked python -B scripts/verify-mapping-runtime.py --allow-draft --allow-archive-attribution
```

Bỏ `--allow-archive-attribution` để chạy baseline. Harness cần pack, manifest cạnh pack và ZIP đúng digest. Có thể truyền `--sample` và `--archive`. Các phép thử dùng Python 3.12.16 từ lockfile, SQLite tạm và CDM5 thật. Không gọi Gateway, Kafka hoặc Toolkit.

| Kiểm tra | PASS | FAIL | BLOCKED |
| --- | ---: | ---: | ---: |
| INT.07C integration tests | 24 | 0 | 0 |
| Full backend pytest, gồm INT.07C | 779 | 0 | 0 |
| CDM5 Classification, RuleIndex, Transform và Mapping Runtime suites | 110 | 0 | 0 |
| Harness với và không archive attribution | 2 | 0 | 0 |
| Ruff check và format check | 2 | 0 | 0 |
| uv lock check và cài từ lockfile | 2 | 0 | 0 |

Full backend pytest phát cảnh báo deprecation Starlette TestClient về HTTPX. Để kích hoạt production còn cần phê duyệt các draft và cấp producer evidence cho nguồn thực. Để kiểm chứng OpenSSH thật cần bằng chứng gắn producer với record và year/timezone có căn cứ. INT.07C dừng ở staged writes và diagnostics. [Thiết kế INT.07](int07_design.md)
