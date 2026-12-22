# INT.10E-FIX.A — Semantic Evidence Context & Response Prompt

## Nguyên nhân và thay đổi

`EvidenceBundle` đã chứa các thuộc tính đã kiểm chứng của Event, Entity, Relationship, Observation và Correlation. `EvidenceAssembler` chuyển các hàng theo loại sang `InvestigationEvidenceSet`. `ObjectiveResult` trỏ tới các hàng của từng mục tiêu, còn `ReasoningResult` mang trạng thái tổng thể, các stage truy xuất và assessment. Bản chiếu cũ bỏ nhiều trường nghiệp vụ có sẵn, chẳng hạn HTTP method, severity, cổng mạng và phương thức xác thực. Mỗi objective có trạng thái và citation nhưng thiếu số hàng đã truy xuất so với số hàng thực sự được gửi. Prompt cũ cũng hạn chế liệt kê Event ngay cả khi tập kết quả nhỏ.

| File | Thay đổi |
| --- | --- |
| `backend/src/soc_graphrag/modules/response_generation/context_builder.py` | Chiếu các trường nghiệp vụ theo loại Event của KG v2.1. Giữ tham chiếu Entity theo ID đã gắn scope, ưu tiên đầu mút khi có Relationship hoặc Correlation, và giữ số đếm, trạng thái, tiêu chí đã kiểm soát và citation theo objective. |
| `backend/src/soc_graphrag/modules/response_generation/prompts.py` | QUERY hướng dẫn trả lời theo cả tám loại output. INVESTIGATION trình bày các assessment và thiếu hụt bằng chứng do INT.10D cung cấp. |
| `backend/tests/test_int10e_response_generation.py` | Bổ sung chín ca cho payload, câu trả lời cụ thể bằng mock, scope, đường dẫn citation, giới hạn byte và bảo vệ trường mới. |

## So sánh payload trên cùng bằng chứng

Đối chiếu với bản chiếu trước sửa, dùng cùng kết quả truy xuất tổng hợp. Các trường ví dụ là dữ liệu fixture.

| Bằng chứng | Trước | Sau |
| --- | --- | --- |
| HTTP Request | `event_type=http_request`, `class_uid=4002`, `activity_id=2`, `record_time_ms=1642700001000`, `response_code=404` | Giữ các trường trên, thêm `http_method=GET`. Khoảng 4.123 byte cho request QUERY của fixture này gồm prompt, JSON và schema. |
| Alert và Flow | Alert có analytic UID dạng số. Flow có loại và thời điểm nếu có. | Alert thêm severity và loại analytic. Flow thêm protocol, cổng, hướng và khoảng thời gian nếu có. Tiêu đề và tên chữ ký dạng văn bản được giữ tại Backend. |
| DNS và xác thực | Chủ yếu giữ loại, activity ID, thời điểm và status ID nếu có. | DNS giữ query type, response code và nhãn tên miền theo sensor đã xác minh. OpenSSH giữ phương thức xác thực thuộc tập cho phép. Các loại Audit giữ hoạt động, trạng thái và thời điểm sẵn có. |
| Entity, Relationship và Observation | Entity có loại. Relationship và Observation có role. | Entity có nhãn như `IP_01`. Role có thể trỏ tới citation của Event hoặc Entity có mặt, và Observation đã phân giải có thể mang nhãn tương ứng. Hai Entity có cùng giá trị quan sát nhưng khác scope vẫn tách riêng. |
| Tương quan Alert–Flow | Rule, outcome và đầu mút nếu các Event đã lọt vào context. | Ưu tiên đưa vào hai đầu mút được Backend tham chiếu. Khi lý do do Backend cung cấp khớp bộ giá trị đã duyệt, gửi mã căn cứ về sensor, flow ID, protocol, bộ endpoint hai chiều và khoảng thời gian. |
| Objective | Loại output, trạng thái truy xuất, số đếm nếu xác minh được và citation còn lại. | Thêm `retrieved_evidence` và `cloud_evidence` theo loại bằng chứng, cùng số nhóm đã truy xuất khi có. `exact_count` và số đếm từng nhóm vẫn là kết quả aggregation của Backend. |

## Prompt cuối cùng

Prompt thực tế nằm tại [`system_prompt(mode)`](../backend/src/soc_graphrag/modules/response_generation/prompts.py#L49). QUERY yêu cầu trả lời thẳng theo output, trình bày từng mục cho tập nhỏ và nêu phạm vi mẫu khi rút gọn tập lớn. INVESTIGATION giải thích hoạt động, giả thuyết và phần còn thiếu dựa trên assessment sẵn có. Hai mode dùng cùng Structured Output và yêu cầu citation bám bằng chứng, giữ số đếm chính thức và trả lời bằng ngôn ngữ người dùng.

Có thể in nguyên văn hai prompt mà không cần cấu hình provider:

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
& $py -B -c "from soc_graphrag.modules.response_generation.prompts import system_prompt; from soc_graphrag.modules.query_understanding.models import Mode; print(system_prompt(Mode.QUERY)); print(); print(system_prompt(Mode.INVESTIGATION))"
```

## Kiểm chứng

- **98 test PASS** cho INT.10E, INT.10F và GraphRAG Workspace INT.11G. Các kiểm tra bao gồm kết quả rỗng, kết quả chưa đầy đủ, citation thiếu, nhóm bị cắt bởi ngân sách và dữ liệu dạng secret ở các trường mới. Ruff, Ruff format cho file sửa và `git diff --check` đạt.
- Kiểm chứng sáu câu yêu cầu bằng fixture và provider mock. Đối chiếu fact có thật trong payload trước khi chấp nhận nội dung mock, gồm số cảnh báo, chữ ký và severity, cặp Alert–Flow, nhãn IP, GET/404 và phương thức xác thực trong điều tra tài khoản.
- **5/5 ca verifier INT.10F trên Development PASS** với SQLite và Neo4j thật, provider mock. Kết quả đối chiếu gồm 6 cảnh báo trong phạm vi, 72 HTTP Event, 6 cặp Alert–Flow ở QUERY, 3 cặp trong điều tra dò quét và 9 Event truy xuất khi điều tra tài khoản với 3 SSH seed. Verifier xác nhận trạng thái dữ liệu được bảo toàn.
- **Gemini thật chưa chạy.** Cấu hình hiện tại chưa có API key và Cloud Approval đang tắt. Các câu trả lời mock chứng minh mức chi tiết payload có thể hỗ trợ. Chất lượng văn bản do Gemini tạo vẫn cần kiểm chứng live.

## Giới hạn Cloud và phạm vi

Alias tồn tại trong một lượt xử lý. Giá trị định danh gốc trong bằng chứng, bảng ánh xạ alias, payload raw/normalized, path HTTP và văn bản tự do của Event được giữ tại Backend. Câu hỏi người dùng vẫn tuân theo Cloud Approval và bộ lọc mẫu hiện có. Các IP hoặc tài khoản do người dùng tự nhập trong câu hỏi được duyệt vẫn có thể xuất hiện trong phần câu hỏi. Danh sách HTTP có chi tiết cục bộ tiếp tục dùng trình bày đã có. Khi cần xem giá trị định danh thật, citation dẫn về bằng chứng tại Backend.

Giữ ngân sách hiện có, mặc định 24.000 byte và 48 hàng bằng chứng. Khi context bị giới hạn, một đầu liên kết có thể bị lược bỏ và số đếm Cloud phản ánh số hàng thật sự đi kèm objective. `retrieved_evidence` là số hàng phân biệt trong kết quả objective, còn `exact_count` chỉ đến từ aggregation đã xác minh. Thay đổi không yêu cầu cập nhật schema, Validator, ResponseService, HTTP renderer, Retrieval hoặc INT.10D.

Kiểm chứng offline từ thư mục project:

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
& $py -B -m pytest backend/tests/test_int10e_response_generation.py backend/tests/test_int10f_fix01.py backend/tests/test_int10f_fix02.py backend/tests/test_int10f_graphrag_integration.py backend/tests/test_int11g_graphrag_workspace.py -q
```

Khi người vận hành đã cấu hình key và phê duyệt bộ fixture tổng hợp, có thể kiểm chứng provider bằng `& $py -B scripts/verify-int10e-response-generation.py --live`. Đọc lại phần trả lời và đối chiếu từng citation trước khi nghiệm thu chất lượng ngữ nghĩa.
