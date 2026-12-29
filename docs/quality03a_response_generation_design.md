# QUALITY.03A — Response Generation Semantic Design

## Quyết định thiết kế

Giữ projection đã xác minh của Response Generation. Dùng deterministic response để trả lời trực tiếp về bản ghi, số đếm, scope và coverage. Chỉ cân nhắc synthesis khi người dùng yêu cầu giải thích ý nghĩa của nhiều bằng chứng, so sánh nguồn hoặc nêu giới hạn của một nhận định SOC. Các phép xác minh của Retrieval được chuyển sang câu trả lời cùng provenance, không chạy lại bằng model.

Candidate đã qua QUALITY.02D hiện là instruction mặc định trên nhánh `experiment/quality02b`. Instruction runtime khớp từng byte với file đã chốt, SHA-256 `789fef49850b0925762d714071522d50b670ffec527983e724ec0ac7f755beb8`. Schema giữ fingerprint `496e65134341768a291d7c69062cd71f5ae86ac9b722d5f2ace0c7c2af91ddb1`. Bản trước thay đổi lưu ở `data/quality03a-before/understanding.py`. Các trace và oracle QUALITY.02D giữ nguyên. Thay đổi runtime duy nhất là instruction QU, thêm 22 và xóa 29 dòng vật lý. Regression đạt 84 test, gồm SDK mock, Workspace, Graph Explorer và isolated Neo4j security. Số lượt gọi provider bằng 0. Thiết kế Response Generation dưới đây chưa được triển khai.

## Luồng hiện tại

1. Coordinator nhận question đã có trusted context, chạy QU và R1, rồi gom kết quả xác minh thành các `Branch(status, results, reason)`. Mỗi `Result` có operation, status, dữ liệu, authority và limitation. Coordinator gọi `generate(question, branches, authority)` với synthesis mặc định tắt.
2. `project()` duyệt Branch và Result. Evidence ngoài authority và kết quả denied/error/unsupported không được đưa thành facts. Output mang status, complete, operation, parameters và limitation. Redaction áp dụng lên projection. Citations được cấp theo slot của output, liên kết tới kiểu, định danh và provenance tương ứng.
3. Workspace dựng `objective_results`, `coverage`, evidence index, graph và stage trace. Mỗi citation công khai tham chiếu evidence bằng stage, kind và key. Mở archive vẫn dùng grant từ server riêng. Frontend hiển thị câu trả lời, bảng evidence và đường dẫn citation. Workspace hiện chọn câu trả lời từ lý do giới hạn, câu xác nhận rỗng hoặc chuỗi mặc định “Xem kết quả truy xuất bên dưới.” Các trường findings và assessments rỗng. `generation.llm_status` là `NOT_RUN`.

| Kiểu bằng chứng | Projection và cách đọc đúng |
| --- | --- |
| Event | Record ID, loại, nguồn, timestamp, projection fingerprint và các thuộc tính cho phép. Sắp xếp theo thời gian trong mỗi output toàn Event. Event ghi nhận một occurrence |
| Entity | Scoped entity ID, identity scope và witness events khi có. Cùng tên hoặc IP quan sát được có thể tạo nhiều identity |
| Relationship / path | Edge ID, role, Event/Entity endpoints và verified path evidence. Dạng vật lý giữ các cạnh. Filtered Traverse có thể trả Event items cùng seed/operation provenance thay vì edge rows |
| Canonical pair | Seed ID, match ID, rule/version, outcome, reason và citation cặp. Seed coverage phân biệt MATCHED, UNMATCHED và UNCHECKED. EC.03-O chỉ xác nhận ứng viên quan sát |
| Independent aggregate | Exact count, groups, exists và dấu hiệu groups truncated nếu có. Khi không đủ coverage, projector không phát exact count |
| Upstream aggregate | Distinct kind, upstream stage và exact count nếu tập đầy đủ. Tập partial chỉ có observed count. Exactness giới hạn ở tập upstream và authority |

Synthesis tùy chọn hiện có trong `generate(analyze=True, client=…)`. Nó lấy question, coverage rút gọn và các snippet có citation, rồi thêm lần lượt các snippet vừa ngân sách mặc định 12.000 byte. Trường `sampled` tách giới hạn ngữ cảnh khỏi giới hạn retrieval. Model trả danh sách observations. Validator kiểm JSON, shape, có citation và citation nằm trong sample. Lỗi provider hoặc output giữ projection và mã lỗi. Đường Workspace hiện không bật nhánh này, cũng chưa serialize observations vào câu trả lời.

## Đối chiếu evidence và câu trả lời

Audit đọc artifact QUALITY.02A–02D tại chỗ. Các ví dụ sau được so với facts và citation references có thật trong từng response. Citation chỉ có nghĩa trong chính response tương ứng. Không gọi LLM để viết ví dụ.

| Evidence đã đóng băng | Actual response và khoảng trống | Câu trả lời SOC đại diện |
| --- | --- | --- |
| U02/P1, ba Event alert | COMPLETE, câu mặc định dù ba alert đã có | “Có 3 cảnh báo khớp IP trong khoảng đã chọn [E1][E2][E3].” |
| QUALITY.02B grouped aggregate | Fact có alert 3, DNS 8, flow 7; câu mặc định | “Phạm vi đã chọn có 18 sự kiện thuộc ba nhóm đã truy vấn: 3 cảnh báo, 8 DNS và 7 flow [E1].” |
| U28/P1, ba scoped Account identities | COMPLETE, identities và witnesses có citation nhưng câu trả lời chưa nêu kết quả | “Tên tài khoản xuất hiện trong 3 phạm vi danh tính riêng [E1][E3][E5]. Log chưa xác nhận ba phạm vi thuộc cùng một người.” |
| H02 targeted và path oracle | Ba cạnh alert vẫn là physical path; bước tiếp trả năm flow theo Entity seed. Reader trực tiếp QUALITY.02A từng khớp 7 edge pairs ở phép thử hai hop riêng | “Ba cảnh báo cùng liên kết qua SOURCE_IP với một scoped IP identity [E6][E9][E12][E19]. Mở rộng từ danh tính đó tìm thấy 5 flow [E13][E14][E15][E16][E17]. Đây là liên kết vật lý qua danh tính quan sát được.” |
| U15/P1 cross-source | Hai identity riêng cùng giá trị IP; typed expansion trả 3 alert và 41 HTTP theo source. COMPLETE chỉ phản ánh retrieval | “Nguồn cảnh báo có 3 sự kiện [E5][E6][E7] và nguồn web có 41 HTTP trong tập hiển thị. Hai nguồn ghi nhận cùng giá trị IP ở hai scoped identity [E1][E3]. Chưa có bằng chứng ràng buộc từng HTTP với từng cảnh báo.” Trỏ người đọc đến nhóm HTTP của stage 4.2, có citations E13–E53 |
| H01 targeted, cặp EC.03-O | 3 canonical pairs, Inspect đủ 3 Audit endpoint và exact distinct pair count 3. Câu mặc định | “Tìm được đúng 3 cặp SSH–Audit có thể liên quan trong tập đã kiểm tra [E16]. Các cặp khớp host scope, tên quan sát, PID, IP và cửa sổ của rule [E5][E8][E11]. Đây là ứng viên quan sát, chưa xác minh cùng phiên đăng nhập.” |
| QUALITY.02B pagination | PARTIAL, câu chỉ hiển thị PAGE_COVERAGE. Evidence có trang 50 hàng và aggregate độc lập exact 72 | “Có 72 HTTP khớp điều kiện [E51]. Trang hiện hiển thị 50 bản ghi, còn 22 bản ghi chưa được liệt kê.” Con số 22 chỉ dùng khi xác nhận trang đầu và cùng filter với aggregate |

Với upstream partial chỉ có observed count, mẫu câu phù hợp là “Đã quan sát được N mục riêng biệt trong phần đã kiểm tra. Tổng đầy đủ chưa xác định.” Ngay cả observed count bằng 0 cũng chưa chứng minh tập rỗng. Chỉ dùng câu “không có kết quả phù hợp” cho tập exact trong scope và điều kiện đang áp dụng.

## Giới hạn đã kiểm chứng

- Các case COMPLETE trong bảng đều có thể có evidence đúng nhưng chỉ nhận câu mặc định. Với U15, H01 và H02, bảng không tự nói rõ giới hạn của suy luận cross-source, canonical hay multi-hop.
- Artifact pagination xác nhận status PARTIAL và count exact 72 có thể cùng tồn tại ở hai branch. Tổng count không phải coverage của trang. Serializer giữ groups trong aggregate fact nhưng đặt `coverage.groups=[]` và `coverage.exists=None`. Phần thống kê riêng của giao diện dựa vào coverage groups vì vậy không có dữ liệu cho fixture group này, dù bảng fact còn nhóm.
- Dùng scripted provider với exact count 18 từ fixture đã xác minh, optional synthesis chấp nhận câu sai “Exact count is 19 [E1].” vì E1 tồn tại trong sample. Đây là giới hạn của kiểm tra grounding hiện tại, không phải lỗi đếm của Retrieval hoặc kết quả live synthesis. Kiểm mã citation chưa xác minh citation hỗ trợ nội dung câu.
- Source của optional synthesis chỉ đưa status, complete, operation, parameters và reason vào coverage rút gọn. Nó không đưa per-seed coverage vào phần đó, và có thể cắt snippet do ngân sách. Dữ liệu bị cắt không được diễn giải thành không có match. Hình dạng snippet hiện có còn chứa chi tiết lồng nhau không phải lúc nào cũng cần cho câu hỏi.

## Phân bổ trách nhiệm và thiết kế tối thiểu

| Trách nhiệm | Nơi xử lý |
| --- | --- |
| Đọc, lọc, xác minh ID, scope, edge, canonical rule và đếm | Retrieval. Giữ các giá trị và coverage đã xác minh |
| Sắp xếp, nhóm facts theo nguồn/scope, gắn citation, giải thích exact/observed, báo thiếu trang, từ chối hoặc hỏi lại | Response deterministic. Tái sử dụng projection và refs, không gọi graph thêm |
| Trả lời lookup và thống kê, nêu mẫu câu an toàn với một cặp hoặc đường dẫn | Deterministic. Câu đầu trả lời yêu cầu, evidence table cung cấp chi tiết |
| Giải thích nhiều bằng chứng, đối chiếu nguồn hoặc nhận định SOC có điều kiện | Optional synthesis trên phần evidence đã chọn. Giữ câu trả lời deterministic khi không cần synthesis hoặc khi generation bị lỗi |
| Xác định độ chắc chắn, quyền xem, số liệu và phạm vi của kết luận | Coverage và provenance do code cung cấp. Model có thể diễn đạt giới hạn nhưng không tự nâng observation thành assessment chắc chắn |

### Đầu ra deterministic đầu tiên

Thêm câu trả lời ngắn cho sáu nhóm evidence vào điểm hiện đang chọn `answer` trong serializer. Dùng count hoặc exists authoritative từ output; số hàng của trang phải được biểu thị là số mục hiển thị. Dùng scope labels đã được cấp khi cần phân biệt identity và nguồn. Giữ bảng, trace, citation refs và archive grants hiện có. Nếu nhiều branch có kết quả độc lập, chỉ tóm tắt điều đã xác minh trong từng branch và chỉ rõ branch còn thiếu.

### Synthesis có điều kiện

Chỉ thử synthesis đối với intent cần giải thích hoặc phân tích. Payload tối thiểu gồm câu hỏi, cửa sổ và nhãn nguồn/scope cần thiết, facts có citation, status/coverage cho từng branch và seed, cùng sampled flag. Event chỉ gửi trường liên quan đến intent. Path giữ role và endpoints cần đối chiếu. Pair giữ rule, version, outcome, lý do và hai endpoints. Aggregate gửi exact/observed rõ ràng, kèm provenance của upstream. Không cần gửi canonical ID thô, fingerprint, archive grant hoặc payload gốc nếu citation token đã đủ để tra cứu trong responder.

Tách trong câu trả lời **observation** được log ghi nhận, **correlation** đủ điều kiện rule và **assessment** có mức độ dè dặt cùng bằng chứng còn thiếu. Giữ count, số liệu coverage và trạng thái xác minh trong text do code tạo. Model chỉ diễn giải phần cần tổng hợp và trỏ citation đã cung cấp. Kiểm máy tối thiểu gồm shape, citation tồn tại, kiểu evidence phù hợp với claim và điều kiện coverage cho kết luận phủ định. Semantic support vẫn cần adjudication trên frozen evidence trước khi cân nhắc bật mặc định. Nếu không qua validation, giữ deterministic answer và chỉ báo lỗi phù hợp.

## Chi phí triển khai ước lượng

| Phần | Độ phức tạp | Kiểm chứng cần có |
| --- | --- | --- |
| Câu trả lời deterministic, hiển thị count và coverage nhất quán | Thấp đến vừa. Chỉnh serializer và regression theo Evidence fixtures | Lookup rỗng/partial, exact và observed count, group/exists, citations, archive và Graph Explorer |
| Thử synthesis có điều kiện trên frozen evidence | Vừa. Dùng lại client, projection và validation hiện có; chọn payload và bảo toàn deterministic fallback | Semantic citation support, số liệu sai, overclaim EC.03-O, nhiều scope/source, context sampling, provider fallback và cost |
| Framework phân tích riêng | Ngoài phạm vi đề xuất hiện tại | Chưa có bằng chứng cần thêm |

Các mức trên là ước lượng về phạm vi thay đổi, không phải LOC đã triển khai. Không thay đổi ingestion, graph retrieval, authority, schema KG hay Response Generation trong QUALITY.03A.
