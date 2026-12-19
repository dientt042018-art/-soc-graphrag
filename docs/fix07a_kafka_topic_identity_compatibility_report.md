# FIX.07A — Nghiệm thu tương thích Kafka Topic Identity

**Kết luận PASS.** Kafka CLI và hai tiến trình Python độc lập đọc cùng Topic ID `uIYZDY5oT7Gu-98CN3fDFQ` trên Kafka 4.3.2. Cả ba kết quả giải mã thành cùng 16 byte `b886190d8e684fb1aefbdf023777c315`. Incarnation và Cluster ID `iUyD7dyN3UOAXB2QC3B_QA` khớp với kiểm kê KG.INT.01D. Cluster ID cũng được xác nhận qua `kafka-cluster.sh`.

## Phạm vi mã nguồn

- Bốn file ban đầu khớp byte với ZIP `FIX07A_Complete_Files.zip`. Áp dụng duy nhất Ruff I001 để định dạng khối import trong `test_fix07a_topic_identity.py`. JSON đi kèm ghi SHA-256 của cả bản ZIP và các file thực tế.
- `KafkaAdmin.topic_identity()` đọc đủ 16 byte UUID bằng Metadata v12, yêu cầu broker tắt auto-create topic cho request và đối chiếu cluster cùng tập partition với SDK. Producer, Raw Consumer, dependencies, Docker Compose, Data Pipeline và Knowledge Graph không có thay đổi do FIX.07A. Cả 13 pin từ nghiệm thu KG.INT.01C khớp digest.
- Môi trường kiểm chứng dùng Python 3.12.16 trên Windows AMD64, confluent-kafka 2.16.2 và librdkafka 2.16.0. Phạm vi live là broker PLAINTEXT hiện tại hỗ trợ Metadata v12. Archive đã có lịch sử pin topic cần đánh giá riêng trước khi chuyển định dạng identity.

## Kết quả kiểm thử

| Kiểm tra | Kết quả |
| --- | --- |
| FIX.07A | 20/20 PASS |
| Focused baseline, bật DS.02 thật | 285/285 PASS |
| `test_kafka.py` | 17/17 PASS |
| `test_raw_consumer.py` | 22/22 PASS |
| Lượt focused kết hợp | 344 PASS trong 129,15 giây |
| Ruff, `git diff --check`, `git diff --cached --check` | PASS |
| Full backend | 1591 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtest PASS và 1 warning trong 244,49 giây |

Full pytest trả exit 1. Đối chiếu KG.INT.01D khớp **122/122** lỗi theo node ID và trạng thái. Có 0 lỗi mới, 0 lỗi biến mất và 0 lỗi đổi trạng thái.

## Kiểm kê trước replay

| Thành phần | Kết quả thực tế |
| --- | --- |
| Kafka `soc.raw.logs.v1` | Partition 0, 1, 2 đều có low/high bằng 0. Group `soc-raw-ingestion-v1` có committed offset `null` cho cả ba. |
| SQLite chính | Đủ migration 0001–0010 và `quick_check` trả `ok`. Có 3 source, 3 binding, 0 raw record, 0 receipt, 0 normalized event, 0 graph job, 0 job item và 0 projection state. |
| Neo4j chính | 5.26.34 Community, database ID `D3476FF96A48F1AA899E368362DEEEBFAB68D9564D41DF714E5EB9924034ADC1`. Catalog v2.1 đúng với 15 constraint, 4 range index độc lập và 19 managed index ONLINE. Có 0 node, 0 relationship và 0 ownership marker. Không gửi DDL. |

Toàn bộ inventory SQLite và Neo4j khớp bản kiểm kê KG.INT.01D. Replay KG.INT.01D vẫn **NOT_RUN**. Không gửi log, tạo job, reset offset, xóa topic hoặc commit.

[JSON nghiệm thu](fix07a_kafka_topic_identity_compatibility_verification.json)
