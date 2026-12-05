# INT.04C – Failure & Recovery Verification

## Ranh giới kiểm thử

FR-01 và FR-02 kết thúc interpreter thử bằng `os._exit` đúng tại điểm đánh dấu. FR-01 dừng sau khi SQL đã ghi trong transaction nhưng trước outer COMMIT. FR-02 dừng sau outer COMMIT và trước lời gọi native offset commit. Restart dùng cùng DB, topic ID và group. Lần chạy đầu dành 25 giây cho restart, thiếu thời gian để Kafka hoàn tất rebalance sau crash không có LeaveGroup. Broker được quan sát ở `PREPARING_REBALANCING`. Harness tăng deadline tiến trình lên 75 giây. Điều chỉnh thuộc harness, giữ nguyên cấu hình worker.

FR-04 dùng cạnh tranh write lock SQLite thật. FR-05 dùng trigger SQLite tạm để từ chối insert quarantine. FR-06 dùng native commit thành công ở partition đầu và lỗi kiểm soát trước lời gọi native ở partition sau. C-E4-A và C-E4-B dùng Kafka và SQLite thật. Kết quả commit mà worker thấy được điều khiển tại boundary ứng dụng. Nhánh B chỉ loại xác nhận sau khi native commit đã trả thành công. Native acknowledgement loss là ca độc lập.

Thứ tự cột số đếm trong phần kết quả là raw records, delivery receipts, quarantine và processing states.

## Hướng dẫn phục hồi cho operator

1. Dừng worker và kiểm tra tiến trình owner đã thoát. Nếu native synchronous commit vượt deadline vận hành, supervisor có thể kết thúc đúng tiến trình worker. Hành động này để lại kết quả commit chưa xác định. Giữ DB SQLite và Kafka volume.
2. Khi Kafka khả dụng, đối chiếu cluster ID, topic ID, broker committed offset và low/high watermark cho từng partition. Trong SQLite, tìm receipt thuộc đúng stream. Với committed offset dương, kiểm tra receipt tại `offset - 1` và tính toàn vẹn DB. Giữ lại kết quả theo từng partition nếu lần commit cuối chỉ xác nhận một phần.
3. Nếu committed offset hợp lệ và receipt đối chiếu tồn tại, khởi động lại với bootstrap tắt. Khi broker giữ vị trí cũ, replay trả `ALREADY_PERSISTED` cho delivery có trùng tọa độ và fingerprint. Khi broker đã ghi offset mới, worker bắt đầu tại offset đó. Nếu fingerprint sai, phạm vi Kafka không hợp lệ hoặc stream đã đổi, dừng và điều tra.
4. Khi không có committed offset nhưng SQLite đã có receipt, mặc định worker dừng ngay cả khi bootstrap bật. Chỉ chọn replay từ 0 sau khi xác minh đây là gián đoạn lần commit đầu, không có member hoạt động, cùng cluster/topic incarnation, low watermark bằng 0 và có bằng chứng lịch sử phù hợp cho **từng** partition liên quan. Ghi lại quyết định, đặt tường minh offset 0 cho đúng group/partition đã xác minh khi worker dừng, rồi đọc lại offset từ broker. Khởi động lại với bootstrap tắt và kiểm tra receipt không nhân đôi. Không suy ra vị trí khôi phục từ receipt offset lớn nhất. Nếu có retention gap hoặc lịch sử group không xác định, giữ trạng thái dừng và phục hồi dữ liệu hoặc điều tra trước khi thay offset.

## Tái lập và phạm vi

Workspace `D:\soc-graphrag`, HEAD `bb9c81cbecff8faeac7b411752396c18d35a300a`. Index trống. Harness dùng topic `soc.test.int04c.<run>.<case>`, group độc lập và SQLite tạm có migration 0001–0002, Source Registry và credential thử. Mọi lần ghi, thay offset thử, xóa/tạo lại topic hoặc xóa prefix do retention mô phỏng đều nằm trong namespace test. Các topic thử còn lại theo retention Kafka. Harness kết thúc các subprocess do nó tạo. Không cần chạy Gateway.

```powershell
backend/.venv/Scripts/python.exe -u scripts/verify-raw-recovery.py
backend/.venv/Scripts/python.exe -u scripts/verify-raw-recovery.py --case FR-03 --case C-E4-B
backend/.venv/Scripts/python.exe -u scripts/verify-raw-recovery.py --case C-E3 --case STREAM-RESTART --interrupt
```

Chế độ `--interrupt` cần quyền riêng và preflight broker rảnh ngay trước lúc dừng Kafka. `finally` khôi phục Kafka trong Compose, giữ container và volume, kiểm tra Neo4j. `--case` chọn ca và có thể lặp. Mã thoát 0 cho các ca được chọn đều đạt, 1 khi có FAIL/audit lỗi, 2 khi có BLOCKED hoặc NOT TESTED trong tập được chọn. C-E4 native acknowledgement loss được báo riêng.

## Kết quả khi Kafka hoạt động

Lượt `89dffb15880449a0` dùng broker thật và SQLite file tạm. Bảng ghi committed offsets theo thứ tự partition 0, 1, 2 và số đếm SQLite theo thứ tự đã nêu.

| Ca | Kết quả | Quan sát |
|---|---|---|
| FR-01 | PASS | Process exit 71 trước outer COMMIT. Broker vẫn `(1,1,1)`, SQLite chỉ có 3 records/receipts/state từ seed. Restart archive fixture đúng raw bytes và hash, offsets `(2,1,1)`, số đếm `(4,4,0,4)`. |
| FR-02 | PASS | Process exit 72 sau SQLite commit, broker vẫn `(1,1,1)`. Restart trả `ALREADY_PERSISTED`, giữ nguyên receipt và số đếm `(4,4,0,4)`, offsets `(2,1,1)`. |
| FR-03 | PASS | Sau crash lần commit đầu, ba broker offsets còn thiếu và SQLite đã có receipt ở `0:0`. Restart ngay cả khi bật bootstrap vẫn dừng. Khi đã xác minh watermark 0 và topic identity, seed 0 tường minh cho group thử, replay từ 0 trả `ALREADY_PERSISTED`. Offsets cuối `(1,0,0)`, số đếm `(1,1,0,1)`. |
| FR-04 | PASS | Khóa writer SQLite gây `raw_storage_unavailable`, offsets giữ `(1,1,1)`. Sau khi nhả khóa, restart archive đúng dữ liệu, offsets `(2,1,1)`, số đếm `(4,4,0,4)`. |
| FR-05 | PASS | Lỗi ghi quarantine giữ offsets `(1,1,1)` và không để receipt một phần. Sau khi bỏ trigger thử, restart bảo toàn bytes malformed, offsets `(2,1,1)`, số đếm `(3,4,1,3)`. |
| FR-06 | PASS | Hai receipt đã bền trước lời gọi commit đầu tiên. Lỗi kiểm soát trước native commit thứ hai để broker ở `(2,1,1)`, SQLite `(5,5,0,5)`. Restart chỉ redeliver partition 1, cuối `(2,2,1)`. |
| C-E4-A | PASS | Lỗi kiểm soát trước native call giữ broker ở `(1,1,1)`. Restart trả `ALREADY_PERSISTED`, broker tiến `(2,1,1)`, SQLite `(4,4,0,4)`. |
| C-E4-B | PASS | Native call xác nhận, harness giữ lại xác nhận ở boundary ứng dụng. Broker thực tế `(2,1,1)`. Restart archive đúng fixture mới, cuối `(3,1,1)`, SQLite `(5,5,0,5)`. |
| C-E4 native acknowledgement loss | NOT TESTED | Không quan sát tình huống mất phản hồi Kafka ở tầng native. |
| Stream recreated | PASS | Cùng tên topic thử có topic ID khác sau khi tạo lại. Worker dùng pin cũ dừng trước khi ghi receipt hoặc tiến offset. |
| Retention gap | PASS | Prefix của partition thử bị xóa tới low watermark 2 trong khi committed offset vẫn 1. Worker dừng, SQLite và broker offsets giữ nguyên. |

## C-E3 và broker restart

Lượt `9efa2311e8f34b40` đạt **C-E3 PASS** cho tái lập native call vượt deadline, kiểm soát process và recovery. **STREAM-RESTART PASS**. Preflight xác minh Docker context cục bộ, Kafka bind loopback, mạng chỉ có Kafka và Neo4j, một member duy nhất thuộc group thử và không có TCP client ngoài harness. Kafka container `8a9797960a77`, volume `soc-graphrag-dev_kafka-data`, cluster `iUyD7dyN3UOAXB2QC3B_QA` và topic ID thử `AAAAAGc1SF8AAAAAfcH4FQ` giữ nguyên sau restart. Neo4j `e5fa695e283e` giữ trạng thái và thời điểm khởi chạy.

Owner vượt qua bước verify identity và SQLite COMMIT khi broker còn hoạt động. Parent đọc được receipt của record thử tại `0:1`, thấy SQLite có `(4,4,0,4)` và broker vẫn `(1,1,1)`. Harness dừng Kafka rồi mở gate, cho phép owner vào `KafkaConsumer.commit(record)` thật. Sau **20,00 giây** native commit vẫn chưa trả về. Parent kết thúc đúng cây tiến trình thử, kiểm tra PID interpreter đã thoát và khôi phục Kafka bằng Compose trong `finally`. Không dùng thread khác gọi Consumer.

Sau khôi phục, Admin API vẫn thấy `(1,1,1)`. Kết luận broker chưa tiến offset trong lượt này dựa trên lần đọc sau recovery. Worker mới nhận redelivery `0:1` với `ALREADY_PERSISTED`, archive record mới `0:2` và đưa offsets tới `(3,1,1)`. SQLite cuối `(5,5,0,5)`. C-E3 xác nhận giới hạn hiện tại của native synchronous commit: không có hard deadline trong worker. Deadline 20 giây thuộc parent, và worker vẫn cần process supervision theo hướng dẫn phía trên.

## Regression và bảo toàn workspace

- **336/336 pytest PASS**, một cảnh báo deprecation Starlette/HTTPX đã biết. Lệnh `backend/.venv/Scripts/python.exe -m pytest backend -q --basetemp backend/.pytest_cache/int04c-regression --tb=short`.
- Ruff, `uv lock --check` offline và kiểm tra Git whitespace cho cả file chưa track đều đạt.
- `integrity_check` và `foreign_key_check` đạt trên SQLite của các ca hoàn tất và snapshot chỉ đọc của DB SOC. Bốn bảng raw và bảng credential của DB SOC đều rỗng.
- Latest offsets raw production giữ `{0: 0, 1: 0, 2: 0}`. Production group trả `OFFSET_INVALID (-1001)` cho cả ba partition trước và sau. Kafka và Neo4j healthy. Neo4j thực thi `RETURN 1 AS ok`.
- SHA-256 của các file INT.04A–B, migrations 0001–0002, DB SOC và `.gitignore copy` giữ nguyên. Harness đóng hoặc kết thúc subprocess thử và dọn thư mục SQLite tạm. Chỉ bổ sung [harness](../scripts/verify-raw-recovery.py) và báo cáo này. Không cần sửa mã nghiệp vụ hoặc thêm regression test mã sản phẩm.

## Điều kiện chuyển bước

12 ca có kết quả PASS. C-E4 native acknowledgement loss là **NOT TESTED**. Hai nhánh phục hồi C-E4 đã được kiểm chứng bằng controlled application fault kết hợp broker offset thật, và C-E3 cung cấp thêm bằng chứng thực tế cho nhánh không tiến offset. INT.04D có thể kiểm chứng Acquisition-to-Archive trên hạ tầng test riêng khi được giao, với điều kiện giữ hướng dẫn recovery và tiếp tục theo dõi giới hạn native acknowledgement loss. Chưa stage hoặc commit.
