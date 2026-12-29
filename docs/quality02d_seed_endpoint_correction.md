# QUALITY.02D — Seed endpoint semantic correction

## Nguyên nhân và contract

Trong raw live trace có 18 section báo selector không khớp output upstream. **13 lỗi trực tiếp** dùng selector sai với kiểu output mà operation được trỏ tới có thể trả. **5 lỗi cascade** dùng selector phù hợp với kiểu output dự kiến nhưng operation upstream đã thất bại, nên dispatcher không có output có kiểu để chọn. Ngoài 18 section đó còn 4 `INCOMPLETE_DEPENDENCY` và 1 `NO_SEEDS`. `NO_SEEDS` ở U26/P0 đến từ EntitySearch rỗng trong host scope.

Trước sửa, JSON Schema chỉ liệt kê bốn giá trị `endpoint`. Tên trường không cho biết selector trỏ vào output hiện tại hay output của `seed`. Giữ tên `endpoint` vì trường này xuất hiện trong public Workspace operation trace và các replay đã lưu. Sau sửa, schema description nói rõ selector chỉ chọn từ output của operation trước đó được tham chiếu bởi `seed`. Dispatcher và validation giữ nguyên, kể cả từ chối selector không tương thích và vocabulary enum đã sửa.

Candidate xuất phát từ P1 Final và thêm hai ví dụ tổng quát. Quy tắc mới trình bày theo kiểu output của upstream. Search, EntitySearch và Traverse có event/status/time filter trả direct items, phải bỏ selector. Physical Traverse dùng `path_event` hoặc `path_entity`. Correlate dùng `correlation_seed` hoặc `correlation_match`. Upstream Aggregate dùng cả tập, không nhận selector. Inspect và Aggregate là terminal.

## Corrected sequences và đối chứng

| Case | Sửa trên bản sao raw operation | Kết quả so với oracle |
| --- | --- | --- |
| U26 × 2 | Search SSH theo account quan sát → Correlate(ssh_audit, seed 0, không selector). Với P0, thay bước tìm scoped Account rỗng bằng Search theo observation như P1 | 3 cặp SSH–Audit khớp ID, đều là observation candidates |
| H01 × 2 | Search SSH → Correlate(ssh_audit, seed 0, không selector) → Inspect(seed 1, correlation_match) và Aggregate(seed 1, distinct pair) | 3 cặp đúng ID, Inspect đúng 3 Audit endpoint IDs, exact distinct pair count bằng 3 |
| H02 × 2 | Search alert → Traverse(seed 0, source_ip, không selector) → Traverse(seed 1, path_entity, source_ip, event flow) và Aggregate(seed 1, distinct entity) | Đúng 3 alert edge IDs và 1 scoped IP identity, đúng 5 Flow IDs từ typed source-IP expansion, exact distinct Entity count bằng 1. Không dùng canonical correlation |

Đủ sáu replay scripted. Snapshot và trusted context khớp với bản đăng ký, raw trace live giữ nguyên byte. Các replay xác nhận chuỗi sửa thực thi được. Chúng chưa xác nhận LLM sẽ chọn selector đúng nhờ candidate mới.

## Fingerprint và thay đổi

| Đối tượng | SHA-256 |
| --- | --- |
| Candidate đã render với vocabulary hiện hành | `789fef49850b0925762d714071522d50b670ffec527983e724ec0ac7f755beb8` |
| Schema JSON UTF-8 compact, sort keys | `496e65134341768a291d7c69062cd71f5ae86ac9b722d5f2ace0c7c2af91ddb1` |
| Raw panel trace gốc | `13493846b0a4bd45c87a21ce8863727f35b0be7f6ec270dceb12494f1180f870` |

Runtime diff tăng **4 LOC** trong một file để bổ sung schema description. Regression đạt **84 test**, gồm kiểm thử schema và SDK mock, Workspace, coordinator, Graph Explorer và isolated Neo4j security. Production instruction, inference settings, authority, provenance và KG schema giữ nguyên. **0 provider calls**.

Tái lập với `backend/.venv-deepseek/Scripts/python.exe scripts/quality02d_seed_endpoint_replay.py`. Candidate template ở [quality02d_seed_endpoint_candidate.txt](../scripts/quality02d_seed_endpoint_candidate.txt). Artifact cục bộ `data/quality02d-seed-endpoint-replay.json` giữ phân loại từng lỗi, các corrected sequences, bằng chứng, citations và oracle checks.
