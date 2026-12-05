# Kafka Broker cho môi trường phát triển

Compose project `soc-graphrag-dev` chạy `apache/kafka:4.3.2`, image JVM chính thức. Một tiến trình KRaft làm broker và controller với node ID `1` và quorum `1@kafka:29093`. Cluster ID cố định là `iUyD7dyN3UOAXB2QC3B_QA`. Auto topic creation tắt. Replication factor và minimum ISR là `1` cho broker/topic mặc định và các internal topic áp dụng cho offsets, transaction state và share coordinator state.

| Listener | Cổng container | Địa chỉ Kafka quảng bá | Host publish |
|---|---:|---|---|
| EXTERNAL | 9092 | `127.0.0.1:9092` | `127.0.0.1:9092` |
| INTERNAL | 29092 | `kafka:29092` | — |
| CONTROLLER | 29093 | Quorum `1@kafka:29093` | — |

INTERNAL là listener liên broker. PLAINTEXT phục vụ phát triển cục bộ và không có xác thực hoặc TLS. Single broker không có failover hoặc replica dự phòng.

## Khởi chạy trên Windows PowerShell

Chạy lệnh tại root repo với Docker Linux Engine, Docker Compose, PowerShell 7 và `.env` cục bộ đã thiết lập theo [README](../../README.md). Compose cần `.env` để nội suy cấu hình chung của project.

```powershell
docker compose -p soc-graphrag-dev config --quiet
docker compose -p soc-graphrag-dev up -d --no-deps --wait --wait-timeout 150 kafka
pwsh -NoProfile -File ./scripts/init-kafka-topics.ps1
docker compose -p soc-graphrag-dev ps kafka
Test-NetConnection 127.0.0.1 -Port 9092
docker compose -p soc-graphrag-dev exec -T kafka /opt/kafka/bin/kafka-metadata-quorum.sh --bootstrap-server kafka:29092 describe --status
docker compose -p soc-graphrag-dev exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:29092 --describe --topic soc.raw.logs.v1
```

`Test-NetConnection` xác nhận TCP. Health check và Kafka CLI gửi yêu cầu giao thức Kafka thực sự. Probe health dùng `kafka-topics.sh --list` trên listener INTERNAL. Dừng riêng Kafka bằng `docker compose -p soc-graphrag-dev stop kafka`.

## Volume và cấu hình topic

`soc-graphrag-dev_kafka-data` được mount tại `/var/lib/kafka/data`, dùng cho cả event log và KRaft metadata. Khi volume rỗng, image khởi tạo storage với Cluster ID cố định. Khi `meta.properties` có sẵn, startup kiểm tra Cluster ID và Node ID trước khi mở broker. Volume không rỗng mà thiếu metadata sẽ bị từ chối khởi động. Giữ nguyên Cluster ID và volume khi restart hoặc recreate container.

Script provisioning tạo `soc.raw.logs.v1` nếu thiếu và kiểm tra lại topic sau đó. Khi phát hiện sai lệch, script báo lỗi và giữ nguyên topic. Test message chỉ được dùng trên `soc.test.int01a.v1`.

| Thuộc tính | Giá trị dev |
|---|---:|
| Partitions | 3 |
| Replication factor | 1 |
| `min.insync.replicas` | 1 |
| `cleanup.policy` | `delete` |
| `retention.ms` | `604800000` (7 ngày) |
| `retention.bytes` | `1073741824` (1 GiB mỗi partition) |
| `segment.bytes` | `67108864` (64 MiB) |

Các giá trị là cấu hình ban đầu chưa benchmark. Kafka xóa theo segment, nên dung lượng có thể tạm vượt ngưỡng retention. Dung lượng volume còn bao gồm metadata, internal topics và các topic khác.

Cấu hình đối chiếu với [Docker Compose single-node của Kafka 4.3.2](https://github.com/apache/kafka/blob/4.3.2/docker/examples/docker-compose-files/single-node/plaintext/docker-compose.yml) và [broker configs Kafka 4.3](https://kafka.apache.org/43/generated/kafka_config.html).
