# QUALITY.02D — Final targeted live validation

**3/3 case đạt theo oracle đã đăng ký.** Đề xuất dùng candidate làm instruction mặc định trên nhánh thử nghiệm. Lượt này giữ nguyên instruction đang dùng trong runtime. Ba ca đã biết kiểm tra đúng lỗi tham chiếu upstream, nên kết quả chưa đo khả năng tổng quát hóa hoặc chất lượng production.

## Điều kiện

Harness xác minh SHA-256 của candidate UTF-8 `789fef49850b0925762d714071522d50b670ffec527983e724ec0ac7f755beb8` và JSON Schema canonical `496e65134341768a291d7c69062cd71f5ae86ac9b722d5f2ace0c7c2af91ddb1`. Câu hỏi, oracle và context khớp bản đăng ký. Fingerprint snapshot và trusted context khớp trước/sau. Oracle không nằm trong provider payload.

DeepSeek Flash, reasoning high, output budget 8.192, provider timeout hiệu lực 90 giây và reader budget 120 giây. Initial-only, synthesis tắt. Đúng ba lượt gọi theo thứ tự U26, H01, H02, không retry. Không có provider error, timeout, incomplete hoặc dependency error.

## Operations thực tế và oracle

Các seed dưới đây là ordinal bắt đầu từ 0, giống raw output. Tên tài khoản và bounds số có trong raw trace cục bộ.

| Case | Actual operations theo thứ tự | Kết quả |
| --- | --- | --- |
| U26 | Search(SSH accepted, observed account, status=1) → Correlate(seed=0, ssh_audit) → Inspect(seed=1, correlation_match) | Search trả đúng ba SSH seed IDs. Ba cặp EC.03-O khớp oracle và Inspect đọc Audit match. Các cặp là observation candidate |
| H01 | Search(SSH accepted, status=1) → Correlate(seed=0, ssh_audit) → Inspect(seed=1, correlation_match) → Aggregate(seed=1, distinct=pair) | Đúng ba cặp, đúng ba Audit match endpoint IDs và exact distinct pair count bằng 3 |
| H02 | Search(alert, trusted absolute bounds) → Traverse(seed=0, source_ip) → Traverse(seed=1, path_entity, source_ip, event=flow) → Aggregate(seed=1, distinct=entity) | Đúng ba alert SOURCE_IP path edges, một scoped IP identity, năm Flow IDs qua traversal cùng identity và exact distinct Entity count bằng 1. Đây là chứng cứ quan hệ vật lý |

## Telemetry

| Case | Input / cached | Output / reasoning | Provider / request latency | Reader calls | Chi phí ước tính USD |
| --- | ---: | ---: | ---: | ---: | ---: |
| U26 | 2.215 / 256 | 1.592 / 1.531 | 13,844 / 14,250 s | 7 | 0,001250–0,002500 |
| H01 | 2.216 / 1.792 | 835 / 711 | 3,562 / 3,891 s | 7 | 0,000570–0,001140 |
| H02 | 2.448 / 1.792 | 1.043 / 893 | 5,297 / 5,531 s | 5 | 0,000730–0,001459 |
| Tổng | 6.879 / 3.840 | 3.470 / 3.135 | 22,703 / 23,672 s | 19 | 0,002549–0,005099 |

Reasoning tokens đã nằm trong output tokens. Latency không gồm thời gian nghỉ giữa các lượt. Chi phí dùng khoảng đơn giá của harness, chưa đối chiếu hóa đơn.

Raw operation sequences và telemetry nằm ở `data/quality02d-targeted-attempts.jsonl`. Kết quả đối chiếu từng tiêu chí và dependency diagnostics nằm ở `data/quality02d-targeted-comparison.json`. Runtime LOC diff bằng 0.
