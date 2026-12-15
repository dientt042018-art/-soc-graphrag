# DS.01 – Khảo sát dataset RussellMitchell và xác minh phạm vi

**Kết luận.** Giữ **4 nguồn, 5 nhóm sự kiện, 4 OCSF Event Class** cho phạm vi nghiệm thu bằng RussellMitchell. Archive đủ bằng chứng cho Suricata Flow và Alert, OpenSSH Login Success, Linux Audit User Authentication và Apache HTTP Request. Hoãn OpenSSH Login Failure và Linux Audit Process Execution vì không tìm thấy bản ghi trực tiếp đáp ứng hai contract này. Dùng Ansible Facts làm metadata theo máy và thời điểm thu thập.

## 1. Dataset và phương pháp

Khảo sát trực tiếp `D:\CDM5\russellmitchell_no-pcaps.zip`, dung lượng **522.084.364 byte**, SHA-256 `51a03f51daea0fbbdcfe9b8abe0dbbe10633716f4f98074f861204a162ee1978`. ZIP có **12.202 tệp**, tổng dung lượng khai báo khi giải nén **7.247.563.244 byte**. `dataset.yaml` đặt tên `processed_russellmitchell_scenario` và ghi khoảng mô phỏng từ 21 đến 25/01/2022, không khai báo offset. Một số log thực tế nằm trước và sau khoảng này.

Đọc ZIP theo luồng, kiểm tra định dạng từng dòng trong toàn bộ **68 tệp log trực tiếp** thuộc phạm vi, **12 tệp auth của collector** và **8 sidecar nhãn**. Đọc thêm 22 facts snapshot, các tập luật và metadata kịch bản liên quan. Không dùng replay pack hiện tại làm mẫu thống kê. “Hợp lệ” ở bảng kiểm kê là nhận diện được cấu trúc log gốc. “Số lượng mục tiêu” ở bảng kết luận áp dụng thêm điều kiện nghiệp vụ của từng nhóm. Ví dụ EVE `stats` hợp lệ nhưng nằm ngoài hai nhóm EVE mục tiêu. HTTP có request `-` là dòng Access hợp lệ nhưng chưa xác định được HTTP request.

Raw reference dùng đường dẫn member trong ZIP và số dòng vật lý **bắt đầu từ 1**. SHA-256 rút gọn trong ví dụ gồm 16 ký tự đầu của hash trên toàn bộ bytes dòng gốc, kể cả kết thúc dòng nếu có. Timestamp trong báo cáo là UTC trừ nơi ghi rõ. Chỉ trích các trường cần để kiểm tra bằng chứng.

## 2. Kiểm kê nguồn

Danh sách 22 máy dưới đây được xác định từ `gather/<host>/facts.json`. `attacker_0`, `cloud_share`, `davey_mail`, `ext_user_0`, `ext_user_1`, `ext_user_2`, `inet-dns`, `inet-firewall`, `internal_employee_0`, `internal_employee_1`, `internal_employee_2`, `internal_employee_3`, `internal_share`, `intranet_server`, `mail`, `monitoring`, `morris_mail`, `remote_employee_0`, `remote_employee_1`, `remote_employee_2`, `vpn`, `webserver`. Tên thư mục như `intranet_server` đối chiếu với hostname `intranet-server` trong header và facts.

| Log đã kiểm tra | Tệp | Máy phát | Byte chưa nén | Dòng vật lý | Hợp lệ |
|---|---:|---:|---:|---:|---:|
| Suricata EVE trực tiếp | 8 | 7 | 2.213.197.388 | 1.115.793 | 1.115.793 |
| Auth syslog trực tiếp | 20 | 10 | 717.778 | 6.818 | 6.818 |
| Linux Audit trực tiếp | 7 | 7 | 3.673.209 | 18.740 | 18.740 |
| Apache Access trong `logs/apache2/` | 30 | 3 | 26.996.546 | 103.337 | 103.337 |
| Horde Access định dạng Combined | 3 | 3 | 13.446.238 | 44.992 | 44.992 |
| Auth JSON tại collector `monitoring` | 12 | 2 | 2.175.443 | 3.071 | 3.071 |

- **Suricata và Audit** có log trực tiếp trên `cloud_share`, `inet-firewall`, `internal_share`, `intranet_server`, `mail`, `vpn`, `webserver`. EVE dùng `eve.json`, thêm `eve.json.1` trên `mail`. Audit có bảy `audit.log`, không tìm thấy rotation tương ứng. EVE được dùng làm nguồn đếm Suricata. `fast.log` và `stats.log` là các biểu diễn bổ sung.
- **Auth syslog** có `auth.log` và `auth.log.1` trên bảy máy trên, thêm `davey_mail`, `inet-dns`, `morris_mail`. Collector JSON của `internal-share` và `intranet-server` lưu ở `gather/monitoring/logs/logstash/<host>/<ngày>-system.auth.log`. Mỗi ngày 20–25/01 có một tệp mỗi máy.
- **Apache** có `apache2/` trên `cloud_share`, `intranet_server` và `webserver`. Các tệp đuôi `.1`–`.4` chứa log. 10 tệp hiện hành trong nhánh này rỗng. Ba `horde-access.log` trên `mail`, `davey_mail`, `morris_mail` khớp cấu trúc Combined khi đọc nội dung. Thống kê riêng ba tệp Horde vì định dạng tự nó chưa xác nhận cấu hình producer Apache. Apache Error dùng làm bằng chứng phụ.
- **Rotation và trùng lặp.** So sánh dấu vân tay BLAKE2b 96-bit của bytes dòng sau khi bỏ kết thúc dòng, giữa các rotation của cùng tên log logic. Không thấy dòng lặp giữa các rotation đã so. Trong từng tệp thuộc các nhóm có rotation, có 302 dòng lặp thêm ở Apache và 40 dòng lặp thêm ở auth syslog. Access log có độ phân giải theo giây và thiếu request ID, nên hai dòng giống hệt vẫn có thể biểu diễn hai request. Giữ số đếm vật lý và raw reference. Bản collector có **844/3.071** dòng trùng chuỗi với syslog gốc khi so `event.original` hoặc `message`. Đối với Accepted, dùng host, PID, toàn bộ nội dung xác thực và đồng hồ syslog gốc để xác nhận **3** bản sao, kể cả khi collector đổi cách biểu diễn dòng.

Danh mục chi tiết có đường dẫn, số byte và số dòng hợp lệ ở phụ lục. Không gộp 3.071 bản ghi collector vào số dòng syslog trực tiếp.

## 3. Cấu trúc log và chất lượng thời gian

| Nguồn | Dòng có timestamp đọc được | Khoảng timestamp UTC quan sát được | Căn cứ |
|---|---:|---|---|
| Suricata EVE | 1.115.793/1.115.793 | 20/01 13:13:05.000356 → 25/01 06:57:01.005792 | `timestamp` có offset, phân giải µs. Join dùng `flow.start` và `flow.end` của Flow. |
| Auth syslog trực tiếp | 6.818/6.818 | 20/01 11:12:22 → 25/01 07:02:47 | Header có tháng, ngày, giờ theo giây. Năm 2022 và offset UTC từ facts theo máy. |
| OpenSSH Accepted trực tiếp | 29/29 | 20/01 11:19:24 → 25/01 07:02:45 | Cùng quy tắc syslog. Con số và biên thời gian khớp nghiệm thu FIX.04. |
| Auth collector JSON | 3.071/3.071 có `@timestamp` | 20/01 13:11:30.546 → 25/01 07:01:31.615 | Cả 40 Accepted có header syslog trong `message`. Ba cặp trùng có chênh `@timestamp` so với header gốc 0,759 s, 5,305 s và 10,311 s. Chọn đồng hồ gốc cho event và dùng timestamp collector để đối chiếu. |
| Linux Audit | 18.740/18.740 | 21/01 00:00:01.745 → 24/01 23:45:01.924 | Epoch có phần lẻ trong `msg=audit(...)`. Không cần thêm năm hoặc offset từ facts. |
| Apache/Horde Access | 148.329/148.329 | 20/01 13:47:19 → 24/01 21:57:49 | Năm và offset nằm trong từng dòng. Cả 148.329 dòng ghi `+0000`, phân giải giây. |

### Suricata Flow và Alert

Số dòng của từng `event_type` gồm `flow` 413.473, `stats` 365.158, `dns` 194.426, `tls` 119.638, `alert` 10.457, `fileinfo` 6.904, `http` 5.696, `ssh` 41. EVE `http` và `ssh` vẫn là telemetry của cảm biến Suricata. Không cộng vào Apache Access hoặc OpenSSH.

- **Flow.** Cả 413.473 có `timestamp`, `flow_id`, IP hai đầu, `proto` và object `flow`. Thời gian ghi event trải từ 20/01 13:14:12.000214 đến 25/01 06:57:00.487918 UTC. Có port hai đầu ở 401.706/413.473 (97,15%), gồm 293.669 TCP và 108.037 UDP. 11.767 IPv6-ICMP không ghi port. Ví dụ `gather/cloud_share/logs/suricata/eve.json:20` (`8681582f6c8e64b6`) ghi Flow IPv6-ICMP và giữ nguyên việc thiếu port.
- **Alert.** Cả 10.457 có `timestamp`, `flow_id`, IP, port, `proto`, `alert.signature`, `alert.signature_id`, `alert.category`, `alert.severity`. 10.445 có object `flow` ngay trên dòng Alert. Thời gian trải từ 20/01 13:47:10.511567 đến 25/01 06:38:02.613238 UTC. Giao thức gồm 10.417 TCP và 40 UDP. Category gồm 9.906 Generic Protocol Command Decode, 466 Not Suspicious Traffic, 58 Potentially Bad Traffic và 27 Web Application Attack. Severity gốc có 27 mức 1, 58 mức 2, 10.372 mức 3. Nhãn nhận định của chữ ký IDS thuộc payload nguồn, giữ riêng với ground truth kịch bản. Có `gid`, `signature_id` và `rev` ở 10.457/10.457 Alert. Các trường cho phép nối EVE record theo phạm vi cảm biến. [Suricata EVE JSON Format](https://docs.suricata.io/en/suricata-8.0.2/output/eve/eve-json-format.html)

Có 10.440 Alert đạt kiểm tra đủ ID, interval và tuple: `cloud_share` 56/56, `inet-firewall` 5.716/5.724, `internal_share` 25/25, `intranet_server` 44/44, `mail` 12/12, `vpn` 2.080/2.089 và `webserver` 2.507/2.507.

### OpenSSH Login Success và Failure

Auth gốc có **130** dòng `sshd` trên 6.818 dòng. **29 Accepted** đều `publickey`, đủ host, user, IP nguồn, port nguồn, phương thức, PID và giờ gốc. Còn **101** dòng đi kèm gồm 55 `pam_unix`, 10 thông báo thiếu nhận dạng phiên, 4 `Received disconnect`, 4 `Disconnected` và 28 dạng khác. Kiểm tra cả các dạng `Failed ... for ...`, `Failed ... for invalid user ...`, `Invalid user ...` và PAM `authentication failure`. Không thấy bản ghi tương ứng trong nguồn gốc hoặc collector. Thông báo đóng kết nối, mở/đóng PAM session hoặc thiếu nhận dạng phiên chưa đủ để phát Login Failure.

Collector có **156** dòng sshd, gồm **40 Accepted**, trong đó **3** trùng log trực tiếp và **37** chỉ thấy ở collector. Toàn archive có **66 Accepted phân biệt được** theo nội dung xác thực, host/PID và đồng hồ gốc (29 trực tiếp + 37 collector-only). Chọn 29 dòng trực tiếp cho replay ban đầu. 37 bản collector-only chỉ nên bổ sung khi ingestion có contract truy xuất cả vỏ JSON và bytes xác thực được giữ trong `message`.

Ví dụ `gather/intranet_server/logs/auth.log:68` (`ab85bc2f054b2a61`) ghi `Accepted publickey`, tài khoản `jhall`, IP `172.19.131.174`, port 49828 và PID 25184. Tái sử dụng FIX.04 để lấy `time_context` từ `gather/intranet_server/facts.json`, giữ `source_ref` và digest, rồi chạy `syslog_to_epoch_ms` từ giờ ghi trên dòng. Áp dụng cùng cách nếu mở rộng Failure sau này, khi có ví dụ đã xác minh. Khoảng thời gian áp dụng cấu hình năm/offset là giả định được kiểm chứng bằng archive và snapshot, đặc biệt cần rà soát nếu dữ liệu vượt qua ranh giới năm hoặc thay đổi offset. [Báo cáo FIX.04](fix04_time_context_report.md)

### Linux Audit Process Execution và User Authentication

18.740 dòng tạo **18.692 Audit event** theo khóa `(host, epoch nguyên văn, serial)`, trong đó **24** event có nhiều dòng. Dùng thêm scope dataset hoặc môi trường khi lưu, giữ tất cả raw reference theo thứ tự. Cùng epoch nhưng serial khác là các Audit event riêng. Các bước PAM có thể tương quan thành một lần sử dụng tài khoản dựa vào host, PID, account, service và thời gian. [Red Hat Audit log fields and event boundaries](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/9/html/security_hardening/auditing-the-system_security-hardening)

| Loại dòng | Số dòng | Loại dòng | Số dòng |
|---|---:|---|---:|
| USER_AUTH | 2.566 | USER_ACCT | 4.474 |
| CRED_ACQ | 1.917 | USER_START | 1.915 |
| LOGIN | 1.913 | CRED_DISP | 1.908 |
| USER_END | 1.908 | SERVICE_START | 1.060 |
| SERVICE_STOP | 999 | USER_LOGIN | 6 |
| AVC | 24 | SYSCALL | 24 |
| PROCTITLE | 24 | EXECVE | 0 |
| PATH | 0 | CWD | 0 |
| USER_CMD | 1 | CRED_REFR | 1 |

- **Process Execution.** 24 nhóm nhiều dòng đều có `AVC + SYSCALL + PROCTITLE`. SYSCALL có PID, PPID, `exe`, `comm`, UID, AUID, session, `success` và `exit` ở 24/24. Tất cả có `arch=c000003e` và `syscall=1` (x86-64 `write`). Ví dụ `gather/internal_share/logs/audit/audit.log:45–47`, epoch `1642745852.059`, serial 193, tiến trình `apparmor_parser`, PID 30310, PPID 30309. `PROCTITLE` là ngữ cảnh của tiến trình, chưa chứng minh một lần launch. `USER_CMD` và service start/stop cũng chưa cung cấp sự kiện exec. Số Process Execution được xác nhận là **0**. [Linux x86-64 syscall table](https://github.com/torvalds/linux/blob/master/arch/x86/entry/syscalls/syscall_64.tbl)
- **User Authentication.** **2.566** event có `USER_AUTH`, gồm 2.561 `success` và 5 `failed`. 2.565 đến từ `dovecot/auth` (2.560 thành công, 5 thất bại) và một thành công từ `su`. Tất cả có `op`, PID, UID, executable, account và kết quả, 2.565/2.566 có IP nguồn phân tích được. AUID và session đều có trường nhưng giá trị unset ở cả 2.566 dòng. `UID` của tiến trình khác vai trò với `acct` được xác thực. Khóa session unset không dùng để nối. `USER_ACCT` biểu diễn kiểm tra account. `CRED_ACQ`, `USER_START` và `USER_LOGIN` là các bước khác để đối chiếu, không cộng vào 2.566 Authentication theo tiêu chí đã chọn.

### Apache HTTP Request

**148.329** dòng gồm 120.829 Combined và 27.500 có tiền tố virtual host. **147.652** dòng có đủ method, request target, HTTP version, status, size, timestamp, offset và IP nguồn. **677** dòng ghi request `-` và status `408` nên giữ làm ngữ cảnh Access. Tách phạm vi **102.705 HTTP request Apache trực tiếp** và **44.947 request Horde Combined**. Phạm vi chính dùng log trong `apache2/`. Đánh giá Horde riêng. Trên tập 147.652 request, 147.619 có User-Agent khác `-`, 88.415 có Referer khác `-`, 27.500 có virtual host trực tiếp trên dòng. Các method thực tế gồm GET 126.326, POST 14.712, HEAD 3.169, OPTIONS 2.709, PROPFIND 482, REPORT 218, PUT 14, DELETE 12, MKCOL 10.

Mẫu Combined ở `gather/webserver/logs/apache2/proxy-access.log.4:1` (`c92870764bd12b22`) là `OPTIONS` HTTP/1.0, nguồn `::1`, status 200. Mẫu vhost ở `gather/cloud_share/logs/apache2/other_vhosts_access.log.4:1` (`a2e33865ec99ff10`) khai báo `cloud.dmz.smith.russellmitchell.com:443`, GET HTTP/1.1, status 302. Với log per-vhost, basename và inventory máy cho phép ghi nhận tên host phục vụ. Combined thường chỉ có máy ghi log. Không tự suy ra server IP/port, client port, HTTP scheme hay địa chỉ sau reverse proxy từ tên tệp hoặc IP của Facts. IP trong facts dùng để xếp ứng viên liên kết và lưu provenance cho kết luận đó.

## 4. Liên kết đa nguồn

Các tỷ lệ dùng toàn bộ nhóm nêu trong từng hàng. Đối chiếu theo thời gian cho ra ứng viên điều tra. Một ứng viên duy nhất trong archive vẫn có thể là trùng hợp nếu không có định danh chung.

| Liên kết | Trường và kết quả thực đo | Mức bằng chứng và raw reference |
|---|---|---|
| EVE Alert → Flow | 10.457/10.457 Alert có flow ID và gặp cùng ID trên cùng sensor. **10.440/10.457 (99,84%)** còn khớp khoảng start/end và tuple IP/port/proto khi xét cả hai hướng. 17 Alert có ID khớp nhưng nằm ngoài khoảng Flow (8 tại `inet-firewall`, 9 tại `vpn`). | Liên kết trực tiếp theo ID trong scope sensor khi thời gian và tuple nhất quán. `gather/cloud_share/logs/suricata/eve.json:7564` và `:7639` cùng flow ID `990822827244758`. Alert UTC 20/01 23:05:11.396608 nằm trong interval 23:05:11.343254–23:05:14.770879. |
| Suricata Flow ↔ OpenSSH | 29/29 Accepted trực tiếp có IP nguồn, port nguồn, hostname và thời gian. **6/29 (20,69%)** có đúng một ứng viên cùng sensor/host, cặp IP, TCP, port nguồn, port đích ứng viên 22 và thời gian trong interval Flow với dung sai ±1 s. | Tương quan tuple và thời gian, OpenSSH không ghi dst IP, port đích hay flow ID. `gather/intranet_server/logs/auth.log.1:76` (21/01 10:39:33, `172.19.131.174:38526`) ↔ `gather/intranet_server/logs/suricata/eve.json:12557` (Flow đến `10.143.2.4:22`, start 10:39:33.137778, end 10:39:53.928351). 23 dòng còn lại không thấy ứng viên theo điều kiện này. |
| Suricata Flow ↔ Apache | 102.705/102.705 request trực tiếp có host thu thập, client IP, giờ. Không có client port. Cùng sensor/host + client IP + IP server từ facts + TCP 80/443 ứng viên + interval ±1 s cho **99.926/102.705 (97,29%)** request có ứng viên, **93.586/99.926 (93,66%)** có nhiều hơn một, tổng 804.454 cặp. | Tương quan, không gán request cụ thể vào một TCP flow khi thiếu client port hoặc request ID. `gather/cloud_share/logs/apache2/other_vhosts_access.log.4:83` (21/01 06:29:55) ↔ một ứng viên `gather/cloud_share/logs/suricata/eve.json:11237`, `172.19.130.68 → 172.19.130.106:443` (start 06:29:55.798981). Mô hình proxy và NAT có thể đổi endpoint. |
| OpenSSH ↔ Audit | 29/29 Accepted trực tiếp có host, PID, user, remote IP. **6/29 (20,69%)** có dấu vết Audit cùng host/PID và trong ±2 s, với account và remote IP cùng khớp ở `USER_ACCT` hoặc `USER_START`. Đây cũng là đúng sáu login có ứng viên Flow trong phép nối trước (ba trên `intranet_server`, ba trên `mail`). | Cùng host/PID/user/IP và thời gian là bằng chứng mạnh cho cùng phiên xác thực trên máy. Event ID của hai log khác nhau và session ID unset chưa đủ để tạo cạnh session theo ID. `gather/intranet_server/logs/auth.log:68` (23/01 16:30:46) ↔ `gather/intranet_server/logs/audit/audit.log:1577` (16:30:46.971, `USER_ACCT`, PID 25184, user `jhall`, IP `172.19.131.174`). |
| Apache ↔ Audit | 102.705/102.705 request Apache trực tiếp có host và thời gian, thiếu PID/trace ID nối với Audit. **544/102.705 (0,53%)** gặp ít nhất một Audit event cùng host trong ±2 s. Chỉ **6/544** có đúng một ứng viên. Trong **7.695** request có nhãn web không có ứng viên Audit cùng cửa sổ. | Tương quan thời gian yếu. `gather/intranet_server/logs/apache2/intranet.smith.russellmitchell.com-access.log.2:144` (23/01 10:17:00) gần `gather/intranet_server/logs/audit/audit.log:1432–1434` (10:17:01.770–10:17:01.774, kiểm tra account, thông tin credential và login). Không đủ chứng minh request kích hoạt các Audit event này. |

Facts metadata của 22 máy có năm 2022, `tz=UTC`, `tz_offset=+0000` và snapshot ngày 25/01. Trong các mảng địa chỉ có **26 IPv4 và 26 IPv6** phân biệt sau chuẩn hóa, mỗi địa chỉ xuất hiện trên một máy trong snapshot. Ví dụ `gather/intranet_server/facts.json` gắn `intranet-server` và FQDN intranet với `10.143.2.4`. `gather/cloud_share/facts.json` gắn `cloud-share` với `172.19.130.106`. `gather/vpn/facts.json` chứa `172.19.131.174` và `10.9.0.1`. IP `172.19.131.174` có mặt cả trong request web có nhãn lẫn đăng nhập SSH không có nhãn. Ghi nhận vai trò VPN/điểm quan sát và chỉ gán host theo scope và provenance của snapshot. Một snapshot không xác nhận chủ sở hữu IP suốt toàn kỳ, không xác định người dùng sau VPN/NAT, và địa chỉ IPv6 link-local cần scope giao diện/mạng.

## 5. Ground truth và tình huống điều tra

### Cấu trúc và phạm vi nhãn

Tám sidecar `labels/<host>/...` là NDJSON có `line` kiểu số nguyên, `labels` kiểu danh sách và `rules` kiểu object dẫn về các luật. Đổi tiền tố `labels/` thành `gather/` để tìm tệp gốc, giữ nguyên hậu tố rotation, rồi tra số dòng 1-based. Đã xác nhận **61.862** tham chiếu phân biệt theo member và dòng, nằm trong phạm vi tệp gốc và đều gặp khi đọc dòng. Một dòng có thể có nhiều tag. Cột `rules` hỗ trợ truy ngược cơ sở gán nhãn.

`processing/process.yaml` khai báo các pha xử lý. `processing/config/attack_queries.yaml` nhóm `foothold`, `escalate`, `dnsteal` và `partial_exfil_stop`. `processing/config/attacker/{attacker,foothold,escalate}.yaml`, `processing/config/servers.yaml` và các pipeline dưới `environment/datasets/scenario/processing/` cung cấp ngữ cảnh kịch bản, actor, máy và thu gom. Các luật nằm ở `rules/{0_auth,apache,audit,dnsmasq,monitoring,openvpn}.yaml`. Nhãn được sinh hoặc đối chiếu theo các luật và metadata kịch bản, có giá trị cho tập đánh giá này nhưng không bao phủ mọi log. Một dòng không có nhãn không đủ điều kiện làm negative đã được xác nhận nếu đứng riêng.

| Sidecar tương đối sau `labels/` | Dòng có nhãn | Nhóm và khoảng quan sát |
|---|---:|---|
| `intranet_server/logs/apache2/intranet.smith.russellmitchell.com-access.log.2` | 7.695 | HTTP request ngày 24/01 03:56:53–03:59:48. Các loại gồm dò dịch vụ 12, dò thư mục 4.462, quét ứng dụng 3.186, hoạt động tải lên webshell 3 và hoạt động webshell tiếp theo 32. Các tag giai đoạn có thể chồng lấp, gồm `foothold` 7.691 và `escalate` 4. |
| `intranet_server/logs/apache2/intranet.smith.russellmitchell.com-error.log.2` | 36 | Apache Error ngày 24/01 03:57:26–03:58:09, 23 dòng `dirb`, 13 dòng `wpscan`. Bằng chứng phụ ngoài nhóm Access. |
| `intranet_server/logs/auth.log` | 8 | Ngày 24/01 04:37:40–04:38:06, dòng `su`, `sudo`, systemd. 4 dòng có `attacker_change_user`, 8 có `escalate`. **0** dòng `sshd` có nhãn. |
| `intranet_server/logs/audit/audit.log` | 9 | Ngày 24/01 04:37:40.603–04:38:06.247. Một `USER_AUTH`, một `USER_ACCT`, một `CRED_ACQ`, hai `USER_START`, một `USER_CMD`, một `CRED_REFR`, một `USER_END` và một `CRED_DISP`. 4 dòng đổi tài khoản, 5 dòng thực thi theo quyền được nâng, theo nhãn kịch bản. |
| `internal_share/logs/audit/audit.log` | 2 | Ngày 24/01 13:50:39.298. `SERVICE_START` và `SERVICE_STOP` cùng mang `dnsteal` và `exfiltration-service`. |
| `vpn/logs/openvpn.log` | 28 | Ngày 24/01 03:01:00–03:01:01 theo đồng hồ log VPN và metadata UTC của máy. `attacker_vpn`, `foothold`. Bằng chứng phụ. |
| `inet-firewall/logs/dnsmasq.log` | 54.035 | Theo dòng được gắn nhãn và facts UTC, từ 21/01 00:00:09 đến 24/01 13:52:15. Tag chính gồm 53.054 `dnsteal`, 53.006 `dnsteal-received`, 48 `dnsteal-dropped` và các tag dò mạng/dịch vụ thuộc `foothold`. Bằng chứng phụ. |
| `monitoring/logs/logstash/intranet-server/2022-01-24-system.cpu.log` | 49 | 24/01 04:00:22.284–04:36:22.284 theo `@timestamp`, `crack_passwords` và `escalate`. CPU telemetry hỗ trợ ngữ cảnh, chưa chứng minh hoạt động cụ thể khi đứng riêng. |

Suricata không có sidecar nhãn trực tiếp. Trong bảy nhóm dự kiến, nhãn gắn trực tiếp vào **7.695 Apache HTTP Request**, **1 Linux Audit USER_AUTH**, và **0** dòng ở từng nhóm còn lại. Các bản ghi Audit liên quan khác hỗ trợ chuỗi điều tra. Mốc trên `foothold.yaml` là 24/01 03:01:00.064–03:59:22.182. `escalate.yaml` ghi 04:36:57.885–04:38:13.932. Một số mốc log có nhãn, gồm web lúc 03:59:48, vượt biên pha khai báo. Giữ nguyên thời gian từng bản ghi và dùng nhãn theo dòng làm căn cứ lựa chọn tập đánh giá.

### Chuỗi bằng chứng thực tế

Bảng viết tắt các đường dẫn đã kiểm tra để phân biệt đồng hồ, thực thể và nhãn tại mỗi bước.

| Viết tắt | Member trong ZIP |
|---|---|
| WEB | `gather/intranet_server/logs/apache2/intranet.smith.russellmitchell.com-access.log.2` |
| EVE | `gather/intranet_server/logs/suricata/eve.json` |
| AUTH | `gather/intranet_server/logs/auth.log` |
| AUD | `gather/intranet_server/logs/audit/audit.log` |
| VPN | `gather/vpn/logs/openvpn.log` |
| SHARE | `gather/internal_share/logs/audit/audit.log` |

**Đăng nhập và sử dụng tài khoản đáng ngờ.** `VPN:4331–4358` (24/01 03:01:00–03:01:01, `attacker_vpn/foothold`) là mốc truy cập VPN theo kịch bản. Chưa có bằng chứng trực tiếp để gán cùng phiên cho các dòng SSH. `AUTH:145` (24/01 04:37:40, `d81c8a41148b7089`) và `AUD:1860–1863` (04:37:40.603–04:37:40.627) cùng `intranet_server`, `su`, PID 27950. Audit ghi tài khoản đích `jhall`, UID tiến trình 33 và `USER_AUTH success`, sau đó là bước kiểm tra tài khoản, credential và mở session. Tất cả bốn Audit event có nhãn `attacker_change_user/escalate`. Đây là bằng chứng về đổi tài khoản trên máy. Dùng `AUTH:68` ↔ `AUD:1577` ngày 23/01 làm đối chứng cho một phiên SSH/Audit có liên kết mạnh và không có nhãn tấn công. Cùng user và IP xuất hiện trong dữ liệu không chứng minh phiên SSH đó là điểm xâm nhập.

**Tấn công ứng dụng web.** Trên `intranet_server` ngày 24/01, cả 7.695 request có nhãn ghi client IP `172.19.131.174`. Chuỗi sau tái dựng bằng vị trí dòng, timestamp và loại quan sát.

| UTC ngày 24/01 | Raw reference | Thực thể và bằng chứng | Nhãn |
|---|---|---|---|
| 03:56:53 | `WEB:832`, `da83de1fcd363c83` | Client VPN quan sát được → vhost intranet, GET 200. Nhiều Flow ứng viên. | `service_scan`, `foothold` |
| 03:57:01 → 03:57:01.688371 | `WEB:836` ↔ `EVE:49564` ↔ `EVE:51243` | POST/404 gần thời gian IDS ghi Alert cho `172.19.131.174 → 10.143.2.4:80`. Alert và Flow cùng ID `993095819560297`. Liên kết HTTP↔EVE theo endpoint và thời gian vẫn là tương quan. | Apache có `service_scan`, `attacker_http`, `foothold`. EVE không có nhãn sidecar. |
| 03:57:26 → 03:57:52 | `WEB:846`, `WEB:5308` | Cùng client/vhost. GET 404 rồi GET 200. `WEB:5308` có một Flow ứng viên tại `EVE:51647`. | Lần lượt `dirb` và `wpscan`, cùng `foothold`. |
| 03:58:20 → 03:58:23 | `WEB:8497`, `WEB:8498` | POST 200 rồi GET 200, cùng client/vhost. `WEB:8497` có một Flow ứng viên theo cửa sổ, `EVE:51088` đến port 443. | Lần lượt `webshell_upload` và `webshell_cmd`, cùng `foothold`. |
| 03:59:48 | `WEB:8529`, `e572547b70aa198c` | Cùng client/vhost, đưa ra mốc cuối của cụm web có nhãn. | `webshell_cmd`, `escalate` |

Mọi request có nhãn web đều có ứng viên Flow theo phương pháp trên. **28/7.695 (0,36%)** có đúng một. Có **3** EVE Alert giữa hai IP trong cửa sổ web trên sensor `intranet_server` (`EVE:49564,49567,49571`). HTTP status 200 hay chữ ký IDS riêng lẻ chưa xác nhận thực thi trên máy.

**Sau khi máy chủ bị xâm nhập.** Tiếp theo cụm web là cửa sổ đổi tài khoản nêu trên. Tại 24/01 04:38:06, `AUTH:150–152` có các tag về nâng quyền và phiên sudo. `AUD:1864` (04:38:06.239, `95625392bd2f7efd`) ghi `USER_CMD`, PID 27966, UID 1002. `AUD:1865–1868` (04:38:06.239–04:38:06.247) cùng PID và có các bước credential/session sudo với account `root`. Dùng nhóm bằng chứng này để kiểm tra cách hệ thống truy xuất hoạt động sau xâm nhập, giữ riêng từng Audit event theo serial. Dữ liệu thiếu khóa nối trực tiếp tiến trình Apache với `su` hoặc `sudo`. Gần 38 phút giữa request gắn nhãn cuối và đổi tài khoản chỉ hỗ trợ dựng timeline theo kịch bản. Một pha khác ghi hai log dịch vụ `SHARE:667–668` (13:50:39.298, serial 807/808, systemd PID 1, nhãn `dnsteal/exfiltration-service`), có thể đối chiếu với DNS có nhãn trên `inet-firewall`. Chưa có bằng chứng nối trực tiếp pha này với phiên sudo hoặc xác minh nội dung dữ liệu qua network bytes.

## 6. Khả năng chuẩn hóa OCSF 1.7.0

Đối chiếu trực tiếp `resources/ocsf/ocsf-1.7.0.compiled.json` qua `SchemaRegistry`. SHA-256 của snapshot đọc được là `ab3f913a0c94f802b50cfea83514deed7e5da3c83de877647eb06dd28ead99dd`. Các lớp đều yêu cầu `category_uid`, `class_uid`, `activity_id`, `type_uid`, `severity_id`, `time`, `metadata`. Sinh UID phân loại và metadata theo contract từ schema và producer đã xác định. `metadata` yêu cầu version và product, với name hoặc UID cho product. `metadata` dùng version schema đã pin. Nếu nguồn không có severity, dùng enum `Unknown` đã định nghĩa, hoặc bỏ các thuộc tính tùy chọn chưa có căn cứ. Khác biệt giữa OCSF requirement và điều kiện READY của CDM phải được kiểm chứng riêng khi triển khai. [OCSF v1.7.0](https://github.com/ocsf/ocsf-schema/releases/tag/v1.7.0)

| Nhóm / OCSF | Activity và status đề xuất | Trường trực tiếp và biến đổi | Yêu cầu còn thiếu, metadata và phần tái sử dụng | Độ khó / giá trị |
|---|---|---|---|---|
| Suricata Flow / **4001 Network Activity** | `6 Traffic`. `status_id=0 Unknown` hoặc bỏ status khi chỉ có trạng thái TCP/Flow. | IP và port theo hai đầu, ISO offset → epoch ms. Protocol TCP/UDP/IPv6-ICMP → 6/17/58. Map số byte/gói từng hướng và tổng vào `cumulative_traffic` theo bản đồ hiện có. | Class cần ít nhất một endpoint. Cả hai IP có đủ. IPv6-ICMP bỏ port. Nếu phát `connection_info` cần `direction_id`. Mapping hiện dùng Unknown. Dùng lại Structured Parser `suricata.eve.flow` và draft `suricata.flow@0.2.0`. Ở archive, cả 413.473 Flow có start, end, byte và packet hai hướng. | Thấp / cao cho kết nối, topology và ngữ cảnh Alert. |
| Suricata Alert / **2004 Detection Finding** | `1 Create` cho quan sát Alert mới. Dùng `1 New` nếu policy quản lý finding coi là mới, hoặc bỏ status. `alert.action=allowed` trên 10.457 dòng là hành động mạng của IDS, không phải lifecycle của finding. | Signature → title, giữ category. Giữ `gid`, `signature_id`, `rev` trong tham chiếu chữ ký. Đổi timestamp sang epoch ms. IP/port → endpoints trong evidence. Giữ Flow ref theo sensor. Cần chính sách chuyển severity Suricata 1/2/3 sang OCSF dựa trên ý nghĩa, không copy số enum. | `finding_info.uid` bắt buộc và archive thiếu UID riêng cho từng Alert. Cần UID kỹ thuật tái lập từ định danh sensor có scope và immutable raw reference/digest. Signature ID là ID quy tắc dùng lặp lại. Nếu tạo object analytic, `analytic.type_id` bắt buộc. Dùng lại Decoder JSON và Structured Parser, cần route/config/mapping Alert riêng. | Trung bình / cao cho tìm kiếm detection và dẫn nguồn Flow. |
| OpenSSH Login Success / **3002 Authentication** | `1 Logon`, `1 Success`. | User → `user.name`, remote IP/port → `src_endpoint`, `service.name=sshd`, PID giữ theo provenance khi không lập process entity. `timestamp_text` + FIX.04 time context → ms. `publickey` là phương thức gốc, không tự gán vào enum NTLM/Kerberos hoặc diễn giải là MFA. | `user` cần account/name/UID và class cần service hoặc dst endpoint. Username và service đáp ứng. Host cần scope riêng nếu tạo endpoint. Đừng suy diễn IP đích. Dùng lại Text Parser với `openssh.auth.accepted`, FIX.04 và draft `linux_auth.ssh_login_accepted@0.1.2`. | Thấp / cao cho truy vết account, remote endpoint và đối chứng. |
| OpenSSH Login Failure / **3002 Authentication** | `1 Logon` + `2 Failure` cho thất bại đăng nhập rõ ràng. Dòng trước đăng nhập có thể cần activity khác nếu contract sau này định nghĩa riêng. | Cần lấy users, remote endpoints, method và mã kết quả từ các biến thể thực tế. Dùng cùng FIX.04 nếu header có timestamp tương thích. | Archive thiếu ví dụ thất bại. Nếu chỉ có disconnect hoặc dòng thiếu định danh `user`, chưa đủ để phát 3002 theo contract. Có thể dùng chung Text Parser và transform thời gian, chưa có config/mapping sản phẩm đã xác minh. | Trung bình / giá trị tiềm năng cao, chưa nghiệm thu trên archive. |
| Linux Audit Process Execution / **1007 Process Activity** | `1 Launch` khi có exec được xác nhận. `status_id` lấy từ syscall exec tương ứng. | Với nguồn phù hợp, chuyển PID/PPID, UID, executable và argv có căn cứ. Epoch → ms. Dùng exit/success thực tế. `arch` + syscall code cần giải nghĩa theo ABI. | Thiếu bằng chứng syscall exec. Schema yêu cầu `actor`, `device`, `process`. Process cần PID/UID/CPID, device cần type và ít nhất một định danh, actor cần bằng chứng định danh. Nếu có file object cần name và type. Cần lắp các dòng theo Audit event key trước khi dùng pipeline chung. Không map `write` hoặc `USER_CMD` thành Launch. | Cao / giá trị tiềm năng cao, archive chưa đủ căn cứ. |
| Linux Audit User Authentication / **3002 Authentication** | Dovecot `1 Logon`, `1 Success` hoặc `2 Failure` từ `res`. Với bản ghi `su` có chuỗi đổi account đi kèm, chọn `7 Account Switch` và `1 Success`. | `acct` → target user, `res` → status, `addr` → src endpoint khi tồn tại, executable/PAM context → service, epoch → ms. Có thể dùng subtype Substitute User cho `su` nếu căn cứ từ chuỗi đủ rõ. Lưu PID/UID theo vai trò, không dùng AUID/session unset làm định danh. | Class yêu cầu user và một trong service/dst endpoint. Cả 2.566 có account và executable để định danh service. `su` không có remote IP và vẫn có thể biểu diễn. Cần parser cho header/kv Audit và provenance các member. Tái sử dụng Text/Structured families khi đã có hợp đồng đầu vào phù hợp. Chưa có parser Audit hoặc mapping tương ứng. | Trung bình / cao cho account, dịch vụ và hoạt động sau xâm nhập. |
| Apache HTTP Request / **4002 HTTP Activity** | Các enum dùng DELETE 2, GET 3, HEAD 4, OPTIONS 5, POST 6, PUT 7. PROPFIND, REPORT, MKCOL → `99 Other` và giữ method gốc. HTTP code giữ ở `http_response.code`. Chỉ gán `status_id` khi có policy HTTP rõ ràng, độc lập với kết quả tấn công. | Map method, HTTP version, UA, Referer và request target vào `http_request`. Giữ giá trị nguyên văn khi target đặc biệt như `*` và chưa thể lấy path. Chuyển Apache date/offset → ms, response size → `http_response.length` nếu dữ liệu ghi đúng body bytes theo source contract. Giữ IP client. | Class cần request hoặc response. Khi phát URL, cần `path` hoặc `url_string`. Response cần `code`. Dùng vhost/domain/port khi khai báo rõ, giữ route host có provenance. Thiếu đích thật thì bỏ endpoint tương ứng. Dùng lại Text Parser cho Combined đã kiểm định nếu đủ biểu diễn escaping, cần profile/config/mapping mới và ca kiểm thử request `-`. Xác minh producer trước khi gộp log Horde. | Trung bình / rất cao cho timeline web và đối chiếu EVE. |

Khảo sát xác minh độ phù hợp của trường và enum, chưa chạy Toolkit trên các mapping đề xuất. Graph extraction hiện có pin theo mapping ID/version/hash cho Flow và OpenSSH Logon. Một mapping mới, kể cả dùng lại Authentication 3002, cần profile và compatibility pin thích hợp ở checkpoint Graph. Khả năng mapping sang OCSF chưa đồng nghĩa với graph eligibility. Chưa thay đổi CDM, Validation hoặc Graph.

## 7. Đề xuất Replay Dataset cho Simulator

Xây pack quanh cửa sổ điều tra, ưu tiên log gốc và thực thể có thể kiểm chứng. Tập kết quả kỳ vọng và raw references chứa nhãn được giữ riêng cho người đánh giá. Replay chỉ chuyển bytes log vào pipeline thử nghiệm, không thực hiện nội dung nằm trong log.

| Phần đề xuất | Raw records giữ lại | Cách chọn |
|---|---|---|
| Web và network ngày 24/01 | Apache trực tiếp trên `intranet_server` từ 03:56:53–03:59:48 UTC, các dòng `WEB:832`, `:836`, `:846`, `:5308`, `:8497–8498`, `:8529`. EVE Alert `:49564,49567,49571` và toàn bộ Flow tương ứng. | Giữ ít nhất một số hồ sơ cho từng loại nhãn web và mẫu có nhiều Flow ứng viên để nghiệm thu việc trình bày độ mơ hồ. Tìm theo khoảng start/end hoặc flow ID ở EVE. Timestamp khi export Flow có thể muộn hơn request. Không cần đưa cả 7.695 request vào pack ban đầu. |
| Đổi account và dấu vết sau xâm nhập | Audit `AUD:1860–1868`, không cắt đoạn sau khi đã chọn bước PAM. Tập chuẩn hóa chính phát Authentication hợp lệ từ `:1860`. Các dòng Audit khác giữ như bằng chứng tham chiếu để đánh giá. | Cửa sổ 04:37:40–04:38:07 trên cùng host. Dùng `AUTH:145–152`, VPN, Apache Error, CPU, DNS và `SHARE:667–668` làm nguồn đối chiếu ngoài replay chính nếu nhóm nguồn dự kiến không có route tương ứng. |
| Đối chứng SSH và phiên audit | Ưu tiên sáu login trực tiếp đã có đồng thời ứng viên Flow và cặp Audit cùng host/PID/account/IP. Bổ sung một số login ngoài sáu dòng đó để đo tỷ lệ thiếu liên kết. | Bắt đầu với 29 Accepted trực tiếp, giữ header syslog, time context và tham chiếu facts của đúng máy. Ví dụ đối chiếu `AUTH:68` với `AUD:1577`. Chọn thêm ví dụ OpenSSH không có ứng viên ở cửa sổ join, giữ kết quả mong đợi là chưa liên kết. |
| Đối chứng web, network và PAM | Request không gắn nhãn từ cùng vhost ở ngoài cửa sổ tấn công, Flow nền TCP/UDP/IPv6-ICMP, Dovecot USER_AUTH với cả hai kết quả. | Lấy theo tầng host, dịch vụ, protocol, method và status. Kiểm tra cả nhiễu thời gian, request loopback và IP VPN trùng. Dovecot có 5 thất bại có thể chọn làm đối chứng cho kiểu kết quả. Các ca này không được tính là SSH thất bại. |

Đặt ngân sách thử nghiệm **200–400 raw records**, ưu tiên đủ chuỗi bằng chứng trước khi cân đối số lượng nhóm. Đây là mục tiêu thiết kế, chưa phải kết quả chọn mẫu. Trước khi xuất pack, kiểm tra giới hạn bytes của ingestion, bytes rỗng và encoding theo nguồn. Lưu archive digest, member, line/collection locator, raw digest và tham chiếu thời gian tách riêng nguyên văn payload. Nhiều dòng thuộc cùng Audit event phải đi cùng nhau, có thứ tự và định danh nhóm rõ. Bảo toàn record boundary gốc nếu cần cấu hình ingestion/group assembly ở milestone sau. Không đưa dataset ID/nhãn/đáp án trong payload chuẩn hóa. Chấm riêng chất lượng truy xuất bằng raw references, mốc thời gian, thực thể và khả năng phân biệt liên kết chắc với tương quan.

## 8. Kết luận phạm vi

| Nhóm sự kiện | Số lượng thực tế | Chất lượng dữ liệu | Giá trị điều tra | Độ khó triển khai | Đề xuất giữ/loại |
|---|---:|---|---|---|---|
| Suricata Flow | 413.473 | IP, timestamp, flow ID và counters đủ. Port có ở TCP/UDP | Cao, ngữ cảnh mạng và khóa nối Alert | Thấp | **Giữ** |
| Suricata Alert | 10.457 | Đủ chữ ký và severity. 10.440 nối Flow qua các kiểm tra đã nêu | Cao, dấu hiệu IDS và dẫn nguồn EVE | Trung bình | **Giữ** |
| OpenSSH Login Success | 66 phân biệt, gồm 29 trực tiếp và 37 chỉ tại collector | 29/29 trực tiếp đủ trường, có FIX.04 time context. Collector cần kiểm soát provenance | Cao, truy vết account/endpoint và đối chứng | Thấp cho log trực tiếp | **Giữ**, ưu tiên 29 trực tiếp |
| OpenSSH Login Failure | 0 | Có thông báo ancillary, thiếu kết quả xác thực thất bại có căn cứ | Tiềm năng cao | Trung bình khi có dữ liệu | **Hoãn** |
| Linux Audit Process Execution | 0 | 24 nhóm syscall đều là `write`. Không có EXECVE/PATH/CWD | Tiềm năng cao | Cao | **Hoãn** |
| Linux Audit User Authentication | 2.566 | Account, kết quả, executable, thời gian đầy đủ. Session/AUID unset | Cao, nhất là bằng chứng đổi account | Trung bình | **Giữ**, phân vai Dovecot và su |
| Apache Access HTTP Request | 102.705 Apache trực tiếp. 44.947 Horde Combined bổ trợ | Request có đầy đủ trường chính. Thiếu đích/port trên nhiều dòng và liên kết Flow thường mơ hồ | Rất cao, 7.695 request có nhãn web | Trung bình | **Giữ** Apache trực tiếp. Chờ xác minh producer trước khi gộp Horde |

Phạm vi khả thi theo archive là **4 nguồn, 5 nhóm và 4 Event Class** (`4001`, `2004`, `3002`, `4002`). `1007` chỉ trở lại phạm vi khi có Audit data với bằng chứng exec, và Login Failure cần OpenSSH failure rõ ràng. Giữ Ansible Facts làm metadata. Chưa xác minh mức đầy đủ của ground truth, danh tính người dùng sau VPN/NAT, độ ổn định IP trong toàn bộ thời gian, hay liên kết nhân quả từ HTTP request đến tiến trình. Kết quả là khảo sát dữ liệu và tính khả thi, chưa phải nghiệm thu parser, mapping, Toolkit, Knowledge Graph hoặc replay pack mới.

## Phụ lục. Đường dẫn và dung lượng từng tệp

Timestamp ở phụ lục lấy theo đồng hồ được dùng trong kiểm kê, gồm EVE offset, Audit epoch, syslog contextual UTC, Access offset và `@timestamp` của collector. Tất cả ngày thuộc 01/2022. Dấu `—` biểu thị tệp rỗng hoặc ngoài phép kiểm timestamp của dòng hỗ trợ.

### Suricata EVE

| Member | Byte | Dòng | Hợp lệ/đã đọc | Flow / Alert | UTC `ngày HH:mm:ss` |
|---|---:|---:|---:|---:|---|
| `gather/cloud_share/logs/suricata/eve.json` | 302.094.490 | 86.092 | 86.092 | 20.964 / 56 | 20 13:16:51 → 25 06:56:56 |
| `gather/inet-firewall/logs/suricata/eve.json` | 405.826.116 | 272.428 | 272.428 | 88.888 / 5.724 | 20 13:16:53 → 25 06:57:00 |
| `gather/internal_share/logs/suricata/eve.json` | 323.217.813 | 123.181 | 123.181 | 31.953 / 25 | 20 13:16:53 → 25 06:56:55 |
| `gather/intranet_server/logs/suricata/eve.json` | 289.139.496 | 66.428 | 66.428 | 11.042 / 44 | 20 13:16:54 → 25 06:56:57 |
| `gather/mail/logs/suricata/eve.json` | 58.508.825 | 56.655 | 56.655 | 15.032 / 12 | 23 06:25:09 → 25 06:57:01 |
| `gather/mail/logs/suricata/eve.json.1` | 74.900.631 | 70.106 | 70.106 | 16.087 / 0 | 20 13:13:05 → 23 06:25:04 |
| `gather/vpn/logs/suricata/eve.json` | 398.008.143 | 267.061 | 267.061 | 167.606 / 2.089 | 20 13:17:01 → 25 06:56:58 |
| `gather/webserver/logs/suricata/eve.json` | 361.501.874 | 173.842 | 173.842 | 61.901 / 2.507 | 20 13:16:56 → 25 06:56:57 |

### Auth syslog trực tiếp

| Member | Byte | Dòng | Hợp lệ/đã đọc | OpenSSH Accepted | UTC `ngày HH:mm:ss` |
|---|---:|---:|---:|---:|---|
| `gather/cloud_share/logs/auth.log` | 59.880 | 592 | 592 | 0 | 23 06:25:03 → 24 23:45:01 |
| `gather/cloud_share/logs/auth.log.1` | 79.533 | 784 | 784 | 0 | 21 00:00:01 → 23 06:25:01 |
| `gather/davey_mail/logs/auth.log` | 31.766 | 321 | 321 | 2 | 23 06:25:04 → 25 06:57:50 |
| `gather/davey_mail/logs/auth.log.1` | 126.534 | 1.027 | 1.027 | 7 | 20 11:13:12 → 23 06:25:01 |
| `gather/inet-dns/logs/auth.log` | 12.674 | 129 | 129 | 3 | 23 06:25:02 → 25 07:02:47 |
| `gather/inet-dns/logs/auth.log.1` | 38.991 | 355 | 355 | 4 | 20 11:12:22 → 23 06:25:01 |
| `gather/inet-firewall/logs/auth.log` | 9.344 | 92 | 92 | 0 | 23 06:25:06 → 24 23:17:01 |
| `gather/inet-firewall/logs/auth.log.1` | 12.517 | 124 | 124 | 0 | 21 00:17:01 → 23 06:25:01 |
| `gather/internal_share/logs/auth.log` | 9.405 | 92 | 92 | 0 | 23 06:25:13 → 24 23:17:01 |
| `gather/internal_share/logs/auth.log.1` | 12.601 | 124 | 124 | 0 | 21 00:17:01 → 23 06:25:01 |
| `gather/intranet_server/logs/auth.log` | 28.230 | 272 | 272 | 1 | 23 06:25:05 → 24 23:39:01 |
| `gather/intranet_server/logs/auth.log.1` | 36.839 | 356 | 356 | 2 | 21 00:09:01 → 23 06:25:01 |
| `gather/mail/logs/auth.log` | 25.588 | 275 | 275 | 1 | 23 06:25:13 → 24 23:39:01 |
| `gather/mail/logs/auth.log.1` | 33.370 | 360 | 360 | 2 | 21 00:09:01 → 23 06:25:02 |
| `gather/morris_mail/logs/auth.log` | 32.025 | 320 | 320 | 2 | 23 06:25:10 → 25 06:57:50 |
| `gather/morris_mail/logs/auth.log.1` | 90.585 | 779 | 779 | 5 | 20 11:13:29 → 23 06:25:01 |
| `gather/vpn/logs/auth.log` | 8.321 | 92 | 92 | 0 | 23 06:25:14 → 24 23:17:01 |
| `gather/vpn/logs/auth.log.1` | 11.277 | 124 | 124 | 0 | 21 00:17:01 → 23 06:25:01 |
| `gather/webserver/logs/auth.log` | 25.160 | 258 | 258 | 0 | 23 06:25:19 → 24 23:39:01 |
| `gather/webserver/logs/auth.log.1` | 33.138 | 342 | 342 | 0 | 21 00:09:01 → 23 06:25:01 |

### Auth JSON tại collector

| Member | Byte | Dòng | Hợp lệ/đã đọc | Dòng có sshd | UTC `ngày HH:mm:ss` |
|---|---:|---:|---:|---:|---|
| `gather/monitoring/logs/logstash/internal-share/2022-01-20-system.auth.log` | 837.519 | 1.164 | 1.164 | 46 | 20 13:11:30 → 20 23:17:03 |
| `gather/monitoring/logs/logstash/internal-share/2022-01-21-system.auth.log` | 37.276 | 55 | 55 | 3 | 21 00:17:04 → 21 23:17:04 |
| `gather/monitoring/logs/logstash/internal-share/2022-01-22-system.auth.log` | 35.320 | 52 | 52 | 0 | 22 00:17:05 → 22 23:17:07 |
| `gather/monitoring/logs/logstash/internal-share/2022-01-23-system.auth.log` | 37.941 | 56 | 56 | 0 | 23 00:17:07 → 23 23:17:10 |
| `gather/monitoring/logs/logstash/internal-share/2022-01-24-system.auth.log` | 35.906 | 53 | 53 | 1 | 24 00:17:10 → 24 23:17:03 |
| `gather/monitoring/logs/logstash/internal-share/2022-01-25-system.auth.log` | 36.375 | 53 | 53 | 14 | 25 00:17:04 → 25 07:01:31 |
| `gather/monitoring/logs/logstash/intranet-server/2022-01-20-system.auth.log` | 647.049 | 895 | 895 | 51 | 20 13:11:30 → 20 23:39:04 |
| `gather/monitoring/logs/logstash/intranet-server/2022-01-21-system.auth.log` | 112.765 | 165 | 165 | 11 | 21 00:09:04 → 21 23:39:03 |
| `gather/monitoring/logs/logstash/intranet-server/2022-01-22-system.auth.log` | 101.158 | 148 | 148 | 0 | 22 00:09:04 → 22 23:39:03 |
| `gather/monitoring/logs/logstash/intranet-server/2022-01-23-system.auth.log` | 107.796 | 158 | 158 | 3 | 23 00:09:04 → 23 23:39:04 |
| `gather/monitoring/logs/logstash/intranet-server/2022-01-24-system.auth.log` | 107.210 | 157 | 157 | 1 | 24 00:09:04 → 24 23:39:04 |
| `gather/monitoring/logs/logstash/intranet-server/2022-01-25-system.auth.log` | 79.128 | 115 | 115 | 26 | 25 00:09:05 → 25 07:01:03 |

### Linux Audit

| Member | Byte | Dòng | Hợp lệ/đã đọc | USER_AUTH | UTC `ngày HH:mm:ss` |
|---|---:|---:|---:|---:|---|
| `gather/cloud_share/logs/audit/audit.log` | 827.253 | 4.588 | 4.588 | 0 | 21 00:00:01 → 24 23:45:01 |
| `gather/inet-firewall/logs/audit/audit.log` | 129.339 | 726 | 726 | 0 | 21 00:17:01 → 24 23:17:01 |
| `gather/internal_share/logs/audit/audit.log` | 130.164 | 732 | 732 | 0 | 21 00:17:01 → 24 23:17:01 |
| `gather/intranet_server/logs/audit/audit.log` | 420.842 | 2.316 | 2.316 | 1 | 21 00:09:01 → 24 23:39:13 |
| `gather/mail/logs/audit/audit.log` | 1.626.363 | 7.388 | 7.388 | 2.565 | 21 00:09:01 → 24 23:39:09 |
| `gather/vpn/logs/audit/audit.log` | 129.075 | 726 | 726 | 0 | 21 00:17:01 → 24 23:17:01 |
| `gather/webserver/logs/audit/audit.log` | 410.173 | 2.264 | 2.264 | 0 | 21 00:09:01 → 24 23:39:26 |

### Apache và Horde Access

| Member | Byte | Dòng | Hợp lệ/đã đọc | HTTP request | UTC `ngày HH:mm:ss` |
|---|---:|---:|---:|---:|---|
| `gather/cloud_share/logs/apache2/access.log` | 0 | 0 | 0 | 0 | — |
| `gather/cloud_share/logs/apache2/other_vhosts_access.log` | 0 | 0 | 0 | 0 | — |
| `gather/cloud_share/logs/apache2/other_vhosts_access.log.1` | 1.514.577 | 5.546 | 5.546 | 5.546 | 24 07:36:12 → 24 21:37:20 |
| `gather/cloud_share/logs/apache2/other_vhosts_access.log.2` | 1.950.136 | 6.954 | 6.954 | 6.954 | 23 06:25:19 → 24 03:57:19 |
| `gather/cloud_share/logs/apache2/other_vhosts_access.log.3` | 2.163.226 | 7.591 | 7.591 | 7.591 | 22 06:25:18 → 23 06:24:49 |
| `gather/cloud_share/logs/apache2/other_vhosts_access.log.4` | 2.094.454 | 7.409 | 7.409 | 7.409 | 21 06:29:45 → 22 06:24:51 |
| `gather/davey_mail/logs/horde/horde-access.log` | 1.058.497 | 3.742 | 3.742 | 3.742 | 20 14:25:10 → 24 17:55:40 |
| `gather/intranet_server/logs/apache2/access.log` | 0 | 0 | 0 | 0 | — |
| `gather/intranet_server/logs/apache2/intranet.smith.russellmitchell.com-access.log` | 0 | 0 | 0 | 0 | — |
| `gather/intranet_server/logs/apache2/intranet.smith.russellmitchell.com-access.log.1` | 149.432 | 601 | 601 | 600 | 24 07:34:57 → 24 20:59:10 |
| `gather/intranet_server/logs/apache2/intranet.smith.russellmitchell.com-access.log.2` | 1.565.078 | 8.530 | 8.530 | 8.516 | 23 06:36:13 → 24 04:37:25 |
| `gather/intranet_server/logs/apache2/intranet.smith.russellmitchell.com-access.log.3` | 256.115 | 933 | 933 | 916 | 22 07:26:47 → 22 20:12:45 |
| `gather/intranet_server/logs/apache2/intranet.smith.russellmitchell.com-access.log.4` | 289.482 | 1.120 | 1.120 | 1.098 | 21 05:55:22 → 22 06:16:08 |
| `gather/intranet_server/logs/apache2/other_vhosts_access.log` | 0 | 0 | 0 | 0 | — |
| `gather/mail/logs/horde/horde-access.log` | 10.088.950 | 34.371 | 34.371 | 34.371 | 21 06:30:14 → 24 21:57:49 |
| `gather/morris_mail/logs/horde/horde-access.log` | 2.298.791 | 6.879 | 6.879 | 6.834 | 20 13:47:19 → 24 16:16:23 |
| `gather/webserver/logs/apache2/access.log` | 0 | 0 | 0 | 0 | — |
| `gather/webserver/logs/apache2/cloud.smith.russellmitchell.com-access.log` | 0 | 0 | 0 | 0 | — |
| `gather/webserver/logs/apache2/cloud.smith.russellmitchell.com-access.log.1` | 1.281.400 | 5.515 | 5.515 | 5.515 | 24 07:36:12 → 24 21:37:20 |
| `gather/webserver/logs/apache2/cloud.smith.russellmitchell.com-access.log.2` | 1.656.416 | 6.869 | 6.869 | 6.869 | 23 06:25:19 → 23 23:02:01 |
| `gather/webserver/logs/apache2/cloud.smith.russellmitchell.com-access.log.3` | 1.850.740 | 7.541 | 7.541 | 7.541 | 22 06:25:18 → 23 06:24:49 |
| `gather/webserver/logs/apache2/cloud.smith.russellmitchell.com-access.log.4` | 1.789.416 | 7.366 | 7.366 | 7.366 | 21 06:29:44 → 22 06:24:51 |
| `gather/webserver/logs/apache2/mail.smith.russellmitchell.com-access.log` | 0 | 0 | 0 | 0 | — |
| `gather/webserver/logs/apache2/mail.smith.russellmitchell.com-access.log.1` | 2.753.267 | 9.488 | 9.488 | 9.488 | 24 06:42:33 → 24 21:57:49 |
| `gather/webserver/logs/apache2/mail.smith.russellmitchell.com-access.log.2` | 2.597.877 | 8.783 | 8.783 | 8.783 | 23 06:28:29 → 23 20:50:06 |
| `gather/webserver/logs/apache2/mail.smith.russellmitchell.com-access.log.3` | 2.334.679 | 8.025 | 8.025 | 8.025 | 22 06:25:17 → 23 06:25:03 |
| `gather/webserver/logs/apache2/mail.smith.russellmitchell.com-access.log.4` | 2.400.593 | 8.215 | 8.215 | 8.215 | 21 06:30:14 → 22 06:25:17 |
| `gather/webserver/logs/apache2/other_vhosts_access.log` | 0 | 0 | 0 | 0 | — |
| `gather/webserver/logs/apache2/proxy-access.log` | 0 | 0 | 0 | 0 | — |
| `gather/webserver/logs/apache2/proxy-access.log.1` | 95.919 | 772 | 772 | 632 | 24 06:42:46 → 24 21:03:27 |
| `gather/webserver/logs/apache2/proxy-access.log.2` | 99.336 | 818 | 818 | 641 | 23 06:28:37 → 24 03:57:18 |
| `gather/webserver/logs/apache2/proxy-access.log.3` | 80.122 | 653 | 653 | 520 | 22 06:25:27 → 23 06:25:33 |
| `gather/webserver/logs/apache2/proxy-access.log.4` | 74.281 | 608 | 608 | 480 | 21 06:30:01 → 22 06:24:10 |

### Tệp hỗ trợ đối chiếu nhãn

| Member | Byte | Dòng | Hợp lệ/đã đọc | Vai trò | UTC `ngày HH:mm:ss` |
|---|---:|---:|---:|---:|---|
| `gather/inet-firewall/logs/dnsmasq.log` | 32.228.543 | 275.900 | 275.900 | Ngoài nhóm sự kiện chính | — |
| `gather/intranet_server/logs/apache2/intranet.smith.russellmitchell.com-error.log.2` | 8.575 | 36 | 36 | Ngoài nhóm sự kiện chính | — |
| `gather/monitoring/logs/logstash/intranet-server/2022-01-24-system.cpu.log` | 1.765.023 | 1.920 | 1.920 | Ngoài nhóm sự kiện chính | — |
| `gather/vpn/logs/openvpn.log` | 543.478 | 5.537 | 5.537 | Ngoài nhóm sự kiện chính | — |
