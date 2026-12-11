# INT.07B – SOC OCSF Mapping Configurations

## Mapping revisions

Ba tài nguyên ở `resources/mapping_configs/` đã qua `ConfigPreflight` với OCSF 1.7.0. Cả ba giữ `draft` và preflight không phát warning. Lookup và Classification dùng các lớp CDM5 gốc. `.gitattributes` giữ LF cho YAML để SHA-256 theo bytes ổn định qua các checkout Git.

| Mapping ID | Version | Class / activity | SHA-256 | Khác biệt với CDM5 draft |
| --- | --- | --- | --- | --- |
| `suricata.flow` | `0.2.0` | `4001 / 6` | `302ccf1bcb6234d5ed05a8ae22aebdacccbdd5188d6e8a3dfa3ba08c53a773c7` | Thêm `ipv6-icmp: 58` vào rule S8 bên cạnh `icmpv6: 58`. Giữ port guard cho TCP, UDP và SCTP. |
| `linux_auth.ssh_login_accepted` | `0.1.0` | `3002 / 1` | `b6397eb1eefdd9a06a6cff195f3a4238ee2548b4b377b87f0df859a37b9fe2b2` | Giữ nguyên cấu hình, gồm trusted year/timezone cho L1. |
| `ansible.host_facts` | `0.1.0` | `5001 / 2` | `c91a5d5a91555746e3edfed1cfa28457c3dbd97d42392fbf0db0a2143d014a4a` | Giữ nguyên cấu hình. Các path `ansible_*` dùng alias từ Builder INT.06E. |

## Kiểm chứng đầu vào

Harness dùng repository SQLite tạm, Parser và Builder thật. Kiểm tra source reference bằng CDM5 `SourceReference`. Classification dùng snapshot SOC với draft opt-in. Bốn token Suricata `IPv6-ICMP` giữ nguyên trong dữ liệu. Test một bước `enum_lookup` gốc xác nhận cả `icmpv6` và `IPv6-ICMP` cho kết quả `58`.

| Nguồn | Raw | MappingInput | Classification | Độ phủ |
| --- | ---: | ---: | --- | --- |
| Suricata | 100 | 100 | 100 `SOURCE_UNVERIFIED` | 55 TCP, 41 UDP, 4 IPv6-ICMP. Timestamp có offset, IP và counters hợp lệ trên mẫu. Cả hai port có mặt trên 96 TCP/UDP và vắng trên 4 ICMP. |
| OpenSSH | 29 | 29 | 29 `SOURCE_UNVERIFIED` | `method`, `user`, `address`, `port` và `timestamp_text` hiện diện. `trusted_time_context` vắng ở cả 29. |
| Ansible snapshot | 2 | 2 | 2 `SOURCE_UNVERIFIED` | Đủ 8 alias được tham chiếu, gồm hostname, địa chỉ IPv4, interface, MAC, OS và timestamp gốc. Optional context fallback vắng ở cả hai. |
| Ansible facts rời | 6 | 0 | Không gọi | Parser từ chối với `INVALID_RECORD_STRUCTURE`. |

Ba fixture tổng hợp có evidence hợp lệ phân loại đúng `4001 / 6`, `3002 / 1` và `5001 / 2`. Fixture OpenSSH dùng trusted year/offset có chủ đích. Fixture trùng điều kiện với mapping ID khác trả `RULE_CONFLICT` dù khai báo priority. Các trường hợp lỗi gồm YAML malformed, trùng ID/revision, version sai, source reference sai cú pháp, target/enum sai và thiếu writer cho required target. Test sửa YAML sau khi nạp xác nhận snapshot cũ vẫn dùng đúng digest và config đã nạp.

## Regression

| Kiểm tra | PASS | FAIL | BLOCKED |
| --- | ---: | ---: | ---: |
| Backend mapping registry và integration tests mới | 19 | 0 | 0 |
| Backend full pytest, gồm 27 test INT.07A/B | 755 | 0 | 0 |
| CDM5 ConfigPreflight, RuleIndex, Classification, source resolver và lookup transform | 85 | 0 | 0 |
| Script tích hợp, 135 pack và 2 snapshot | 1 | 0 | 0 |
| Ruff check và format check | 2 | 0 | 0 |
| uv lock check và sync sạch | 2 | 0 | 0 |

Full backend pytest phát một cảnh báo deprecation của Starlette TestClient về HTTPX. SQLite, schema và mapping là tài nguyên thật cục bộ. Luồng thực nghiệm không gọi Kafka hoặc Gateway, và 137 raw records, receipts cùng trạng thái `PENDING` giữ nguyên.

## Điều kiện còn lại

Production activation còn cần phê duyệt ba draft và cấp producer evidence cho nguồn thực. OpenSSH cần year/timezone có bằng chứng. INT.07A/B xác minh kế hoạch cấu hình, lookup và Classification. Việc sinh OCSF event và chất lượng đầu ra thuộc các bước runtime sau. [Thiết kế INT.07](int07_design.md) · [Cách cấp tài nguyên CDM5](int07a_runtime_report.md)
