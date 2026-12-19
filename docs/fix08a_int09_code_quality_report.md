# FIX.08A — INT.09 Code Quality Cleanup

**Kết luận PASS.** Ruff báo **0 chẩn đoán** trên toàn bộ phạm vi INT.09A–D. Đã xử lý đủ 36 chẩn đoán trong báo cáo INT.09.

| Quy tắc | Số đã sửa | Thay đổi |
| --- | ---: | --- |
| I001 | 9 | Sắp xếp và định dạng import. |
| F811 | 23 | Giữ nguyên các fixture của C và gán tường minh trong module test D. Xóa chỉ thị `noqa` cũ. |
| FURB192 | 4 | Dùng `min` để chọn cùng phần tử nhỏ nhất trong các verifier B, C và D. |

Có 10 file Python thay đổi. Đối chiếu AST xác nhận phần thân hàm và assertion test giữ nguyên, ngoài bốn phép chọn phần tử đã nêu trong verifier. Không vô hiệu hóa quy tắc Ruff, xóa test hoặc bỏ qua test INT.09. `git diff --check`, `git diff --cached --check` và kiểm tra whitespace trên các file chưa được Git theo dõi đều đạt.

## Kiểm thử

| Kiểm tra | Kết quả |
| --- | --- |
| INT.09A–D | 80/80 PASS |
| Focused regression | 424/424 PASS |
| Full backend | 1.671 PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtest PASS, 1 warning |
| Live verifier A, B, C, D | 4/4 PASS trên SQLite và Neo4j hiện có |

Full pytest trả mã 1. Cả **122/122** lỗi khớp chính xác FIX.07A theo node ID và trạng thái FAIL/ERROR. Không có lỗi mới, lỗi biến mất hoặc đổi trạng thái. Các test ghi dữ liệu chạy trên fixture riêng, và lượt regression giữ chế độ tắt các case cần container Neo4j thử nghiệm.

Bốn kết quả live khớp lần nghiệm thu INT.09 trước. Có 266 Event với ID và fingerprint đúng KG.INT.01D, 266 raw record, 266 lineage hash tái tính và 266 `VERIFIED_REPLAY_SCOPE`. Kết quả tương quan giữ EC.01 = 9, EC.02 = 22, EC.03-O = 6 ứng viên quan sát. EC.03, EC.04 và EC.05 vẫn BLOCKED.

## Bảo toàn dữ liệu

**`durable_state_preserved = true`.** SQLite logical dump, migration catalog, graph membership và properties, fingerprint, ACK, runtime policy và cả 13 module pin đều khớp trước và sau. SQLite `integrity_check` trả `ok`, không có lỗi khóa ngoại. Có 266 raw, 266 normalized, 267 receipt và 0 quarantine. Neo4j giữ 266 Event, 66 Entity, 437 relationship, 266 ACK và 0 pending. Catalog v2.1 giữ 15 constraint và 19 managed index ONLINE.

Không sửa 122 lỗi baseline. Không thay đổi database vận hành, schema, migration, container hoặc runtime policy. Không commit và không triển khai INT.09E.

[JSON kiểm chứng](fix08a_int09_code_quality_verification.json)
