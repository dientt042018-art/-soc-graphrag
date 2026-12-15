# FIX.05B – Parser Extension

**Nghiệm thu Parser.** PASS trên **266/266** bản ghi Development qua Decoder → Adapter → ParserService. Luồng Flow/OpenSSH giữ **81 Candidate Event** có timestamp khớp nguồn. Hồi quy mở rộng còn **37 FAIL** đã được đối chiếu với baseline. Kết quả này chỉ xác nhận phạm vi Parser Extension và hai đường tạo Candidate hiện có.

## Tích hợp và phạm vi

- Đọc toàn bộ `D:\FIX05B\README_FIX05B.md` và `FIX05B.patch`. Working tree tại checkpoint `268bbf7` đã chứa đủ bốn file chỉnh sửa và năm file mới từ patch. Kiểm tra hunk theo chiều ngược ở chế độ chỉ kiểm tra trước khi sửa. SHA-256 của patch là `70010f415984b8a851be34d63af1fa4efe3583e78eec9f2277f3869f3191d2bd`. Không áp dụng lại patch.
- `parsers/service.py` bổ sung sáu route theo README và giữ lookup producer + log hint, ba route trước đó và legacy aliases. Sau khi nhận `ParserOutput`, Guard so event type do handler cung cấp với canonical type `route.log_type`. Bất đồng trả `REJECTED/UNSUPPORTED_RECORD_TYPE` trước khi tạo `ParsedRecord`. Kiểm tra alias `ssh-accepted` cho kết quả canonical `ssh_login_accepted`.
- Giữ schema/config registry, StructuredParser và TextParser. Ba loại Audit dùng một handler `key_value` và cùng config `linux.audit.pam`; handler xác định loại thực từ header. Timestamp, serial, PID, UID và sentinel vẫn là token nguồn. Apache dùng hai rule Combined/vhost trong cùng config TextParser. Ba route Suricata dùng config riêng để so `/event_type`. Flow giữ config ID và dùng version `1.2.0` do patch cung cấp.
- Các thay đổi bổ sung ngoài `service.py` gồm format handler Audit mới, test mới `test_parser_extension.py`, mở rộng test Development trong `test_source_adapter_integration.py` và cập nhật hai fixture trong `test_parser_integration.py`. Fixture preflight kiểm đủ config mới. Fixture mở rộng một parser thử nghiệm khai báo canonical type trùng loại handler phát ra, còn ca xung đột được kiểm riêng. Các assertion regression đang fail được giữ nguyên.

## Development Dataset

Chạy bằng Python **3.12.16** của backend. Test đọc `manifest.json` và `provenance.jsonl`, seek mỗi file raw theo offset/size và đối chiếu SHA-256. Nạp registry/config/source profiles thực tế từ working tree. Cả 266 dòng Decode thành công và Adapter trả chính object decode qua `BYPASSED`. So canonical event type, parser family, config ID, mapping source type và raw identity trên từng kết quả `PARSED`.

| Nhóm | Canonical type | Config | Mapping source type | PARSED | Candidate BUILT |
|---|---|---|---|---:|---:|
| Suricata Flow | `flow` | `suricata.eve.flow` | `eve_json` | 52 | 52 |
| Suricata Alert | `alert` | `suricata.eve.alert` | `eve_json` | 9 | 0 |
| Suricata DNS | `dns` | `suricata.eve.dns` | `eve_json` | 22 | 0 |
| OpenSSH Login Success | `ssh_login_accepted` | `openssh.auth.accepted` | `syslog_text` | 29 | 29 |
| Linux Audit USER_AUTH | `user_auth` | `linux.audit.pam` | `audit_text` | 7 | 0 |
| Linux Audit USER_ACCT | `user_acct` | `linux.audit.pam` | `audit_text` | 28 | 0 |
| Linux Audit USER_START | `user_start` | `linux.audit.pam` | `audit_text` | 23 | 0 |
| Apache HTTP Request | `http_request` | `apache.access.request` | `apache_access_text` | 96 | 0 |
| **Tổng** | | | | **266** | **81** |

Toàn bộ 266 bản ghi đi tiếp qua Mapping Input Builder trong phép thử. 185 bản ghi thuộc sáu route mới nhận `NO_MATCH` và không có mapping execution, đúng với scope chưa thêm mapping. 52 Flow và 29 OpenSSH đi qua Mapping và Event Builder thật trong cùng process. So class UID 4001/3002 và epoch ms với đồng hồ gốc. Time Context cho SSH được đối chiếu theo từng SHA-256 với pack Simulator đã có, chỉ đọc.

## Ca từ chối và tính tương thích

- **31/31** Alert/DNS thật bị từ chối khi đổi hint thành `flow` trong bộ nhớ. Equals rule của Flow chặn trước Mapping. Không tạo `ParsedRecord`.
- **58/58** bản ghi Audit thật bị từ chối khi đổi hint sang một trong hai route Audit cùng config nhưng khác header. Guard trả đúng `UNSUPPORTED_RECORD_TYPE` dù handler hỗ trợ loại thật. Không tạo `ParsedRecord`.
- Fixture Audit kiểm quoted values, escape, nested message, epoch/serial nguyên dạng, sentinel, duplicate key trong/ngoài message, header malformed, loại ngoài allowlist, dòng ghép và field xung đột. Fixture Apache vhost+Combined kiểm IPv6, request target `*`, CRLF và escaped User-Agent. Kiểm thêm route chưa đăng ký và alias OpenSSH.

## Hồi quy và kết quả còn tồn tại

| Lượt chạy | Kết quả |
|---|---|
| Trước khi ghép route và Guard, patch đã có | 153 PASS, 8 FAIL, 3 SKIP trong các module Parser và Adapter integration. Một failure do test inventory còn kỳ vọng tập config trước patch. Bảy failure khác đã có trước khi ghép. |
| `test_parser_extension.py` và `test_source_adapter_integration.py` | **17 PASS, 1 SKIP**. Ca dùng toàn bộ Development đã chạy. Skip là fixture pack lịch sử. |
| Hồi quy mở rộng 14 module Source Profiles, Adapter, Parser, Mapping Input, Registry, Runtime và Event Builder | **302 PASS, 37 FAIL, 8 SKIP**. Tất cả 37 failure đã xuất hiện trong baseline đối chiếu. |

Bảy lỗi Parser gồm ba ca Flow kỳ vọng kiểm schema sâu, ba ca Ansible kỳ vọng từ chối fragments và một ca TextParser ở biên độ dài. Đã đo fixture TextParser dùng hai code point U+00C3 và U+00A9 cho mỗi đơn vị lặp. Input thực có **32.768** ký tự, vượt giới hạn **16.384** và trả `TEXT_TOO_LARGE`. Ba mươi lỗi còn lại khớp danh sách hồi quy FIX.05A về attestation, điều kiện `match.when` và kiểm integrity trace. Các skip yêu cầu pack/ZIP lịch sử thông qua `SOC_TEST_RUSSELL_SAMPLE` hoặc `SOC_TEST_RUSSELL_ARCHIVE`.

Ruff check, Ruff format check và Git whitespace check đạt. Chưa chạy toàn bộ backend suite hoặc gọi Kafka, Toolkit, normalized storage và Neo4j thật. Vhost Apache được kiểm bằng fixture. Không quét Research hoặc nghiệm thu thêm các dạng Audit ngoài layout PAM đã nêu. Dataset, Mapping Engine, Adapter và CDM được giữ nguyên. Không commit, push, reset hay dọn file untracked có sẵn.
