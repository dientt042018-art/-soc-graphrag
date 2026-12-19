# KG.08 — Audit trường dùng cho tương quan sự kiện

**Kết luận PARTIAL.** Cả **266/266** sự kiện qua Toolkit, được lưu và có mặt trong Graph Handoff. Dữ liệu đủ để tái kiểm **46 cặp tham chiếu DS.02** từ raw và provenance. Ở biên Graph Handoff, **cả năm quy tắc bị BLOCKED** vì thiếu scope đã xác minh, định danh host/server hoặc PID. Phép thử riêng dưới phân vùng source do FIX.05E tạo khớp **9/9 Alert–Flow** và **22/22 DNS–Flow**. Phân vùng này chỉ có giá trị cho fixture.

## Phạm vi và cách chạy

Kiểm tra Development tại `D:\SOC-Datasets\russellmitchell_development` với 193 P0 và 73 P1. Script đọc provenance theo record ID, kiểm SHA-256 của từng raw slice và dùng trusted time pack FIX.05E cho 29 OpenSSH. Pack được đọc từ `D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl`, gắn clock bằng digest thay vì hostname hoặc thứ tự. Dùng `verify-fix05e.py` để thực thi pipeline rồi ghi nhận kết quả ở các biên đã có. Migrations 0001–0010 chỉ chạy trên SQLite tạm, Toolkit CLI chạy thật. Verifier kiểm integrity, foreign keys và idempotency khi lưu lại 266 bản ghi. Graph Handoff được đọc phân trang theo INT.07H, không gọi Neo4j.

CSV ghi raw path, parser path, OCSF path, accessor Handoff, config liên quan, số record có giá trị từng stage và stage đầu tiên thiếu hoặc sai. Đơn vị là bản ghi. Với DNS answers, type và TTL, cột đếm số **bản ghi** có mảng tương ứng, còn phép so kiểm tra từng giá trị theo thứ tự. `RAW_ONLY` biểu thị giá trị còn truy được trong raw. `METADATA_ONLY` ghi rõ metadata còn ở provenance/fixture hoặc nằm ở accessor của Handoff. Cột có giá trị `0` ở stage ngoài applicability cần đọc cùng `SOURCE_ABSENT` và `NOT_APPLICABLE`. `INCORRECT` là sai giá trị so với phép biến đổi đã khai báo, không chỉ khác kiểu trước và sau chuẩn hóa.

## FA.01 — Kết quả theo stage và trường dữ liệu

| Nhóm | Raw/Decoded/Parsed | Mapped/Candidate | Toolkit VALID | VALID_WITH_WARNINGS | SQLite/Handoff |
|---|---:|---:|---:|---:|---:|
| Suricata Flow | 52 | 52 | 52 | 0 | 52 |
| Suricata Alert | 9 | 9 | 9 | 0 | 9 |
| Suricata DNS | 22 | 22 | 12 | 10 | 22 |
| OpenSSH Login Success | 29 | 29 | 29 | 0 | 29 |
| Linux Audit USER_AUTH | 7 | 7 | 7 | 0 | 7 |
| Linux Audit USER_ACCT | 28 | 28 | 28 | 0 | 28 |
| Linux Audit USER_START | 23 | 23 | 23 | 0 | 23 |
| Apache HTTP Request | 96 | 96 | 96 | 0 | 96 |
| **Tổng** | **266** | **266** | **256** | **10** | **266** |

- **Flow, Alert và DNS.** `flow_id` ở cả 83 raw và Parsed event bằng chính xác chuỗi thập phân trong `unmapped.suricata_flow_id` sau Mapping, Toolkit và Handoff. Không có sai khác do làm tròn. Tập này không có ID vượt ngưỡng số nguyên an toàn JavaScript, nên chưa kiểm chứng biên đó. Flow có 52/52 IP và protocol hai đầu, 44/52 cặp port. Tám Flow thiếu port từ nguồn, gồm lớp giao thức không yêu cầu port. Alert giữ 9/9 IP/port ở `evidences[0].{src_endpoint,dst_endpoint}` và protocol ở `unmapped.suricata_proto`. Flow/DNS dùng `connection_info.protocol_num`. Cả 22 DNS giữ query và type, bảy dòng có answers giữ RDATA/type/TTL đúng thứ tự. Alert giữ 9/9 analytic signature và finding evidence, UID sinh có kiểm replay trong verifier FIX.05E. Vị trí `evidences[0]` còn dùng được để tìm object, chưa có trường occurrence index đã materialize.
- **OpenSSH.** Raw header có hostname và PID ở 29/29. Parser giữ `hostname`, bỏ PID. Mapping giữ `user.name`, `src_endpoint.ip/port` và thời gian ở 29/29, giữ hostname ở raw. Handoff không có định danh account namespace, host đã xác minh hay listener đích. Không suy ra port server 22 từ nhãn nguồn. SSH Time Context năm/offset có ở RawRecord và được áp dụng khi tạo `time`, nhưng chỉ raw reference cho phép quay lại context gốc.
- **Linux Audit.** PID và account đầy đủ 7/7, 28/28, 23/23 qua Parser và ở `actor.process.pid`, `user.name`. IP từ nested `message.addr` còn 6/7 USER_AUTH, 6/28 USER_ACCT và 0/23 USER_START. `message.hostname` hợp lệ còn 6/7, 6/28 và 0/23 ở `unmapped.audit_hostname`. Đây là field được ghi trong PAM record, không có bằng chứng nó là định danh máy phát log. 21/23 USER_START có session UID dùng được và giữ trong `session.uid`. các sentinel được tính là không có giá trị. `unmapped.audit_type`, `audit_operation` và `audit_serial` giữ nghĩa quan sát. Không suy USER_ACCT thành Login Success.
- **Apache.** 96/96 client IP và request target giữ qua Parser và Handoff, target nguyên văn nằm ở `unmapped.apache_request_target`. Trong Development không có virtual-host prefix, client port hoặc định danh listener đích được chứng minh. `provenance.host` là host của file log trong dataset. Giá trị này không xuất hiện như server/observer đã xác minh trong Handoff.
- **Thời gian và provenance.** Cả 266 event giữ epoch ms chính xác theo phép chuyển được kiểm chứng. Flow giữ `start_time` và `end_time` ở 52/52. Cả 83 timestamp Suricata có 4–6 chữ số phần lẻ có nghĩa. `time` chuẩn hóa giữ đến ms, phần lẻ sâu hơn còn ở raw. SSH/Apache raw có độ phân giải giây và Audit dùng epoch có phần lẻ. `timestamp_kind` thuộc provenance DS.02, không phải accessor của Handoff. `event.event_time` và `event.payload_json.time` là mốc chuẩn hóa. 266 raw references của Handoff khớp raw ID và digest, `event.processing_unit_id` khớp record ID DS.02 trong lần chạy này. Sự bất biến của bytes được kiểm từ Toolkit qua SQLite và đọc lại Handoff.

### 10 cảnh báo DNS

Toolkit báo `validation_attribute_enum_sibling_incorrect` trên `rcode` của 10 record, gồm tám ca schema kỳ vọng `NoError` và hai ca kỳ vọng `NXDomain`. `resources/mapping_configs/suricata/dns.yaml` giữ token nguồn trong `rcode` và ánh xạ `rcode_id`. Cảnh báo liên quan caption enum, không làm mất Flow ID, tuple, query, answer hoặc thời gian trong các event bị cảnh báo. Cả 10 đạt READY, xuất hiện trong Handoff và mỗi dòng thuộc một cặp DNS–Flow tham chiếu. Điều kiện EC.02 không dùng `rcode`. Nếu cần phân tích return code, dùng ID số hoặc xử lý caption theo schema. Giữ token EVE ở provenance khi cần truy vết nguyên văn.

## FA.02 — Scope và vai trò

| Scope | Bằng chứng trong lần chạy | Giới hạn |
|---|---|---|
| Environment | 266/266 RawRecord và Handoff có cùng scope của fixture. | Scope này được provision riêng để kiểm thử. |
| Source/binding | 266/266 có source ID. FIX.05E tạo một DataSource theo `(producer, dataset host)` và binding theo client + external source ID. `source_config` phía fixture rỗng. | Handoff không expose binding hoặc source snapshot. Source ID chứng minh bản ghi thuộc nguồn đăng ký. Nó không tự chứng minh sensor, host, collector, target device hoặc network. |
| Sensor | `provenance.sensor` có cho 83 Suricata record. Cùng phân vùng source fixture có thể dùng kiểm độc lập giá trị tuple/Flow ID. | Không có sensor ID đã xác minh trong Handoff. Flow ID có scope cục bộ. |
| Host, collector, target | Dataset gắn host của file. SSH raw header có emitting hostname. Audit có nested PAM hostname ở một phần record. Apache raw có IP client. | Những vai trò này không tương đương. Handoff không chứa quan hệ source → authoritative emitting host/observer/listener. Đặc biệt không gán remote address thành địa chỉ máy ghi log. |
| Network/account namespace | Không thấy giá trị đã xác minh ở 266 Handoff output. | Không dùng một IP hoặc account trùng chữ để suy identity liên nguồn. |

Căn cứ code là `SourceMetadata.source_config`, `SourceSnapshot`, `normalization/mapping_input/provenance.py::make_raw_reference` và `GraphHandoffItem` trong `normalized_storage/models.py`. `repository.py::_graph_item` xác minh payload/report digest, scope và ordinal của raw references khi đọc. Không dùng Ansible Facts để bù metadata.

## FA.03 — Kiểm chứng cặp tương quan

Tách hai phép kiểm. Raw oracle đọc bytes đã kiểm digest và dùng điều kiện DS.02 để tính lại Alert/DNS–Flow. Với EC.03–EC.05, verifier DS.02 xác minh lại các cặp chọn trước bằng raw header, tuple và interval. So **tập cặp record ID** với `ground_truth/relationships.json` và các tổng trong `ds02_verification.json`. Đây là tái kiểm tập tham chiếu đã chọn của DS.02. Các cặp EC.04–EC.05 là ứng viên và fixture không chứng minh chúng là tập ứng viên đầy đủ.

Phép kiểm Handoff dựng dữ liệu từ các item đã commit, không lấy trường tương quan từ raw, provenance DS.02 hay ground truth. Chỉ đối chiếu ID tham chiếu sau khi tính kết quả. Các JSON arrays chứa danh sách record ID đúng theo nhóm kết quả.

| Rule | Cặp tham chiếu | Tìm lại | Bỏ sót đã xác minh | Bổ sung đã xác minh | Không xác minh | Trạng thái và nguyên nhân |
|---|---:|---:|---:|---:|---:|---|
| EC.01 Alert–Flow | 9 | 0 | 0 | 0 | 9 | BLOCKED. Scope sensor thiếu, Flow ID/tuple/time đủ trong fixture. |
| EC.02 DNS–Flow | 22 | 0 | 0 | 0 | 22 | BLOCKED. Scope sensor thiếu, kể cả với các DNS đã qua Toolkit có cảnh báo. |
| EC.03 OpenSSH–Audit | 6 | 0 | 0 | 0 | 6 | BLOCKED. Thiếu host và account namespace đã xác minh. PID SSH mất ở Parser. |
| EC.04 OpenSSH–Flow | 6 | 0 | 0 | 0 | 6 | BLOCKED. Thiếu network scope và endpoint server có căn cứ. |
| EC.05 Apache–Flow | 3 | 0 | 0 | 0 | 3 | BLOCKED. Thiếu network scope, server/observer identity và endpoint đích. |

Bỏ sót đã xác minh chỉ tính khi phép so có đủ dữ liệu và trả false. Thiếu dữ liệu được tính riêng. Đối chứng **synthetic** đạt cho khác sensor, khác host, khác account namespace, khác environment, ngoài cửa sổ, thiếu scope, nhiều Flow ứng viên và ca tuple hợp lệ. Ca nhiều ứng viên giữ cả hai, không tự chọn một Flow.

## FA.04 — Gap và quyết định trước FIX.06A

| Nhóm gap | Mức ảnh hưởng | Bằng chứng và thay đổi nhỏ nhất cần xem xét |
|---|---|---|
| A — Nguồn không ghi | Cao với EC.04/05 | Apache thiếu vhost/listener/client port trong mẫu. SSH thiếu đích. Chỉ bổ sung từ inventory hoặc source config được xác minh. Khi không có căn cứ, để unknown. Sentinel Audit và port vắng theo giao thức là điều kiện của dữ liệu. |
| B — Parser | Cao với EC.03 | SSH PID có 29/29 ở raw và 0/29 ở Parsed. Thêm capture PID có kiểm kiểu trong config `openssh.auth.accepted`. |
| C — Mapping | Cao với EC.03, trung bình với timeline | SSH hostname có ở Parsed nhưng thiếu ở OCSF/Handoff. Giữ observed hostname/PID có provenance và phân biệt với authoritative host. Với timeline dưới ms, dùng timestamp raw có truy vết hoặc retain raw precision riêng. DNS caption enum có 10 warnings, cân nhắc tách token gốc khỏi caption schema. |
| D — Validation | Không thấy biến đổi payload | 266 candidate khớp object validated, 266 snapshot bytes/digest được giữ tiếp qua SQLite. Sửa caption DNS tại Mapping nếu chọn xử lý warning. |
| E — Handoff | Cao | Scope/binding/source snapshot và Time Context chưa có accessor trực tiếp. Chọn tra cứu snapshot theo raw reference đã xác minh hoặc bàn giao các trường scoped cần thiết, giữ lineage. |
| F — Metadata | Cao với cả năm quy tắc | Provision assertions có version cho sensor/host/network/account namespace và observer/endpoint, xác định ta đang nói về máy sinh log, collector, sensor hay target. Từ chối ghép khi scope chưa được xác minh. |
| G/H — Schema graph và bằng chứng | Chưa xác minh v2 | Workspace có `docs/graph_schema_v1.md` và `resources/graph_schema/v1.cypher`. Chưa thấy đặc tả v2/KG.08 riêng tại repository. Liên kết chia sẻ trong hội thoại không truy cập được qua công cụ web. Đánh dấu UNVERIFIED cho projection v2, nhất là occurrence locator và khóa scope. |

**Với contract trực tiếp hiện tại, chưa đủ căn cứ triển khai cả năm quy tắc.** Trước FIX.06A, cần chốt cách xác minh sensor scope cho EC.01/02 rồi kiểm lại fixture với metadata có provenance. EC.03 cần thêm host/account namespace và giữ PID. EC.04/05 cần ngữ cảnh endpoint đích và network scope, đồng thời giữ các kết quả ở mức ứng viên. Chốt đặc tả graph v2 trước khi quyết định projection. Audit này không suy quan hệ nhân quả.

Ma trận có 166 dòng. Đã đối chiếu tổng số theo nhóm với DS.02, đủ 266 sự kiện ở mọi stage và tổng phân loại mỗi dòng CSV khớp số bản ghi đã kiểm. Ruff check và format check đạt.

## Tái chạy

```powershell
backend/.venv/Scripts/python.exe -B scripts/verify-kg08-correlation-fields.py --dataset D:/SOC-Datasets/russellmitchell_development --ssh-pack D:/soc-log-replay-simulator/resources/datasets/russellmitchell-sample/records.jsonl
```

[Ma trận CSV](kg08_correlation_field_matrix.csv) · [Kết quả JSON](kg08_correlation_verification.json) · [Audit script](../scripts/verify-kg08-correlation-fields.py)
