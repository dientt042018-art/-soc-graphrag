# INT.10D – Báo cáo nghiệm thu

Verifier chạy SQLite và Neo4j Development ở chế độ chỉ đọc. Ý định đầu vào dùng fixture qua INT.10A. Planner, executor và evaluator chạy thực tế. Không gọi Gemini hoặc LLM khác. Hai lượt UC.01 được cấp scope sensor và host riêng để đánh giá các chuỗi bằng chứng trong đúng phạm vi quyền.

| Use case | Kết quả truy xuất | Đánh giá |
| --- | --- | --- |
| UC.01 mạng | 2 stage, 5 tool call. Lượt đầu có 3 Alert. Lượt bổ sung giữ 3 Alert và thêm 3 Flow. | H01 SUPPORTED. Signature đã duyệt và cặp EC.01 thỏa điều kiện. |
| UC.01 web | 1 stage, 2 tool call, 72 HTTP Event. | H02 SUPPORTED với 10 đường dẫn HTTP 404 khác nhau trong một cửa sổ 300 giây đúng nhóm nguồn và host scope. |
| UC.02 tài khoản | 1 stage, 4 tool call, 9 Event OpenSSH và Linux Audit. | Không kích hoạt giả thuyết. Dấu hiệu thu thập được không kích hoạt H03 hoặc H04 trong scope đã chọn. |

SQLite và Neo4j giữ nguyên trạng thái theo kiểm tra trước và sau. Mọi citation đã được kiểm tra có thể truy ngược tới evidence store của stage tương ứng. `SUPPORTED` là kết quả đối chiếu heuristic nghiệp vụ. Dữ liệu của lượt kiểm chứng này không xác nhận port scan, khai thác thành công hoặc chiếm quyền tài khoản.

## Kiểm thử

- 39 ca INT.10D đạt, gồm fixture cho cả bốn evaluator, truy xuất hai giai đoạn, ngân sách, xung đột evidence và QUERY. Các ca fixture SQLite dùng graph double.
- 432 ca tập trung INT.09–INT.10D đạt, gồm đủ 393 ca baseline INT.10C. Frontend INT.09E đạt 5 ca.
- Full backend có 2.017 PASS, 19 SKIP và 803 subtest PASS. Cả 61 FAIL và 61 ERROR khớp chính xác baseline theo node ID và trạng thái.
- Ruff check, Ruff format, kiểm tra cú pháp và whitespace đạt trên file thay đổi.

## Phạm vi thay đổi

- `resources/investigation_playbooks/` chứa hai playbook và catalog version 1.0.0. Tài liệu tham khảo các kỹ thuật ATT&CK T1046, T1190, T1110 và T1078.
- `backend/src/soc_graphrag/modules/evidence_reasoning/` chứa models, loader, selector, builder, evaluator, orchestrator và public exports.
- `query_understanding/service.py` thêm điểm vào để objective sinh nội bộ đi qua production validator. Planner, executor, query contract và Graph Schema giữ nguyên.
- `backend/tests/test_int10d_evidence_reasoning.py` và `scripts/verify-int10d-evidence-reasoning.py` kiểm thử offline và Development.
- `docs/int10d_evidence_reasoning.md`, báo cáo này và `docs/int10d_evidence_reasoning_verification.json` ghi contract, kết quả và lệnh PowerShell.

## Giới hạn

H03 và H04 có kiểm thử fixture dương tính và âm tính. Dữ liệu live UC.02 chưa kích hoạt hai giả thuyết này. Các ca có nhiều subject hoặc nhiều phạm vi không thể chọn duy nhất tiếp tục chạy truy xuất gốc. Khi timestamp hoặc bằng chứng liên kết thiếu, evaluator hạ mức kết luận. INT.10D không giả định có snapshot chung giữa hai stage.

Lệnh offline và runtime nằm trong [Hợp đồng và hướng dẫn PowerShell](int10d_evidence_reasoning.md).
