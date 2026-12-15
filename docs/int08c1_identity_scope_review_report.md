# INT.08C.1 – Identity Scope & Resolution Design Verification

**Kết luận:** `READY` để triển khai resolver INT.08C.2 và nghiệm thu bằng fixture có oracle độc lập. Workload RussellMitchell hiện tại `BLOCKED` cho nghiệm thu liên kết đa nguồn có căn cứ. Nó cung cấp 0 IP trùng giữa hai nguồn READY, đồng thời thiếu scope/issuer evidence được phê duyệt và có hiệu lực tại event time. [Đặc tả INT.08C.2](int08c_identity_scope_design.md)

## Nguồn chứng cứ và phương pháp

- Đối chiếu [Graph Schema v1](graph_schema_v1.md), [INT.08A.1](int08a1_schema_review_report.md), [INT.08A.2](int08a2_schema_implementation_report.md), [INT.08B](int08b_entity_extraction_report.md), [FIX-ATTR.01](fix_attr01_runtime_attribution_report.md), `schema.py` và `extraction/`. Đọc contract `GraphHandoffItem`/`NormalizedEvent`, `RawReader`/`SourceSnapshot`, Source Registry provisioning và [development config](../resources/source_registry/development.json).
- Đối chiếu [Suricata Flow mapping 0.2.0](../resources/mapping_configs/suricata/flow.yaml), [Ansible Host Facts mapping 0.1.0](../resources/mapping_configs/ansible/host_facts.yaml) và `resources/ocsf/ocsf-1.7.0.compiled.json` (compile version `1`, SHA-256 `ab3f913a0c94f802b50cfea83514deed7e5da3c83de877647eb06dd28ead99dd`). Kiểm `objects.network_endpoint`, `objects.device`, `classes.network_activity` và official tag. [OCSF v1.7.0 network endpoint](https://raw.githubusercontent.com/ocsf/ocsf-schema/v1.7.0/objects/network_endpoint.json)
- `D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl` (SHA-256 `8d8f4a6d22185f09a3ea24bd019bb99256707370eeb53278fb6f29c81c0c964a`) và `D:\CDM5\russellmitchell_no-pcaps.zip` (MD5 `abb43a46c70939ad9f98669e3510d2b7`, khớp chỉ mục công bố). AIT mô tả đây là log sinh từ testbed mô phỏng và `gather/<host>/logs` nhóm theo host. Testbed paper §3.2.1 và Fig. 3 mô tả ba zone. Các locator trong archive bên dưới hỗ trợ kết luận cho RussellMitchell cụ thể. [AIT-LDS v2.1](https://zenodo.org/records/19483937) · [Mô hình testbed](https://www.skopik.at/ait/2023_tdsc-2.pdf)
- [Script khảo sát](../scripts/audit-identity-coverage.py) gọi Normalization Worker harness và oracle INT.08B trên cùng SQLite tạm với draft opt-in, runtime **producer** approvals và Toolkit v0.9.0 thật. Handoff trả 102 READY từ 137 raw, gồm 100 Flow và 2 Inventory. 29 OpenSSH HOLD và 6 Ansible fragments FAILED nằm ngoài handoff. Oracle INT.08B đối chiếu từng occurrence, kiểm replay determinism và SQLite snapshot. Script khảo sát đọc lại raw references trong `RawRepository.read()`, đối chiếu digest/scope và ghi nhận các khóa có trong source config.

## Identity coverage đã đo

| Nhóm | Occurrences | IPv4 duy nhất | IPv6 duy nhất | Hints thực tế |
| --- | ---: | ---: | ---: | --- |
| Suricata Endpoint | 192 | 10 | 0 | 192 IP, 192 port, 192 protocol. 85 giá trị port khác nhau. 110 occurrence TCP và 82 UDP. |
| Suricata IPAddress | 8 | 0 | 5 | 8 IP và 8 protocol `58`, không có port. 4 link-local IPv6 duy nhất và 1 multicast `ff02::2` xuất hiện 4 lần. |
| Ansible Device | 2 | 2 | 0 | Hai hostname `davey-mail` và `inet-dns`, hai MAC `fa:16:3e:30:e6:7c` và `fa:16:3e:43:b2:55`, hai IP `192.168.231.56` và `192.168.231.254`. |
| Hợp | 202 | 12 | 5 | 0 device or endpoint UID, domain và interface UID trong candidates. 0 scope enum/text và observation point fields trong normalized events liên quan. Assignment `is_src_dst_assignment_known` vắng ở 100/100 Flow. |

- 92 giá trị tuple transport duy nhất khi chỉ xét `(IP, port, protocol)`. 81 tuple xuất hiện một lần, 8 tuple hai lần, 3 tuple lần lượt 6, 35 và 54 lần. Đây là đếm giá trị, chưa có canonical Endpoint. Hai IP xuất hiện trên nhiều tuple. `172.19.130.4` có 38 tuple trên 96 occurrences, gồm TCP/443 và UDP/123. `172.19.130.68` có 46 tuple TCP trên 54 occurrences. Một occurrence ở mỗi role vẫn là một ref riêng dù IP hoặc tuple trùng.
- Giao tập IP đã canonicalize theo family giữa 15 địa chỉ Flow và 2 địa chỉ Inventory là **0**. Tập normalized chưa có cặp cross-source trùng IP literal. Tổng 17 IP duy nhất tính từ mọi hint có IP. Không phát hiện loopback, unspecified hoặc IPv4-mapped IPv6 trong candidates của lượt chạy.
- Event time của Flow `2022-01-23T06:25:41Z` đến `2022-01-23T06:45:29.006Z`. Inventory vào `2022-01-25T06:55:24Z` và `2022-01-25T06:55:56Z`. `dataset.yaml` cung cấp mốc scenario dạng ngày giờ chưa kèm offset. Dùng `/time` đã chuẩn hóa cho coverage, giữ timestamp gốc khi dẫn sample. Mốc scenario, receipt/replay hiện tại và mốc phê duyệt không xác lập hiệu lực identity.
- Cả 102 normalized events có một raw ref. Environment ID của `SOC Development` kết thúc `0001`, source IDs Suricata/Ansible kết thúc `0003`/`0005`. Raw snapshots dùng đúng binding `0e94a8d0-f33d-4732-a903-000000000006` (100) và `0e94a8d0-f33d-4732-a903-000000000008` (2). `source_config` chỉ có khóa `producer_attribution`. Snapshot xác lập logical replay routing và giữ provenance cho lượt đọc, với identity scope approval vẫn thiếu. [FIX-ATTR.01](fix_attr01_runtime_attribution_report.md)

## Topology, vantage và hiệu lực

Ký hiệu `hosts/` dưới đây là `environment/provisioning/terragrunt/hosts/` trong ZIP. Locators JSON dưới `gather/<host>/facts.json` bắt đầu tại `/ansible_facts`. Hai inventory spans được harness kiểm bằng raw bytes, locator và hash. `davey_mail` ở byte `[25073,284140)` và `inet-dns` ở `[23929,267137)`.

| Quan sát xác minh được | Evidence locator | Giới hạn đối với scope |
| --- | --- | --- |
| Ba topology zones được khai báo trong cùng deployment. `internet`/`internet-subnet`, `dmz`/`dmz-subnet`, `local`/`local-subnet`. | `hosts/terragrunt.hcl:5–13,53–64`; `hosts/module/01-dmz.tf:21–35` gán `mail` vào DMZ; `hosts/module/01-intranet.tf:58–73` gán `monitoring` vào intranet; `hosts/module/01-internet.tf:37–51` gán external mail vào Internet. `environment/provisioning/terragrunt/bootstrap/terragrunt.hcl:16,23–45` ghi tên `inet-dns` và các CIDR. Module bootstrap `main.tf:31–43` gán DNS này vào `extnet`. | Xác minh thiết kế và tên cho các attachment của hosts này trong testbed. Các nhãn triển khai chưa xác minh được identity scope của từng participant trong Flow. |
| Host `mail` ở DMZ báo `eth0` `172.19.130.4/17`. Gateway firewall báo `172.19.128.1/17` (`ens6`), `192.168.230.4/23` (`ens3`), `10.143.0.1/17` (`ens7`). `monitoring` báo `10.143.0.35/17`. | `gather/mail/facts.json#/ansible_facts/default_ipv4`; `gather/inet-firewall/facts.json#/ansible_facts/ens6/ipv4`, sibling `ens3/ipv4` và `ens7/ipv4`; `gather/monitoring/facts.json#/ansible_facts/default_ipv4`. | Facts đối chiếu được các dải DMZ `172.19.128.0/17`, Internet mô phỏng `192.168.230.0/23`, intranet `10.143.0.0/17` ở các attachment đã đọc. Đây là địa chỉ tại snapshot. Chưa chứng minh continuity của route/attachment hoặc version scope trong khoảng Flow hai ngày trước. |
| Nguồn Flow mẫu là EVE trên `mail`. `172.19.130.4` nằm ở cả hai role (42 source, 54 destination). Cùng observer có các đối tác nội vùng và địa chỉ ngoài dải cục bộ. | Tất cả 100 sample provenance trỏ `gather/mail/logs/suricata/eve.json`. Ví dụ `record_index` 62 có `172.19.130.4` → `172.19.128.1`, 79 có `172.19.130.68` → `172.19.130.4`, 85 có đích `52.5.252.216`. `environment/provisioning/ansible/group_vars/servers/suricata.yml:1–4` khai báo AF_PACKET trên default IPv4 interface. `gather/mail/facts.json#/ansible_facts/default_ipv4/interface` báo `eth0`. | Archive cho căn cứ đặt vantage ở host `mail` và cấu hình mặc định của interface. Mẫu raw Flow thiếu `in_iface`, `vlan`, sensor ID và direction/assignment evidence. Chưa có cấu hình runtime lịch sử gắn từng peer với VRF/link hay vantage trước/sau NAT. Không gán DMZ cho cả hai participant chỉ vì cùng observer. |
| Hai snapshot inventory báo default IPv4 trên testbed Internet. `davey-mail` dùng `eth0`, `inet-dns` dùng `ens3`, cùng gateway `192.168.230.1`. Mỗi host báo một IPv4 private của interface và một IPv6 link-local. | `gather/davey_mail/facts.json#/ansible_facts/default_ipv4`, `eth0/ipv6`, `date_time/iso8601`; `gather/inet-dns/facts.json#/ansible_facts/default_ipv4`, `ens3/ipv6`, `date_time/iso8601`. Đối chiếu provisioning cùng network và attachment. Mapping A3 sử dụng đúng `/ansible_default_ipv4/address` qua alias. | Căn cứ tại snapshot cho hai attachment Internet của testbed, hữu ích để xây policy lịch sử có review. Chưa có policy đã phê duyệt cấp cùng scope với occurrence Flow. IPv6 link-local raw inventory không nằm trong mapped `/device/ip`. |

`HOME_NET`/`External`, subnet, source, môi trường replay và archive không tự xác nhận identity domain. Các remote IP và link-local từ Flow vẫn `UNKNOWN` về verified scope. Cho dù một địa chỉ khớp với snapshot topology, canonical key còn cần policy phủ đúng thời điểm, role và vantage. Trusted producer evidence không cấp thẩm quyền topology.

### Device issuer và tập bổ sung có thể xem xét

- Cả hai snapshots có `/ansible_facts/machine_id` đúng hình dạng 32 hex, nhưng chưa được map thành `device.uid`. `product_uuid`, `product_serial`, `board_asset_tag` và `chassis_asset_tag` là placeholder trong hai snapshots. Kiểm `machine_id` theo **equality** ở năm hosts chọn lọc cho thấy 4 giá trị khác nhau. `mail` và `davey_mail` có cùng giá trị. Báo cáo chỉ ghi kết quả equality, không in identifier. Hình dạng hợp lệ chưa đảm bảo uniqueness trong testbed, và giá trị `machine_id` cần xử lý như định danh nhạy cảm. [systemd machine-id](https://www.freedesktop.org/software/systemd/man/latest/machine-id.html)
- `environment/provisioning/ansible/openstack.yml` khai báo dynamic inventory từ OpenStack. Chưa tìm được bản ghi control plane có issuer/project, instance ID và thời gian hiệu lực cho hai inventory candidates trong các member liên quan đã đọc. `mail` có `facter_ec2_instance_id` dạng `i-…` trong facts, vẫn chỉ là reported fact ngoài hai normalized snapshots. Nếu có archived control-plane asset record được xác minh sau này, cân nhắc dùng UID issuer đã duyệt dưới `/device/uid` với mapping/version/provenance mới, giữ nguyên `device_id()` và dùng namespace issuer có ranh giới project. Điều này nằm ngoài oracle hiện tại.
- Một cặp bổ sung có căn cứ **về giá trị** là Flow `172.19.130.4` với `gather/mail/facts.json#/ansible_facts/default_ipv4/address`, snapshot `2022-01-25T06:55:59Z`. Snapshot raw `[92173,543691)` dài 451.518 bytes, vượt Acquisition limit 262.144. Lượt này giữ nguyên sample. Muốn dùng thêm trong future acceptance, tìm full record nhỏ hơn có provenance tương đương hoặc một fixture riêng được phê duyệt, rồi xác minh linkage trong lịch sử và vantage. Không cắt object để đưa nó vào baseline hoặc coi gần thời gian là chứng cứ đủ.

## Tương thích, quyết định và oracle

| Vấn đề | Quyết định cho INT.08C.2 |
| --- | --- |
| OCSF `network_scope_id` là integer `0/1/2/99`. Extraction đang gọi `_text()` cho `HintKind.NETWORK_SCOPE_ID`, nên bỏ enum hợp lệ và có thể chấp nhận string sai. `network_scope` là sibling string. | Bảo toàn typed observed enum và sibling với locator đúng, tăng Flow profile version. Graph value `network_scope_id` vẫn là định danh đã xác minh. Thiếu field trong mẫu nên sai khác này không làm lệch oracle INT.08B. [OCSF v1.7.0 dictionary](https://raw.githubusercontent.com/ocsf/ocsf-schema/v1.7.0/dictionary.json#L3964-L3992) |
| `inventory_subject` là Device. `schema.py` yêu cầu `RESOLVED_TO` đích đúng kind, và `HAS_ADDRESS` chỉ nối Endpoint với IPAddress. | Bổ sung `inventory_address` từ `/device/ip` trong INT.08C.2. Kiểm 2 normalized addresses và tính 2 proposed ref IDs bằng `entity_ref_id()`. Cả hai khác nhau và khác 202 ref IDs hiện có. Không cần quan hệ Neo4j mới. Hai Device refs và hai Observations tiếp tục tồn tại, cùng link `REFERS_TO` về Device subject. |
| `ExtractionResult` giữ record/env/source/mapping/schema/profile, chưa có `payload_sha256`. | Pin digest và kiểm candidate/locator với handoff. Adapter đọc immutable raw source context, resolver dùng snapshot đã kiểm. Lỗi snapshot/storage tách khỏi `UNRESOLVED`. |

| Oracle | INT.08C.1 đo được | INT.08C.2 dự kiến, cùng dữ liệu và evidence hiện có |
| --- | ---: | ---: |
| READY / observations | 102 / 2 | 102 / 2 |
| Candidate Endpoint / IPAddress / Device | 192 / 8 / 2 | 192 / 10 / 2 |
| Tổng occurrences | 202 | 204, gồm 2 inventory addresses mới |
| `RESOLVED` / `UNRESOLVED` / `AMBIGUOUS` | Chưa chạy resolver | 0 / 204 / 0 |
| Canonical IPAddress / Endpoint / Device có căn cứ | 0 / 0 / 0 | 0 / 0 / 0 |
| Cross-source links có căn cứ (CQ.012) | 0 | 0 trên tập này. Dùng fixture scope collision và true match để chứng minh khả năng biểu diễn. |

Số `AMBIGUOUS` dự kiến bằng 0 vì thiếu assertions admissible. Duplicate machine IDs và repeated IPs là dấu hiệu rủi ro khi chọn key, chưa phải các canonical keys có đủ căn cứ cạnh tranh nhau. Cần policy lịch sử được phê duyệt cùng ví dụ có địa chỉ chung trước khi đánh giá CQ.012 trên dữ liệu thật. Ma trận fixture và cách đo ER-M1/M2/M3 nằm trong thiết kế.

## Tái lập và phạm vi

```powershell
backend\.venv\Scripts\python.exe -B scripts/audit-identity-coverage.py --allow-draft --sample "D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl" --archive "D:\CDM5\russellmitchell_no-pcaps.zip"
backend\.venv\Scripts\ruff.exe check scripts/audit-identity-coverage.py
backend\.venv\Scripts\ruff.exe format --check scripts/audit-identity-coverage.py
```

Lượt khảo sát và oracle INT.08B chạy thành công với interpreter của backend đã pin. Kiểm topology đọc chọn lọc member metadata, cấu hình provisioning và các trường facts nêu trên, trực tiếp trong ZIP. Dữ liệu đầu vào chỉ đọc. Các tệp thêm gồm báo cáo này, đặc tả thiết kế và script khảo sát. Checkpoint dừng ở thiết kế. Kafka, Simulator, Gateway, Neo4j và full regression nằm ngoài lượt kiểm chứng này.
