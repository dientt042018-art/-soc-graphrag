# INT.10F-FIX.02 – Response Validator Refinement

**Offline và F04 trên Development với provider mock đạt. Gemini live không chạy.** Bản sửa chỉ chạm bộ kiểm tra và prompt INT.10E. Không thay đổi các quy tắc truy xuất, đánh giá, dữ liệu vận hành hoặc contract INT.10A–D.

## Nguyên nhân và khả năng tái hiện

`docs/int10f_investigation_live.json` ghi query READY, retrieval COMPLETE, H01 SUPPORTED và fallback `UNSAFE_OUTPUT`. Metadata lịch sử chỉ ghi mã chung, không có trường hay điều kiện bị vi phạm. Vì vậy chưa thể xác định một trong bốn điều kiện nào đã gây ra lượt live đó.

Fixture INVESTIGATION trước bản sửa tái hiện hai trường hợp từ chối sai. Phản hồi dùng CRLF bị bỏ LF trong bản sao đem quét, để lại ký tự CR mà `_SECRET` chặn. Phản hồi dùng tab cũng khớp nhóm ký tự điều khiển của cùng regex. Fixture dùng LF đã qua ngay từ trước. Lượt tái hiện trước bản sửa có 2 FAIL và 1 PASS, với nội dung tổng hợp và provider mock.

## Quy tắc trước và sau

| Điều kiện | Trước | Sau |
| --- | --- | --- |
| Prose chỉ có whitespace | `UNSAFE_OUTPUT` | `UNSAFE_OUTPUT`, chi tiết `EMPTY_TEXT` và trường lỗi. Chuỗi rỗng vi phạm minLength vẫn bị từ chối ở schema nếu field đó có minLength. |
| Prose vượt giới hạn phía validator | `UNSAFE_OUTPUT` | `UNSAFE_OUTPUT`, chi tiết `TEXT_TOO_LONG`, trường, giới hạn và chiều dài. Chuỗi vượt giới hạn Pydantic vẫn bị từ chối ở schema. |
| UUID hoặc chuỗi hex 64 ký tự | `UNSAFE_OUTPUT` | `GRAPH_ID_DETECTED` trong diagnostic. Regex và cơ chế chặn giữ nguyên. |
| Mẫu `_SECRET` | Gộp URL, mẫu credential, token dài và ký tự điều khiển vào `UNSAFE_OUTPUT` | `SECRET_PATTERN_DETECTED` trong diagnostic. Chỉ đổi bản sao dùng để quét output bằng cách thay CRLF, LF và tab bằng khoảng trắng. Lone CR, ESC, mẫu credential bị ngắt bằng whitespace, URL và token dài vẫn bị chặn. |

Diagnostic chỉ lưu stage, mã lý do, đường dẫn trường cố định và số liệu về giới hạn khi áp dụng. Nó không lưu văn bản bị từ chối hay chuỗi khớp regex. Output trả về giữ nguyên cách xuống dòng ban đầu. Sàng lọc câu hỏi trước Cloud vẫn dùng `_SECRET` nguyên trạng. Các kiểm tra JSON, schema, citation và hypothesis được giữ nguyên.

Pydantic vẫn giới hạn answer 2.400 ký tự và finding 600 ký tự. Validator vẫn giới hạn mỗi next step 2.400 ký tự. Prompt giờ nêu đủ cả ba giới hạn. Schema gửi Gemini giữ kiểu và giới hạn số phần tử hiện có. Kiểm thử kiểm tra đúng ngưỡng và vượt ngưỡng, bao gồm lỗi schema của finding.

## Kiểm chứng

- Regression INT.10E–F đạt 78 ca, gồm 18 ca FIX.02 mới.
- Regression mở rộng INT.09–INT.10F đạt 510 ca, gồm đủ 492 ca baseline FIX.01. Ruff check, Ruff format và kiểm tra whitespace đạt.
- Câu **“Điều tra dấu hiệu dò quét của IP 172.19.131.174.”** chạy riêng với đúng sensor scope của lượt cũ, dùng SQLite/Neo4j Development chỉ đọc và mock Gemini trả CRLF/tab. Kết quả `GENERATED`, 3 Alert, 3 cặp EC.01, 6 citation và H01 `SUPPORTED`. Kiểm tra trước và sau xác nhận dữ liệu giữ nguyên.
- Gemini live `NOT_RUN`, 0 lượt gọi. Kết quả đối với văn bản thực tế do Gemini sinh chưa được kiểm chứng lại.

Thay đổi nằm ở `response_generation/validator.py`, `response_generation/prompts.py` và `backend/tests/test_int10f_fix02.py`. `context_builder.py` và `models.py` đã được rà soát và giữ nguyên.

## Giới hạn

Regex vẫn chặn URL, chuỗi hex 64 ký tự và chuỗi giống token dài, kể cả một số định danh IOC hợp lệ. Report giữ giới hạn này vì chỉ nhìn văn bản chưa đủ căn cứ để phân biệt định danh được phép với secret hoặc ID nội bộ. `SECRET_PATTERN_DETECTED` có nghĩa là khớp chính sách regex. Diagnostic không chứng minh chuỗi đó là credential thật.

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
& $py -B -m pytest backend/tests/test_int10e_response_generation.py backend/tests/test_int10f_graphrag_integration.py backend/tests/test_int10f_fix01.py backend/tests/test_int10f_fix02.py -q
```
