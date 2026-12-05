# INT.01A – Báo cáo xác minh Kafka Broker

Ngày xác minh 05/12/2026 (Asia/Saigon). Workspace `D:\soc-graphrag`. Kafka 4.3.2 hoạt động, topic raw có đúng cấu hình, và cả ba message kiểm thử còn nguyên sau restart và khi tạo lại container Kafka với cùng named volume.

## Preflight và Git

| Kiểm tra | Kết quả | Bằng chứng |
|---|---|---|
| Git và Foundation | PASS | `main` ở `f8c34d75fd13d6fffa51bb17fece03075de95c68`. Diff với Foundation checkpoint trống. Working tree có một file untracked từ trước là `.gitignore copy`. Đã rà AGENTS, README, Compose và báo cáo DEV.01B. |
| Docker và dung lượng | PASS | Docker Engine `29.4.3` Linux x86_64, Compose `v5.1.3`, 12 CPU, 7.44 GiB RAM. Trống khoảng 42.4 GiB trên C: và 44.7 GiB trên D:. `df -h` trong Docker báo khoảng 948 GiB khả dụng trên filesystem VM, dung lượng thực tế còn phụ thuộc ổ host. |
| Compose project hiện có | PASS | `soc-graphrag-dev` có Neo4j `5.26.34` healthy, volume `soc-graphrag-dev_neo4j-data`, chưa có Kafka service hoặc volume cùng tên trước khi triển khai. |
| Cổng Windows 9092 | PASS | Không thấy TCP endpoint dùng `9092` và cổng không thuộc dải dành riêng IPv4/IPv6 trước khi chạy. |
| Manifest chính thức | PASS | `docker buildx imagetools inspect apache/kafka:4.3.2` xác nhận manifest `linux/amd64`. |

## File và image bàn giao

- Sửa [`compose.yaml`](../compose.yaml) để thêm Kafka, probe health và named volume riêng.
- Tạo [`scripts/init-kafka-topics.ps1`](../scripts/init-kafka-topics.ps1) để provision và xác minh topic.
- Cập nhật [`README.md`](../README.md) và tạo [hướng dẫn vận hành Kafka trên Windows PowerShell](../infra/kafka/README.md).
- Tạo báo cáo này. HEAD và Git index giữ nguyên trong milestone. Các thay đổi INT.01A nằm trong working tree, cùng file `.gitignore copy` đã có trước.

| Thuộc tính | Giá trị xác minh |
|---|---|
| Image | `docker.io/apache/kafka:4.3.2`, chính thức JVM |
| Kafka CLI | `4.3.2` |
| Platform image đang dùng | `linux/amd64` |
| OCI index / RepoDigest | `sha256:852a0d49fc4e656b022e7f23785411802c9a088c78a7c5e39f33969de9c227a7` |
| Manifest riêng `linux/amd64` | `sha256:8f325fc00143fed78eabe00b033a86747078bb06edc21345d06651f77ae44f30` |

## Topology và storage

KRaft combined mode dùng một broker đồng thời làm controller, node `1`, quorum `1@kafka:29093`, Cluster ID `iUyD7dyN3UOAXB2QC3B_QA`. Default replication factor, broker minimum ISR và offsets replication factor đều bằng `1`. Transaction state và share coordinator state có replication factor và minimum ISR cùng bằng `1`. Auto topic creation tắt. Cấu hình dựa trên [ví dụ single-node của Apache Kafka 4.3.2](https://github.com/apache/kafka/blob/4.3.2/docker/examples/docker-compose-files/single-node/plaintext/docker-compose.yml) và [broker configs Kafka 4.3](https://kafka.apache.org/43/generated/kafka_config.html).

| Listener | Địa chỉ Kafka trả về | Host publish |
|---|---|---|
| EXTERNAL | `127.0.0.1:9092` trong kết quả broker API versions | Chỉ `127.0.0.1:9092/tcp` |
| INTERNAL | `kafka:29092` trong kết quả broker API versions | — |
| CONTROLLER | `CONTROLLER://kafka:29093` trong kết quả quorum | — |

Volume `soc-graphrag-dev_kafka-data` (`local`) mount ở `/var/lib/kafka/data` với `rw=true`. Cả hai Kafka log dir và metadata log dir dùng mount này. Process `appuser` (UID/GID `1000`) ghi được. Đã quan sát `meta.properties`, `__cluster_metadata-0` và segment `soc.test.int01a.v1-0/00000000000000000000.log` có 163 byte sau produce. `meta.properties` chứa cluster/node ID đã pin và directory ID `2zLOxmebNNBaMT9-v_l3Vg`, giữ nguyên từng dòng sau recreation. Startup chỉ cho image khởi tạo volume rỗng hoặc mở volume có metadata khớp cluster/node ID.

## Topic thực tế

`soc.raw.logs.v1` có topic ID `uIYZDY5oT7Gu-98CN3fDFQ`. Cả ba partition `0`, `1`, `2` đều có leader, replica và ISR là broker `1`.

| Thuộc tính | Giá trị broker trả về |
|---|---:|
| Partitions | 3 |
| Replication factor | 1 |
| `min.insync.replicas` | 1 |
| `cleanup.policy` | `delete` |
| `retention.ms` | `604800000` |
| `retention.bytes` | `1073741824` |
| `segment.bytes` | `67108864` |

Đã đối chiếu mô tả topic và dynamic topic configs. Provisioning chạy lại giữ nguyên topic ID, cấu hình và latest offsets `0,0,0`. Không gửi payload thử vào topic raw. Giá trị retention là cấu hình dev ban đầu, chưa benchmark.

## Kết quả kiểm thử

| Kiểm tra | Trạng thái | Quan sát |
|---|---|---|
| Compose, startup và health | PASS | `config --quiet` và `up --wait` thành công. Health probe dùng Kafka CLI list topics trên INTERNAL. |
| Phiên bản, quorum và advertised listeners | PASS | Image inspect và CLI xác nhận phiên bản/platform. `LeaderId=1`, `CurrentVoters` có node 1. CLI broker API versions từ trong container xác nhận cả hai advertised endpoint. |
| Kết nối TCP Windows | PASS | `TcpClient.Connect('127.0.0.1', 9092)` thành công. Host TCP và probe giao thức Kafka trong container được kiểm riêng. |
| Publish và storage | PASS | Docker inspect chỉ thấy external port và volume đúng mount. Có metadata và segment broker ghi thật. |
| Provisioning và idempotency | PASS | Tạo topic thành công. Chạy lại khi topic đã có giữ nguyên ID/config/offsets. Ba record đã produce vào topic smoke vẫn đọc được sau lượt chạy lại. |
| Báo sai lệch topic | PASS (mock) | Dùng PowerShell mock cho CLI trả 2 partition và `cleanup.policy=compact,delete`. Script báo cả hai sai lệch, chỉ gọi describe một lần. |
| Smoke produce/consume | PASS | `soc.test.int01a.v1`, partition `0`, nhận chính xác ba chuỗi `int01a-20261205-8c51c80f-01` đến `-03` theo thứ tự gửi. |
| Restart Kafka | PASS | Container ID `64545b7619f6` giữ nguyên, trở lại `healthy`, consume lại 3/3 payload. |
| Recreation Kafka | PASS | Container ID đổi thành `8a9797960a77`, volume và `meta.properties` vẫn giữ nguyên. Consume lại 3/3 payload, quorum vẫn hoạt động và topic raw giữ nguyên. |
| Neo4j Foundation regression | PASS | Neo4j `5.26.34 community` báo healthy, `RETURN 1 AS ok` trả `1` trước và sau recreation. Container ID `e5fa695e283e`, thời điểm khởi chạy và volume mounts không đổi. `soc-graphrag-dev_neo4j-data` giữ nguyên tên, driver và thời điểm tạo. |
| Foundation pytest và Ruff | PASS | Pytest 5/5, Ruff đạt bằng `backend/.venv` hiện có. |
| Kafka protocol từ Python trên host | NOT TESTED | Dành cho INT.01B. |
| Benchmark retention, tải và HA | NOT TESTED | Ngoài phạm vi INT.01A. Môi trường single broker không có failover. |

## Lệnh đã thực thi

Các lệnh chính chạy từ root workspace. Các lệnh Docker và probe OS cần quyền thích hợp đã được chạy qua cơ chế xin quyền của môi trường.

```powershell
git rev-parse HEAD
git status --short --branch
git diff --stat f8c34d75fd13d6fffa51bb17fece03075de95c68
docker info --format 'engine={{.ServerVersion}} os={{.OSType}} arch={{.Architecture}} cpus={{.NCPU}} memory_bytes={{.MemTotal}}'
docker compose version
docker system df
Get-PSDrive D,C
Get-NetTCPConnection -LocalPort 9092 -ErrorAction SilentlyContinue
netsh interface ipv4 show excludedportrange protocol=tcp
netsh interface ipv6 show excludedportrange protocol=tcp
docker exec soc-graphrag-dev-neo4j-1 df -h /data
docker buildx imagetools inspect apache/kafka:4.3.2
docker compose -p soc-graphrag-dev config --quiet
docker compose -p soc-graphrag-dev up -d --no-deps --wait --wait-timeout 150 kafka
docker image inspect apache/kafka:4.3.2
docker compose -p soc-graphrag-dev port kafka 9092
pwsh -NoProfile -File ./scripts/init-kafka-topics.ps1
```

Dùng `docker inspect` để chỉ đọc các trường trạng thái, port, image và mount đã chọn. Dùng `docker volume inspect` để đối chiếu Kafka/Neo4j volume. Qua `docker compose -p soc-graphrag-dev exec -T kafka`, đã thực thi các lệnh trong `/opt/kafka/bin/`:

- `kafka-topics.sh --version`, `--list`, `--describe --topic soc.raw.logs.v1`, và `--create --if-not-exists --topic soc.test.int01a.v1 --partitions 1 --replication-factor 1` qua bootstrap INTERNAL. Health check thực thi `--list`.
- `kafka-broker-api-versions.sh --bootstrap-server kafka:29092` và cùng lệnh với bootstrap `127.0.0.1:9092` bên trong container.
- `kafka-metadata-quorum.sh --bootstrap-server kafka:29092 describe --status` trước/sau recreation.
- `kafka-configs.sh --bootstrap-server kafka:29092 --entity-type topics --entity-name soc.raw.logs.v1 --describe` và `kafka-get-offsets.sh --bootstrap-server kafka:29092 --topic <topic> --time latest`.
- `kafka-console-producer.sh --bootstrap-server kafka:29092 --topic soc.test.int01a.v1 --producer-property acks=all` đọc ba chuỗi từ stdin.
- `kafka-console-consumer.sh --bootstrap-server kafka:29092 --topic soc.test.int01a.v1 --partition 0 --offset 0 --max-messages 3 --timeout-ms 10000` sau provision, restart và recreation.
- `id`, `test -w`, `cat meta.properties`, `ls -l` và `df -h` tại log dir/mount để kiểm trạng thái lưu trữ.

```powershell
docker compose -p soc-graphrag-dev restart --no-deps kafka
docker compose -p soc-graphrag-dev up -d --no-deps --force-recreate --wait --wait-timeout 150 kafka
docker compose -p soc-graphrag-dev ps -a
backend/.venv/Scripts/ruff.exe check backend scripts
backend/.venv/Scripts/python.exe -m pytest backend -q
backend/.venv/Scripts/python.exe scripts/verify-neo4j.py
git diff --check
```

## Trạng thái cuối và bàn giao

- `soc-graphrag-dev-kafka-1` healthy, `127.0.0.1:9092`, volume `soc-graphrag-dev_kafka-data`. Topic raw sẵn sàng. Topic smoke được giữ riêng với ba message đã xác minh.
- `soc-graphrag-dev-neo4j-1` healthy, `127.0.0.1:7474` và `127.0.0.1:7687`, volume ban đầu.
- Không có blocker hoặc kiểm tra bắt buộc thất bại. CLI producer phát cảnh báo deprecation cho `--producer-property` và đã gửi thành công. Kafka cảnh báo dấu chấm/gạch dưới trong tên topic có thể trùng khi xuất metric. Hai tên topic vẫn theo yêu cầu. Các cờ, cách giữ volume và lệnh tái lập được ghi trong [hướng dẫn Kafka](../infra/kafka/README.md).
- Đủ điều kiện bàn giao cho INT.01B. Kiểm thử host client có thể dùng broker đang healthy tại `127.0.0.1:9092` và topic kiểm thử riêng khi milestone đó được giao. INT.01A dừng sau khi xác minh broker.
