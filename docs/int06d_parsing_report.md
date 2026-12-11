# INT.06D – Source-specific Parsing Rules & Integration

## Data audit

Mẫu RussellMitchell dùng file `records.jsonl` của Simulator ở chế độ chỉ đọc, SHA-256 `8d8f4a6d22185f09a3ea24bd019bb99256707370eeb53278fb6f29c81c0c964a`. Mỗi dòng pack là một record, với raw bytes khôi phục từ Base64 và kiểm tra bằng checksum provenance.

| Nguồn | Record boundary và coverage | Khoảng trống đối với draft |
| --- | --- | --- |
| Suricata | 100 dòng EVE JSON nguyên vẹn có LF. `event_type`, `timestamp`, `src_ip`, `dest_ip`, `proto`, `flow.start` và `flow.end` là string ở 100/100. `flow` là object, `flow_id` và bốn bộ đếm bytes/packets là integer ở 100/100. Có 55 TCP, 41 UDP, 4 IPv6-ICMP. Cả hai port có ở 96/100 và vắng ở 4 IPv6-ICMP. | Rule kiểm cấu trúc và lưu nguyên EVE object. Draft dùng token `ICMPV6` trong bảng protocol, chưa bao phủ chính tả `IPv6-ICMP` của 4 record. Việc kiểm IP, port, giá trị bộ đếm và chuẩn hóa enum thuộc Mapping. |
| OpenSSH | 29 dòng syslog kết thúc LF. Cả 29 là `sshd` Accepted publickey từ IPv4, với phần đuôi RSA SHA-256. Mỗi dòng có host, PID, user, peer address, port và timestamp dạng tháng/ngày/giờ. | Có các key draft cần và `original_event_type=ssh_login_accepted`. Bản ghi thiếu năm và múi giờ đáng tin cậy cho phép chuyển epoch. Password, IPv6 và CRLF được kiểm bằng fixture tổng hợp. |
| Ansible từ pack | Sáu object JSON được cắt đúng biên, không có line ending. Ba object `lsb` có các key string `codename`, `description`, `id`, `major_release`, `release`. Ba object `memory_mb` có `nocache`, `real`, `swap` dạng object. | Các fact rời thiếu hostname, thời điểm snapshot, IPv4 và thông tin hệ điều hành đầy đủ dùng trong draft. Cả sáu bị từ chối ở Parser. |

### Kiểm tra có giới hạn ZIP gốc

Central directory có 22 member `gather/<host>/facts.json`, từ 487.988 đến 1.146.862 byte. Tất cả object root vượt cap raw 262.144 byte. Trong ba member gốc của các fact rời, hai object `ansible_facts` đủ trường và nằm trong cap. Object của member `gather/mail/facts.json` dài 451.518 byte. Harness chỉ mở hai member đã chọn, đọc tối đa 1 MiB mỗi member và đưa lát byte gốc của object `ansible_facts` vào SQLite tạm. Byte end là exclusive.

| Member | Byte range | SHA-256 của record |
| --- | --- | --- |
| `gather/inet-dns/facts.json` | `[23929,267137)`, 243.208 byte | `83c6bfabd0f4cc3eebf43996d1ba8bdf388caa9520a0987a457e2cdac9cdafa9` |
| `gather/davey_mail/facts.json` | `[25073,284140)`, 259.067 byte | `6c43780fe2d3a30374ec49fbe968c0760576806d66cd8870fa40402f72b83d7c` |

Hai snapshot có hostname, `date_time.iso8601`, `default_ipv4.address/interface/macaddress`, system, distribution và distribution_version. Các field liên quan trùng giá trị với alias `ansible_*` ở object cha. Parser giữ đúng key gốc. Draft cần lớp alias ở Builder mới đọc được trực tiếp. Harness xuất digest member, digest record và byte range riêng, giữ bằng chứng gốc mà không thêm metadata vào payload hoặc contract lưu trữ.

## Rule, route và ParsedRecord

| Profile `1.1.0` | Config `1.0.0` | Recognition và preflight |
| --- | --- | --- |
| `suricata.eve` | `suricata.eve.flow` | `structured`, event type `flow` và core EVE fields đúng kiểu, không yêu cầu port. PASS. |
| `openssh.auth` | `openssh.auth.accepted` | `text`, fullmatch hai dạng `publickey` và `password` với IPv4/IPv6, LF/CRLF hoặc không có terminator. PASS. |
| `ansible.facts` | `ansible.facts.host` | `structured`, yêu cầu các trường host, thời điểm, địa chỉ và hệ điều hành. PASS. |

Ba profile chỉ đổi route config ID và version. Preflight production không có route bị chặn. Fixture route thiếu config, sai family, family chưa đăng ký hoặc output kind sai trả đúng mã lỗi. Parser family và contract hiện có đáp ứng phạm vi này.

Ví dụ `ParsedRecord` cho fixture OpenSSH có `kind=physical_record`, `original_event_type=ssh_login_accepted`, `producer_candidate=openssh` và `data` như dưới đây. Record còn giữ raw reference, source snapshot, SHA-256, root pointer, parser reference, config reference và evidence từ rule đã khớp.

```json
{
  "timestamp_text": "Jan  7 13:02:09",
  "hostname": "fixture-host",
  "program": "sshd",
  "result": "Accepted",
  "method": "password",
  "user": "fixture",
  "address": "2001:db8::2",
  "port": 12345
}
```

## Kiểm chứng SQLite

| Nguồn | ARCHIVED | DECODED | ADAPTED | PARSED | REJECTED | CONFIGURATION_ERROR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Suricata từ pack | 100 | 100 | 100 | 100 | 0 | 0 |
| OpenSSH từ pack | 29 | 29 | 29 | 29 | 0 | 0 |
| Ansible từ pack | 6 | 6 | 6 | 0 | 6 | 0 |
| **Tổng pack** | **135** | **135** | **135** | **129** | **6** | **0** |
| Ansible bổ sung | 2 | 2 | 2 | 2 | 0 | 0 |

Sáu ca từ chối đều là `INVALID_RECORD_STRUCTURE`. Kiểm tra trước và sau xác nhận raw bytes, hash, ID, source snapshot, receipts và 137 trạng thái `PENDING` giữ nguyên qua hai DB tạm. Harness dùng delivery fixture trong tiến trình. Ca mở rộng dùng config mới để chọn một object lồng nhau cho nguồn fixture, giữ nguyên wrapper và raw provenance.

## Regression, file và blocker

| Kiểm tra | PASS | FAIL | BLOCKED |
| --- | ---: | ---: | ---: |
| INT.06, gồm 24 ca tích hợp mới | 352 | 0 | 0 |
| Full backend pytest trong môi trường sạch | 688 | 0 | 0 |

`uv lock --check --offline` đạt và `uv sync --locked --no-python-downloads` cài 31 gói vào môi trường tạm riêng trên Python 3.12.16 Windows. Ruff lint và format check đều đạt. Full backend pytest có một cảnh báo deprecation từ Starlette TestClient.

- Thêm `resources/parser_configs/`, `backend/tests/test_parser_integration.py`, `scripts/verify-parsers.py` và báo cáo này. Cập nhật ba Source Profiles, thiết kế và assertion regression đọc các profile đã đổi version/route.
- Không có blocker cho parsing Ansible nguyên object đã chọn. Alias Ansible, chuẩn hóa protocol IPv6-ICMP và trusted time cho SSH còn thuộc bước tạo hoặc xử lý MappingInput. Không phát sinh producer VERIFIED, OCSF candidate hoặc quality READY.
