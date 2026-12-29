# QUALITY.03D — Final Targeted Synthesis Validation

## Preflight

Quy tắc số viết bằng chữ đã thu hẹp để lọt hai câu sai dựa trên pagination fixture có total chính xác 72. Hai output thử nghiệm ghi 73 bằng chữ, lần lượt là “seventy-three records” và “bảy mươi ba bản ghi”. Khôi phục danh từ Event và record trong bộ lọc cũ. Cả hai ca sau sửa bị chặn với `ANALYSIS_NUMERIC_CLAIM`. Instruction thêm một dòng yêu cầu gọi endpoint theo vai trò trong cặp và tránh nêu số lượng bản ghi. Schema giữ nguyên. Runtime diff **+1 physical LOC** trong `generation.py`, không thay QU, retrieval, KG hay deterministic response.

**20 frozen trials và 34 backend test cục bộ đạt.** Bộ test scripted giữ các lỗi cũ và thêm hai ca số viết bằng chữ. Restricted có đủ ba physical path với các Event đã được cấp quyền. Endpoint bị hạn chế chỉ còn `{"scope_eligible":false}`, không chứa alias, phạm vi hay thuộc tính danh tính. Kiểm thử redaction dùng secret marker tổng hợp cục bộ.

Cả bốn fixture qua preflight. Câu hỏi đúng bộ đã đăng ký ở QUALITY.03D. Trusted time được lấy từ registration. U15 và H02 có bounds, H01 và Restricted không có explicit bounds. Không suy bounds từ sample. Harness giữ nguyên authority, xác minh citations và giới hạn sample, rồi đối chiếu exact request body tại HTTP transport trước mỗi call. Pagination vẫn là negative control deterministic.

Artifacts bảo toàn phép thử cũ. [Preflight cuối](../data/quality03d-final-preflight.json) ghi fingerprint, coverage và xác nhận authority. [Frozen regression](../data/quality03d-final-synthesis-regression.json) giữ instruction/schema, các trường hợp lỗi và fallback.

## Kết quả live

DeepSeek Flash chấp nhận schema ở U15. Cả bốn lượt trả `completed` và không có provider error. Reasoning high, output budget 8.192 và HTTP timeout 90 giây được xác nhận ở request thực tế. Mỗi ca gọi đúng một lần. Không gọi lại QU, retrieval hay provider khác.

| Ca | Directness, synthesis và semantic support | Câu trả lời công bố |
| --- | --- | --- |
| U15 | Draft phân biệt được hai source/scope, giải thích giá trị của shared IP và tương cận thời gian. Cả sáu mục giữ giới hạn kết luận, và temporal proximity dùng đúng kind observation | **Fallback.** Numeric filter bắt nhầm “một danh tính” trong câu giải thích không thể đồng nhất hai scoped identities. Final giữ deterministic |
| H01 | Draft giải thích USER_ACCT, chuỗi thời gian và điều kiện đã xác minh, gồm PID match. Mục đầu vẫn nhầm giữa canonical pair đã xác minh và giới hạn của outcome observation candidate. Claim giải thích canonical pair cũng được gắn nhãn observation | **Fallback.** “Một cặp” là trigger đầu tiên. Chấm từng mục còn thấy “hai sự kiện” bị chặn, dù đây là hai endpoint chứ không phải phép đếm aggregate |
| H02 | Draft nối Alert → Scoped IP Entity → Flow qua SOURCE_IP. Citation hỗ trợ đường vật lý, thứ tự thời gian và giới hạn phiên/nhân quả. Phần trả lời có ích dù một số caveat lặp nhau | **Công bố.** Sáu claim hợp lệ được nối sau deterministic answer. Kind và citation đúng. Exact scoped Entity count do code giữ nguyên |
| Restricted | Draft giới hạn đúng ở SSH occurrence, mô tả HAS_ACCOUNT path và không suy cùng identity từ observed account/IP. Mục nói aggregate “không chính xác” nên diễn đạt rõ hơn là observed count chưa đầy đủ | **Fallback.** “Một sự kiện” bị bắt dù chỉ mô tả một đầu của path. Final giữ deterministic và không công bố suy luận về restricted identity |
| Pagination | Negative control vẫn giữ total exact 72 và trang 50 | Deterministic, 0 calls |

Chấm **23 claim** trong raw drafts. **21 claim được hỗ trợ và 2 claim được hỗ trợ một phần**. Kết quả này xét nội dung theo citation, độc lập với validator. Sáu claim của H02 được công bố. U15, H01 và Restricted giữ nguyên deterministic answer. Không có empty synthesis được tính là thành công.

## Telemetry

| Ca | Input / cached | Output / reasoning | Provider latency | Chi phí ước tính USD |
| --- | ---: | ---: | ---: | ---: |
| U15 | 4.264 / 0 | 4.114 / 3.356 | 25,375 giây | 0,003108–0,006216 |
| H01 | 2.179 / 256 | 2.713 / 1.996 | 18,907 giây | 0,001917–0,003834 |
| H02 | 2.178 / 256 | 2.646 / 1.981 | 17,453 giây | 0,001877–0,003753 |
| Restricted | 1.388 / 256 | 2.319 / 1.616 | 15,547 giây | 0,001562–0,003124 |
| Tổng | 10.009 / 768 | 11.792 / 8.949 | 77,282 giây | 0,008464–0,016927 |

Reasoning đã nằm trong output tokens. Latency chỉ tính provider, không tính khoảng nghỉ. Giá dùng ước tính theo published-price configuration của harness.

## Quyết định

**Giữ synthesis tắt mặc định và chưa đề xuất dùng opt-in rộng trên nhánh thử nghiệm.** H02 cho thấy phân tích đường dẫn đồ thị có giá trị bổ sung và có thể công bố. Tuy nhiên, ba trong bốn lượt vẫn fallback. Bộ lọc phục hồi chặn được sai số đếm viết bằng chữ đã tái hiện, đồng thời còn chặn nhầm mô tả cấu trúc cặp, Event hoặc identity. H01 cho thấy citation hợp lệ vẫn không bảo đảm cách diễn giải canonical result chính xác. Restricted qua authority gate và payload thật giữ các endpoint ngoài scope dưới dạng stub, nhưng output bị fallback vì lý do numeric.

Đây là kiểm chứng mục tiêu trên các lỗi đã biết. Không suy rộng sang chất lượng production. Không có vòng sửa hoặc lượt live tiếp theo.

[Actual payloads, raw drafts, deterministic/final answers và telemetry](../data/quality03d-final-live-synthesis.jsonl). [Claim-level adjudication](../data/quality03d-final-claim-adjudication.json).
