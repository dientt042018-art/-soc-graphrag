# INT.10D – Điều tra theo giả thuyết có giới hạn

`InvestigationOrchestrator(understand, evidence, catalog=..., budget=...).run(request)` nhận `QueryRequest`, gọi adapter INT.10A được inject và trả `ReasoningResult`. QUERY chuyển kết quả INT.10A qua INT.10B/C. INVESTIGATION dùng subject đã grounded để chọn PB.01 (IP) hoặc PB.02 (tài khoản), thêm objective điều tra có thể thực thi, chọn giả thuyết từ yêu cầu và dấu hiệu, rồi đánh giá bằng Python. Khi subject hoặc phạm vi của các objective không xác định được duy nhất, giữ luồng truy xuất gốc và trả chẩn đoán. Một lượt khảo sát có thể hoàn tất với danh sách giả thuyết rỗng.

## Các thành phần

| Thành phần | Trách nhiệm |
| --- | --- |
| Playbook Markdown và JSON catalog | Hướng dẫn nghiệp vụ, nhiệm vụ khảo sát, điều kiện kích hoạt, tham số P0 và giới hạn diễn giải. |
| Selector | Dùng literal đã qua grounding và dấu hiệu từ INT.10C. Yêu cầu cụ thể dùng tập từ khóa có biên từ trong catalog. |
| Objective Builder | Giữ subject, source, scope và thời gian. Loại trùng, dựng dependency và kiểm tra lại capability. Điều tra bổ sung EC.01 tìm lại seed bằng objective và dùng binding. |
| Evaluator | Kiểm tra signature, loại event, điều kiện nhóm, thứ tự thời gian và tính độc lập của bằng chứng. |
| Orchestrator | Giới hạn hai stage, tối đa tám objective mỗi plan và 100 tool call cho toàn yêu cầu. Gắn stage vào mỗi citation, phát hiện mâu thuẫn khi cùng khóa bằng chứng xuất hiện ở hai stage. |

Builder gọi `validate_investigation_objectives` của INT.10A. Điểm vào này áp dụng production validator trên chính `QueryRequest` rồi mới tạo đầu vào đã kiểm tra cho planner. INT.10B và INT.10C vẫn thực thi phần lập kế hoạch, scope và provenance. Các operation và model serialize của INT.10A–C giữ nguyên. Builder thêm nhiệm vụ `EVENTS` hoặc `CORRELATIONS`. Các output đã được INT.10A xác định vẫn đi theo plan gốc.

## Quy tắc kết luận

- H01 dùng Alert có signature trong catalog và cặp EC.01 đã xác minh cho chính seed đó. Alert có dấu hiệu nhưng thiếu cặp cho kết quả hỗ trợ một phần.
- H02 yêu cầu đường dẫn khác nhau, HTTP 404, cùng IP nguồn, nguồn dữ liệu và host scope đã xác minh. H03 yêu cầu lần xác thực thất bại độc lập, cùng tài khoản, identity scope, host scope, nguồn và dịch vụ. Cả hai dùng ngưỡng và cửa sổ trong catalog.
- H04 cần một chuỗi đủ ngưỡng H03 và authentication thành công xảy ra sau lần thất bại cuối của chuỗi. Giữ nguyên partition danh tính và kiểm tra cửa sổ bổ sung. Các sự kiện chỉ có thời gian suy đoán hoặc không có thời gian đã báo cáo không dùng để xác lập thứ tự.
- `NOT_OBSERVED` chỉ dùng khi phạm vi yêu cầu được truy xuất đầy đủ và đủ trường để kiểm tra. `PARTIALLY_SUPPORTED` ghi nhận dấu hiệu đã thấy nhưng chưa đủ điều kiện. `INSUFFICIENT_EVIDENCE` ghi nhận thiếu căn cứ đánh giá. `SUPPORTED` là ngưỡng của giả thuyết, việc xác nhận sự cố cần bằng chứng khác.

Mỗi assessment giữ điều kiện, coverage, bằng chứng thiếu, giới hạn và `StageEvidenceRef(stage, kind, key)`. Ref trỏ vào `stages[n].execution.evidence_set` theo số stage, giữ nguyên các pin provenance của INT.10C. Hai stage có thể diễn ra trên các snapshot khác nhau. Nếu fingerprint hoặc nội dung của một ref thay đổi giữa hai stage, kết quả bị đánh dấu FAILED và assessment bị loại.

## Kiểm chứng trên PowerShell

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
& $py -B scripts/verify-int10d-evidence-reasoning.py
& $py -B scripts/verify-int10d-evidence-reasoning.py --runtime `
  --expect-database .\data\metadata\soc-graphrag.sqlite3 `
  --baseline .\docs\kg_int01d_final_graph.json `
  --replay-plan .\resources\source_registry\development-ds02-scopes.json `
  --replay-dataset 'D:\SOC-Datasets\russellmitchell_development'
```

Lượt runtime đưa fixture interpretation qua INT.10A và chạy planner, executor, evaluator với SQLite và Neo4j Development. UC.01 chạy hai lượt với quyền sensor và host tường minh cho phần mạng và web. Những lượt này không hợp nhất danh tính. UC.02 dùng host scope của máy chủ đã chọn. Verifier đối chiếu trạng thái trước và sau và xác minh các citation có thể phân giải.
