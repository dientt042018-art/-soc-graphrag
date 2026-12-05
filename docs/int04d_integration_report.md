# INT.04D – Acquisition-to-Archive Integration

Lượt `335ac06480ad4198` đạt kiểm thử tích hợp trên `D:\soc-graphrag`, HEAD `bb9c81cbecff8faeac7b411752396c18d35a300a`. Uvicorn chạy qua socket loopback, worker dùng Kafka thật. Cả hai dùng chung SQLite tạm có migration 0001–0002, Source Registry và credential tổng hợp. Topic `soc.test.int04d.335ac06480ad4198` có 3 partitions, replication factor 1. Worker dùng group `soc-int04d-335ac06480ad4198` và xác minh cluster ID cùng topic ID do broker trả.

## Kết quả

| Kiểm tra | Kết quả quan sát |
|---|---|
| Suricata, OpenSSH, Ansible | HTTP 202 và receipt lần lượt `0:0`, `0:1`, `0:2`. Kafka và SQLite khớp raw bytes, SHA-256, source metadata và timestamps. Mỗi raw record có trạng thái PENDING. |
| Retry cùng ID và payload | HTTP 202 tại `0:3`, receipt DUPLICATE dùng raw ID ban đầu. |
| Cùng ID, payload khác | HTTP 202 tại `0:4`, sau đó SQLite ghi QUARANTINED với reason MESSAGE_ID_CONFLICT. Raw record và PENDING state ban đầu giữ nguyên. Quarantine lưu nguyên Kafka value, key và headers. |
| ID khác, payload giống | HTTP 202 tại `0:5`, tạo raw ID độc lập. |
| Credential sai, source chưa được cấp quyền | HTTP 401 và 403, cả hai `not_enqueued`. Kafka latest offsets, committed offsets và SQLite row counts giữ nguyên. |
| Shutdown và restart | Hai lifecycle Gateway đều đóng admission, dừng coordinator và giải phóng cổng. Owner worker kết thúc mỗi lượt. Record gửi khi worker dừng nhận 202 tại `0:6`. SQLite và committed offsets giữ nguyên đến khi worker restart. Worker chỉ archive record mới, giữ nguyên các receipt cũ. |

| Giai đoạn | Raw records | Receipts | Quarantine | PENDING | Kafka committed offsets |
|---|---:|---:|---:|---:|---|
| Sau ba source đầu | 3 | 3 | 0 | 3 | `{0: 3, 1: null, 2: null}` |
| Trước restart | 4 | 6 | 1 | 4 | `{0: 6, 1: null, 2: null}` |
| Sau restart và shutdown | 5 | 7 | 1 | 5 | `{0: 7, 1: null, 2: null}` |

Cả bảy Kafka record trong lượt này nằm ở partition 0 theo partition key của fixture. Hai partition còn lại chưa có record hoặc committed offset. Khi restart, bootstrap chỉ áp dụng cho các partition chưa dùng, với low watermark bằng 0 và không có local receipt. Partition 0 tiếp tục từ committed offset 6. Ca này kiểm chứng restart bình thường. Giới hạn C-E4 native acknowledgement loss tiếp tục được chấp nhận như ở INT.04C.

## Hồi quy và bàn giao

- Full pytest chạy một lần, **336/336 PASS**. Có một cảnh báo deprecation Starlette/HTTPX đã biết. Ruff và kiểm tra whitespace Git đạt.
- SQLite tạm đạt `integrity_check` và `foreign_key_check`, sau đó được dọn. SHA-256 của DB SOC và migration 0001–0002 khớp trước/sau. Latest offsets production giữ `{0: 0, 1: 0, 2: 0}`. Group production vẫn thiếu committed offset ở cả ba partitions.
- Thêm [harness integration](../scripts/verify-acquisition-to-archive.py) và báo cáo này. Harness tái sử dụng `verify-http-acquisition.py` và `verify-raw-consumer.py`. Không sửa mã sản phẩm hoặc hai harness cũ. Index trống.

```powershell
backend/.venv/Scripts/python.exe -u scripts/verify-acquisition-to-archive.py
```
