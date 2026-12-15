# FIX-CDM.02 – Nghiệm thu Data Pipeline và Knowledge Graph

## Kết luận

**FAIL.** MappingInput Builder nhận diện đúng 131 bản ghi, nhưng `MappingService._evidence_issue` trả `PRODUCER_EVIDENCE_REQUIRED` nếu `SourceContext` có `producer_type` mà trace thiếu `ProducerAttestation`. Đây là trạng thái do chính Builder tạo khi source và parser đủ điều kiện nhận diện theo thiết kế mới. Mapping Service chuyển kết quả thành `INPUT_INVALID` trước khi Classification Engine chạy. Lượt chạy không cấp attestation và không bổ sung trusted time tạo **0 normalized event**. Sáu Ansible fragments bị từ chối tại Parser như dự kiến.

| Phạm vi | Kết quả |
| --- | --- |
| TEST.01 – Preflight | **FAIL**. Runtime và ba mapping nạp được. Verifier, fixture và các pin kiểm thử còn lệch chính sách hoặc migration. |
| TEST.02 – SQLite | **PASS**. Áp dụng 0001–0007 trên DB mới và nâng DB có dữ liệu từ 0006 lên 0007. |
| TEST.03 – Mapping và Validation | **FAIL**. MV05 tái lập lỗi tại Mapping Service. Các đối chứng dương và âm còn lại được đánh giá ở dưới. |
| TEST.04 – Pipeline | **FAIL**. Transport và Raw Persistence đạt. Lượt không attestation dừng trước Candidate Builder. |
| TEST.05 – Knowledge Graph | **BLOCKED** trên đầu ra nghiệm thu TEST.04, vì tập đầu vào đủ điều kiện rỗng. |
| TEST.06 – Regression | **FAIL**. 1.208 PASS, 43 FAIL, 60 ERROR, 784 subtest PASS. Ruff format còn báo 54 file. |

## Baseline và môi trường

- HEAD `d8b79cfc3d9861bfda22f1770bc4ea71eca208d0`. Trước kiểm tra có 23 file tracked đã sửa, 54 mục untracked theo `git status --short` và index rỗng. Sau khi dọn fixture, có 55 mục untracked gồm báo cáo mới. Các thay đổi có sẵn được giữ nguyên.
- Python 3.12.16 tại `backend/.venv/Scripts/python.exe`, SQLite runtime 3.54.1, uv 0.13.12, Ruff 0.17.6. Docker Server 29.4.3 Linux. Kafka 4.3.2 qua broker riêng trên loopback, client `confluent-kafka` 2.16.2 dùng `librdkafka` 2.16.0. Neo4j 5.26.34 Community qua fixture Docker. Toolkit CLI Windows AMD64 `v0.9.0` và OCSF compiled schema `1.7.0` khớp SHA-256 đã pin.
- Phân tích cú pháp thành công 146 file Python của package. Các module trực tiếp liên quan được import và chạy qua các entry point của lượt kiểm chứng. Registry nạp ba draft với opt-in tường minh. Suricata và Ansible không có diff mapping so với HEAD.

| Mapping | Phiên bản | SHA-256 bytes Windows | Extraction profile |
| --- | --- | --- | --- |
| `suricata.flow` | 0.2.0 | `302ccf1bcb6234d5ed05a8ae22aebdacccbdd5188d6e8a3dfa3ba08c53a773c7` | `ocsf.network_activity.traffic` 1.1.0 |
| `linux_auth.ssh_login_accepted` | 0.1.1 | `0405f018f95be35f8cff17d3e668a8eef98ea3797746eddd9350192faaf04d96` | `ocsf.authentication.logon` 1.0.0 |
| `ansible.host_facts` | 0.1.0 | `c91a5d5a91555746e3edfed1cfa28457c3dbd97d42392fbf0db0a2143d014a4a` | `ocsf.device_inventory.collect` 1.1.0 |

Pin đồng bộ hiện hành gồm graph schema `1.0.0`, projection `1.2.0`, identity `1`, resolver `1.0.0` và ba extraction profiles ở trên. Evidence policy và decision policy được kiểm tra ở `1.1.0`. `README.md`, `docs/graph_schema_v1.md`, các verifier và một số assertion vẫn phản ánh migration, mapping pin hoặc yêu cầu về thời gian và producer của baseline cũ.

Manifest RussellMitchell khớp SHA-256 của record pack `8d8f4a6d22185f09a3ea24bd019bb99256707370eeb53278fb6f29c81c0c964a`. Catalog và đối chiếu archive xác nhận 135 records, gồm 100 Suricata, 29 OpenSSH và 6 Ansible fragments. Harness đọc thêm hai Ansible snapshots từ thành viên archive đã kiểm chứng. Mẫu so sánh gồm 137 records. Simulator và archive được đọc tại đường dẫn yêu cầu.

## TEST.02 – Migration 0007

- DB mới áp dụng đúng `(1, 2, 3, 4, 5, 6, 7)`. Rerun trả tuple rỗng và giữ nguyên lịch sử. `PRAGMA table_info` xác nhận `event_time` nullable. `PRAGMA integrity_check` trả `ok` và `PRAGMA foreign_key_check` rỗng.
- DB 0006 được tạo bằng catalog riêng và nạp dữ liệu đại diện từ đối chứng, chỉ dùng normalized records có thời gian vốn lưu được trên 0006. Nâng cấp áp dụng đúng `(7,)`. So sánh toàn bộ row trước và sau xác nhận bảo toàn 137 raw records và receipts, 102 normalized events và raw refs, 108 raw processing states, 3 graph jobs, 102 graph job items và 102 projection states. Khóa ngoại, PK, unique constraint và index theo scope/time được giữ. Rerun trả tuple rỗng, `integrity_check=ok` và không có vi phạm FK.
- Checksum 0001–0002 khớp báo cáo INT.04A. Migration 0003–0006 chưa được Git track ở baseline này, nên việc đối chiếu dùng catalog 0006 của fixture trước và sau nâng cấp.
- Chính sách storage 0007 được kiểm chứng qua 29 OpenSSH có `event_time` NULL và báo cáo Toolkit `INVALID` trong lượt đối chứng. FIX-CDM.02 dùng cả DB mới lẫn DB nâng cấp tạm.

## TEST.03 – Mapping và Validation

MV01–04 và MV07–12 dùng fixture để cô lập chính sách thời gian, trường bắt buộc và integrity. Các ca cần đi qua nhánh mapping dùng producer attestation fixture có scope. MV05 chạy với source và parser nhận diện hợp lệ và không cấp attestation. Toolkit chạy CLI thật khi đến validation. MV12 trỏ adapter vào đường dẫn tạm không có executable để kiểm tra lỗi vận hành.

| ID | Kết quả | Bằng chứng |
| --- | --- | --- |
| MV01 | PASS | Suricata `MAPPED`, Toolkit `VALID`, `READY`. |
| MV02 | PASS | Ansible host facts `MAPPED`, Toolkit `VALID`, `READY`. |
| MV03 | PASS | OpenSSH với year/UTC offset của fixture có `time`, Toolkit `VALID`, `READY`. |
| MV04 | PASS ở nhánh đối chứng | OpenSSH thiếu year/timezone, candidate không có `time`. Toolkit `INVALID` với đúng lỗi `validation_attribute_required_missing` tại `time`. Evidence `SATISFIED`, decision `READY`. |
| MV05 | **FAIL** | `BUILT` → `INPUT_INVALID / PRODUCER_EVIDENCE_REQUIRED` → Toolkit `NOT_RUN`. |
| MV06 | PASS | Producer mâu thuẫn bị Builder từ chối với `PRODUCER_EVIDENCE_CONFLICT`. |
| MV07 | PASS | Thiếu `user` khiến mapping `MISSING_DATA`, `REQUIRED_TARGET_MISSING`, `HOLD`. |
| MV08 | PASS | Thiếu `address` khiến mapping `MISSING_DATA`, `REQUIRED_TARGET_MISSING`, `HOLD`. |
| MV09 | PASS | IP sai gây `INVALID_IP` và `REQUIRED_TARGET_MISSING`, `HOLD`. |
| MV10 | PASS | Candidate có `severity_id` sai kiểu và thiếu `time`. Toolkit báo cả hai lỗi. Gate trả `HOLD` với `SCHEMA_INVALID`. |
| MV11 | PASS | Payload hash sai bị Decoder trả `INTEGRITY_ERROR / PAYLOAD_INTEGRITY_MISMATCH`. Raw reference bị đổi digest trong trace bị Mapping Service chặn với `INPUT_INVALID / RAW_PROVENANCE_MISMATCH`. |
| MV12 | PASS | Executable không có, Toolkit `UNAVAILABLE`, `EXECUTABLE_UNAVAILABLE`, decision `RETRY`, không đủ điều kiện lưu. |

## TEST.04 – Pipeline và số đếm theo nguồn

Bảng dưới đây ghi lượt không cấp producer attestation và không bổ sung trusted time. Simulator thật qua HTTP có 135 accepted, 0 failed, 0 unconfirmed và 0 retry. Hai Ansible snapshots đi qua cùng Gateway bằng HTTP riêng. Kafka thật và Raw Consumer Worker thật archive đủ 137, có committed offsets `{0: 137, 1: null, 2: null}`. Các partition 1 và 2 không có record. Các request bị từ chối với 401 hoặc 403 giữ nguyên Kafka high watermarks và số đếm SQLite.

| Nguồn | Raw | Decoded | Adapted | Parsed | MappingInput BUILT | Classified / Mapped / Candidate | READY trước FIX | READY dự kiến | READY thực tế |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Suricata | 100 | 100 | 100 | 100 | 100 | 0 / 0 / 0 | 100 | 100 | 0 |
| OpenSSH | 29 | 29 | 29 | 29 | 29 | 0 / 0 / 0 | 0 | 29 | 0 |
| Ansible | 8 | 8 | 8 | 2 | 2 | 0 / 0 / 0 | 2 | 2 | 0 |
| **Tổng** | **137** | **137** | **137** | **131** | **131** | **0 / 0 / 0** | **102** | **131** | **0** |

137 processing units kết thúc `FAILED / NOT_EVALUATED`. Có 131 tại MAP với `INPUT_INVALID / PRODUCER_EVIDENCE_REQUIRED`, gồm 29 OpenSSH giữ `TRUSTED_SYSLOG_TIME_MISSING`. Sáu Ansible dừng tại PARSE với `INVALID_RECORD_STRUCTURE`. Số normalized có thời gian và không có thời gian đều bằng 0. Dữ liệu không có record để đánh giá Toolkit hoặc lưu validation report trong lượt này.

Readback đối chiếu Kafka wire envelope, receipt fingerprint, payload nguyên bytes, payload SHA-256 và source snapshot. Lượt idempotency thêm hai raw identities khác nhau cho cùng bytes, một receipt `DUPLICATE` khi gửi lại cùng message ID và một receipt `QUARANTINED` khi dùng cùng ID với payload đã đổi. Kết quả cuối gồm 139 raw, 141 receipt, 1 quarantine, 139 processing units terminal và 0 normalized event. Committed offsets đạt `{0: 141, 1: null, 2: null}`. Restart Normalization Worker trên tập terminal giữ nguyên snapshot SQLite.

## TEST.05 – Knowledge Graph

Đầu ra đủ điều kiện của lượt nghiệm thu chính là 0. Graph handoff rỗng và job Neo4j kết thúc `COMPLETED` với 0 item, 0 graph record, 0 relationship và 1 marker quản trị. Chưa thể nghiệm thu OpenSSH và các nguồn khác từ lượt đó.

### Đối chứng với producer attestation fixture

Đọc lại cùng 137 log vào một SQLite tạm khác bằng RawRepository, rồi chạy Normalization Worker thật, Toolkit thật và Neo4j thật. Đối chứng cấp attestation fixture có scope để kiểm chứng các công đoạn sau lỗi MV05. Trusted time cho OpenSSH vẫn vắng mặt. Lượt này không đi qua Simulator, HTTP hoặc Kafka.

| Nguồn | Classified / Mapped / Candidate / READY | Toolkit VALID | Toolkit INVALID | Có thời gian | Thiếu thời gian | Graph records |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Suricata | 100 | 100 | 0 | 100 | 0 | 100 |
| OpenSSH | 29 | 0 | 29 | 0 | 29 | 29 |
| Ansible | 2 | 2 | 0 | 2 | 0 | 2 |
| **Tổng** | **131** | **102** | **29** | **102** | **29** | **131** |

Cả 131 event đạt Evidence Quality `SATISFIED`. Đối chiếu bytes và SHA-256 của payload, bytes và SHA-256 của Toolkit report, run/unit IDs và ordered raw references. Cả 29 OpenSSH giữ `event_time = NULL`, normalized JSON vắng `time` và report `INVALID` chỉ vì thiếu `time`. Handoff trả 131 records qua 8 trang, đồng thời phân trang đúng theo từng source.

Neo4j readback có 395 node nghiệp vụ và 1 `GraphSyncTarget`. Có 131 `NormalizedRecord`, trong đó 129 cùng mang nhãn `Event`. Còn lại có 262 `EntityRef`, 2 `Observation` và 0 canonical `Entity`. Tổng 266 relationships gồm 262 `HAS_PARTICIPANT`, 2 `HAS_OBSERVATION` và 2 `REFERS_TO`.

- 100 Suricata là `network_activity` với source/destination participant. Mỗi role có 96 endpoint và 4 IP address. Hai Ansible `device_inventory` có observation và giữ thời gian snapshot.
- 29 OpenSSH là `authentication_activity`, `time_kind=unknown`, vắng `record_time`. Mỗi event có `authenticated_user → account` và `source_endpoint → ip_address`. 58 EntityRefs có ID riêng và không nối tới canonical Entity. Không chuyển authentication thành inventory observation.
- Lượt đối chứng nhỏ đưa hai bản sao của cùng dòng OpenSSH vào hai raw identities. Cả hai giữ account và IP refs riêng ở trạng thái `UNRESOLVED`. Với đại diện từng class 3002, 4001 và 5001, hai lần prepare từ cùng handoff và policy snapshot trả unit và fingerprint giống nhau.
- Job bắt đầu với 131 `PENDING`, dừng có kiểm soát sau 1 `PROJECTED`, resume và hoàn tất 131. Target audit có 131 confirmed, 131 present, 0 pending và 0 finding. Job kế tiếp có 0 item và giữ nguyên nodes, relationships và properties. Job thử với pin trước khi thêm OpenSSH bị `BLOCKED / INCOMPATIBLE_JOB_PIN`.
- Truy vấn từ 131 graph records đối chiếu toàn bộ mapping references và payload digests với SQLite, sau đó theo ordered raw IDs tới raw bytes và kiểm SHA-256. Crash recovery ở ranh giới commit chưa được chứng minh lại vì fixture hồi quy dừng ở migration 0006. Checkpoint và resume có kiểm soát đã được kiểm chứng với Neo4j thật.

## TEST.06 – Regression

Full backend thực thi với hai đường dẫn dataset thật và bật fixture Neo4j thật. Kết quả `43 failed, 1208 passed, 60 errors, 784 subtests passed` trong 188,13 giây. Hai subtest lỗi ở nhánh SSH thiếu year/timezone. Có một cảnh báo Starlette TestClient deprecation. Suite bao gồm test unit/fixture và các test gọi dịch vụ thật. Kết quả các ca Toolkit/Neo4j vướng migration setup không được tính là đã kiểm chứng.

| Nhóm | Bằng chứng và phân loại |
| --- | --- |
| Nghiệp vụ | `test_validation_gate.py` và ca MV05 phân biệt `INPUT_INVALID` hiện tại với luồng source recognition hợp lệ. Hai kết quả `CLASSIFIED` khi gọi Core trực tiếp và `INPUT_INVALID` qua SOC service xác định chỗ lệch nằm ở integration boundary. |
| Kỳ vọng policy OCSF cũ | Các test SSH time cũ chờ `MISSING_DATA` hoặc `REJECTED`. Policy mới cho phép tạo candidate khi chỉ thiếu thời gian. Một số test trước đây dùng ca thiếu time làm mẫu upstream failure. |
| Pin và cấu hình kiểm thử | Các suite dùng `open_temporary_archive` dừng tại assertion `0001–0006`. Test mapping còn chờ OpenSSH 0.1.0 và evidence policy 1.0.0. Ca checksum tạo catalog cũ hơn DB hiện hành nên gặp lỗi lịch sử trước khi đến kiểm tra checksum. |
| Môi trường kiểm thử | Khi dò offset của group chưa hoạt động, nhánh chẩn đoán cũ gặp Windows access violation `0xC0000005` hoặc `NOT_COORDINATOR`. Đổi thứ tự chẩn đoán và đối chiếu offsets qua Consumer API sau khi group có record. Lượt vận chuyển cuối cùng hoàn tất. Không xác định được nguyên nhân bên trong `librdkafka` từ stack này. |
| Ngoài phạm vi sửa policy | Ruff format cũng báo file ở API và các scripts cũ. Cảnh báo Starlette TestClient có mặt ở baseline trước. |

Ruff lint PASS. Ruff format FAIL với 54 file cần định dạng và 187 file đã đúng. Lockfile backend PASS, uv resolve 33 package ở chế độ offline. `git diff --check` và `git diff --cached --check` PASS. Working tree vẫn giữ các thay đổi có sẵn.

## Lệnh đã chạy

Chạy tại `D:\soc-graphrag`. Hai script chẩn đoán tạm tái sử dụng provisioning, replay, Kafka readback, workers, Toolkit, graph và fixture có sẵn với catalog 0007. Tùy chọn `--archive-only` đưa cùng raw bytes vào SQLite để đối chiếu độc lập. `--approved-control` bật attestation fixture cho lượt đối chứng.

```powershell
git status --short
git rev-parse HEAD
git diff --stat
git diff --cached --stat
git -c core.safecrlf=false diff --check
git diff --cached --check
docker version --format '{{.Server.Version}} {{.Server.Os}}'
docker image ls --format '{{.Repository}}:{{.Tag}}'
tools/ocsf-toolkit/bin/ocsf-toolkit.exe --version
backend/.venv/Scripts/ruff.exe check --no-cache backend scripts
backend/.venv/Scripts/ruff.exe format --check --no-cache backend scripts --output-format concise
uv lock --project backend --check --offline --no-cache

$env:SOC_TEST_GRAPH_SCHEMA_NEO4J = '1'
$env:SOC_TEST_RUSSELL_SAMPLE = 'D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl'
$env:SOC_TEST_RUSSELL_ARCHIVE = 'D:\CDM5\russellmitchell_no-pcaps.zip'
backend/.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider backend/tests --tb=short -ra
backend/.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider --tb=short backend/tests/test_mapping_config_registry.py backend/tests/test_runtime_attribution.py backend/tests/test_validation_gate.py backend/tests/cdm_core/test_event_builder.py backend/tests/cdm_core/test_processing_decision.py
backend/.venv/Scripts/python.exe -B scripts/verify-normalization-worker.py --sample "$env:SOC_TEST_RUSSELL_SAMPLE" --archive "$env:SOC_TEST_RUSSELL_ARCHIVE" --allow-draft --verify-graph-handoff
backend/.venv/Scripts/python.exe -B scripts/verify-event-builder.py --sample "$env:SOC_TEST_RUSSELL_SAMPLE" --archive "$env:SOC_TEST_RUSSELL_ARCHIVE" --allow-draft --validate
backend/.venv/Scripts/python.exe -B -u .fix-cdm02-mv.py
backend/.venv/Scripts/python.exe -X faulthandler -B -u .fix-cdm02-verification.py
backend/.venv/Scripts/python.exe -X faulthandler -B -u .fix-cdm02-verification.py --archive-only
backend/.venv/Scripts/python.exe -X faulthandler -B -u .fix-cdm02-verification.py --archive-only --approved-control
backend/.venv/Scripts/python.exe -B -u .fix-cdm02-verification.py --archive-only --approved-control --graph-control-smoke
```

Hai verifier INT.07D/G trả lỗi `Expected migrations 0001–0006` qua `scripts/verify-source-adapter.py`. `verify-data-pipeline.py` có cùng kỳ vọng 0006, đồng thời hardcode counts và approval policy cũ. Lượt chẩn đoán dùng các helper hiện có qua `runpy` với SQLite 0007.

Báo cáo là file duy nhất được giữ lại. Hai script chẩn đoán tạm, SQLite fixture và các broker/Neo4j disposable được dọn. Mã nguồn, test hiện có, Git index và DB SOC được giữ nguyên.

## Các file cần xử lý ở lượt sửa tiếp

- `backend/src/soc_graphrag/modules/normalization/mapping/service.py` và `mapping_input/builder.py` cần thống nhất contract giữa nhận diện theo source/parser và explicit attestation. Các kiểm tra raw reference, digest và evidence mâu thuẫn cần được bảo toàn.
- `scripts/verify-source-adapter.py`, `scripts/verify-data-pipeline.py`, `scripts/verify-normalization-worker.py`, `scripts/verify-event-builder.py`, `scripts/verify-raw-consumer.py` và các fixtures/tests gọi chúng cần oracle tương ứng migration 0007 và CDM policy. Các ca `INPUT_INVALID` phải được đánh giá lại sau khi sửa lỗi nghiệp vụ.
- `backend/tests/test_mapping_config_registry.py`, `backend/tests/test_validation_gate.py` và các test liên quan trong `backend/tests/cdm_core/` cần theo đúng revision mapping, policy và điều kiện OpenSSH mà chúng kiểm tra.
- `README.md`, `docs/int07_design.md` và `docs/graph_schema_v1.md` cần cập nhật catalog, producer recognition và quy tắc `time_kind=unknown` sau khi nghiệm thu được chạy lại.
