# SIMP.06 — Response Quality & Deterministic Evidence Projection

Baseline là nhánh `simp04/control` tại `9d7ff71`. Không merge structured-tools hoặc investigation ablation. Các request live dùng cùng fixture Workspace SIMP.01B, cùng Neo4j target và Gemini `gemini-3.5-flash-lite`.

## Lỗi đã xác minh và thay đổi

| Quan sát từ SIMP.01B–05 | Backend và Workspace sau thay đổi |
|---|---|
| U05 có đủ 41 HTTP event nhưng prose kết thúc trước bản ghi cuối. Context cũ chỉ giữ tối đa 40 mục dùng chung cho toàn bộ objective. | `collect` chiếu toàn bộ evidence thuộc objective vào `objective_results`; chỉ context Gemini giữ giới hạn số mục và byte. `objective_refs` sắp bản ghi theo epoch thực tế và dùng ID để phân xử các mốc trùng. ResponsePanel hiển thị bảng theo mục tiêu, dùng thời gian ISO UTC từ backend. |
| U06/U19/U20 có canonical evidence nhưng prose có thể liệt kê hai nhóm sự kiện riêng rẽ, bỏ cặp hoặc suy diễn cùng phiên. | Mỗi cặp giữ rule, version, outcome, lý do, seed ID, match ID và citation. Mỗi seed giữ MATCHED, UNMATCHED hoặc UNCHECKED cùng cờ hoàn tất do executor xác lập. |
| U28/U40 bị gộp theo nhãn tài khoản. U35/U38 có thời điểm hoặc subtype bị diễn đạt sai. U44 từng được gán IP cho bản ghi thiếu IP. | Projection giữ entity ID, identity scope, event ID, subtype, status, source và mốc UTC, kèm `time_kind` của KG. Trường log thiếu vẫn thiếu. Quan sát và quan hệ giữ entity ID và scope thay vì chỉ có nhãn. |
| U30 từng đếm 112 bản ghi theo bộ lọc rộng và diễn đạt như 7 bản ghi kiểm tra tài khoản thành công. | Criteria đến từ thao tác đã lập kế hoạch và scope quan sát được thực thi. COUNT loại EVENT không nhóm, EXISTS có kết quả xác minh, hoặc kết quả rỗng đã xác minh trong Query đơn mục tiêu có thể dùng đáp án deterministic. Câu đếm chỉ nói số kết quả theo bộ lọc thực tế. UI hiển thị tiêu chí ứng với số. |
| Sau lỗi provider, Query chỉ có thông báo chung và Investigation chỉ xuất tối đa mười dòng JSON. | Dùng chung một nhánh tóm tắt dữ kiện cho fallback và deterministic. Bảng và citation vẫn được xuất khi Gemini lỗi hoặc khi input vượt ngân sách. Bỏ thông báo kỹ thuật về không sinh được giả thuyết khỏi answer. |
| Pointer hợp lệ vẫn từng đi kèm kết luận upload, thực thi PHP, cùng phiên hoặc truyền dữ liệu mật. | Prompt phân biệt bằng chứng và giới hạn này, yêu cầu tổng hợp thay vì sao chép bảng. Các phát biểu nghiệp vụ của Gemini vẫn phải được đánh giá thủ công. |

`response_generation/service.py` chiếu facts, criteria, seed coverage và citation; `models.py` khôi phục nội dung `ObjectivePresentation`. `ResponsePanel.tsx` và `graphragTypes.ts` dùng bảng và tham chiếu hiện có cho cả Query lẫn Investigation. Workspace serialization đã tự ẩn `objective_results` khi kết quả bị chặn và giữ các evidence pointer đã xuất. Kiểm thử Workspace kiểm tra hai đường này. Không cần sửa serialization.

Backend giữ `record_time_ms` bên cạnh ISO UTC. KG đánh dấu `activity_reported` khi trường thời gian của bản ghi được lấy từ thời gian hoạt động nguồn. Không suy ra một mốc ingest hoặc activity khác từ trường đó. Bộ lọc thuộc truy xuất hiển thị kèm mỗi objective. Trạng thái truy xuất một phần và seed chưa được kiểm tra được trình bày ở UI.

## Phương pháp kiểm thử

Đối chứng deterministic chạy mỗi interpretation fixture qua planner và Neo4j một lần. Cả hai phiên bản ResponseService nhận cùng stages, hypotheses và assessments. Provider fixture ghi context và mô phỏng RATE_LIMIT/API_FAILURE sau retrieval. Đây là phép thử response riêng, không tính là live Gemini. [Đối chứng chi tiết](../data/simp06-deterministic.json)

Benchmark live gọi 22 case ở mỗi phiên bản, khoảng cách gọi tối thiểu 5 giây sau khi nhận phản hồi. Lưu mọi attempt. Bản pilot phát hiện lỗi gán ID hiển thị do dùng nhầm biến lặp; đã sửa và chạy lại trọn bộ, giữ riêng [pilot](../data/simp06-after.jsonl) và [các lượt xác nhận pilot](../data/simp06-after-confirmation.jsonl). Kết quả chính dùng [baseline](../data/simp06-baseline.jsonl) và [bản cuối](../data/simp06-after-final.jsonl). Hai phiên bản live chạy Query Understanding độc lập, nên số liệu về response layer dùng đối chứng giữ nguyên evidence làm căn cứ.

## Đối chứng cùng evidence

| Case | Trước | Sau |
|---|---|---|
| U05 | 40/41 dòng trong context, không có bảng theo mục tiêu | 41/41 HTTP event có ID và citation, từ 03:56:53 đến 03:59:48 UTC ngày 24/01/2022. |
| U06 | 3 canonical pair trong context; fallback Query chỉ dẫn evidence chung | 3 cặp Alert–Flow đúng tập canonical. Fallback nêu số cặp và dẫn từng cặp. |
| U14 | Context có HTTP method, path, status và epoch | Giữ đủ 41 HTTP event, mốc UTC và source. Prompt nêu giới hạn suy luận về upload hoặc thực thi PHP. Fixture chỉ kiểm được cấu trúc; kiểm tra prose dùng lượt live. |
| U19 | 12 cặp trong context; fallback chỉ dẫn evidence chung | 12 cặp DNS–Flow đúng đối chứng, với coverage theo seed và citation cho cặp. |
| U20 | Có cặp trong context Investigation nhưng fallback cắt danh sách ở 10 mục | Giữ cả 3 cặp canonical từ stage bổ sung trên interpretation chỉ có Alert seed. |
| U28 | Nhãn Account được chiếu giống nhau | 3 Account ID và scope host riêng đúng cùng evidence. |
| U30 | Cần gọi provider để diễn đạt số | 7 sự kiện với subtype USER_ACCT và status_id=1, có citation aggregate, không gọi model sinh đáp án. |
| U35 | Epoch thô và tối đa 40 dòng trong context | 72 HTTP và 3 SSH từ draft kiểm soát. Mọi giờ của facts khớp với projection Neo4j theo từng ID. |
| U38 | Có subtype nhưng việc phân biệt phụ thuộc prose | Tách 3 SSH, 1 USER_START và 4 USER_ACCT trong draft kiểm soát gồm ba objective. USER_ACCT được thêm vào phép thử để kiểm tra việc phân biệt lớp sự kiện. |
| U40 | Account context mất identity scope; danh sách trộn giữa các stage | Giữ 2 Account ID theo scope và 6 SSH riêng trong tập sự kiện của stage, bên cạnh Audit survey. Playbook vẫn báo giới hạn cửa sổ cho hai task. |
| U44 | Không có danh sách có cấu trúc cho từng objective | 15 event theo ID, gồm đúng 3 event thiếu IP nguồn. |
| U48 | Interpretation kiểm soát từ chối vì UNSUPPORTED_DATA | Không có evidence payload để trình bày. Context Gemini có quy tắc về giới hạn DNS khi truy xuất thành công; riêng case này dừng trước sinh đáp án. Prose Workspace chưa giải thích được giới hạn cụ thể ở lượt end-to-end. |

Các lượt fixture RATE_LIMIT và API_FAILURE giữ nguyên projection/citation của U05, U06, U19 và U20. Đối chứng kiểm từng event ID và giờ, từng Account ID và scope, từng cặp canonical ở U06/U19/U20 bằng ground truth có sẵn.

## Workspace live

| Case | Baseline | Bản cuối, lượt chính |
|---|---|---|
| U05 | Truy xuất 41, prose tóm tắt từng đoạn | Read guard báo TARGET_READ_NOT_AUTHORIZED trước QU. Lượt xác nhận lấy 41 bản ghi và giữ timeline sau lỗi API_FAILURE ở sinh đáp án. |
| U06 | HTTP transport ReadError | 3/3 cặp Alert–Flow canonical trong response, prose nêu cả ba cặp. |
| U14 | API_FAILURE ở Query Understanding | 41 HTTP event. Prose mô tả truy cập và probe có mã phản hồi; không kết luận upload hay thực thi PHP. Prose nêu mốc cuối sớm hơn bảng. |
| U19 | 12/12 cặp truy xuất, prose chỉ dẫn một phần | 12/12 cặp trong bảng và coverage theo seed. Prose mẫu nói có cắt dữ liệu vì context Gemini có giới hạn; projection hình thức vẫn giữ đủ 12 cặp. |
| U20 | 3/3 cặp truy xuất; API_FAILURE ở response, fallback chỉ xuất mẫu JSON | API_FAILURE ở Query Understanding. Lượt xác nhận riêng dùng để kiểm evidence của bản cuối. |
| U28 | ENTITY_VALUE_TYPE_MISMATCH | Cùng lỗi upstream; kết quả 3 identity được kiểm bằng đối chứng cố định. |
| U30 | 7 đúng | Stage truy xuất FAILED. Lượt chính chưa kiểm được số đếm live. |
| U35 | Truy xuất SSH và HTTP, prose có giới hạn nhận diện | TARGET_READ_NOT_AUTHORIZED trước QU. Lượt chính chưa kiểm được giờ live. |
| U38 | Có SSH, USER_START và USER_ACCT; prose chủ yếu nhấn vào PAM account check | Bảng phân biệt các subtype. Prose nêu mốc SSH và USER_START; dùng ba cặp EC.03-O do retrieval cung cấp cho phần USER_ACCT. |
| U40 | UNSUPPORTED_REFERENCE_SOURCE_ROLE | Cùng lỗi upstream; đối chứng giữ 6 SSH và 2 Account ID riêng. |
| U44 | Truy xuất 15 và tóm tắt | Bảng có 15, ID và giờ giữ đúng. Prose vẫn có một lỗi timezone tại E10 (`+00:10` thay vì `+00:00`). |
| U48 | UNSUPPORTED_CAPABILITY, dừng upstream | INVALID_NON_READY_RESULT, dừng upstream; chưa có giải thích cụ thể về PCAP/payload. |

Regression lượt chính: U01 giữ 6, U02 giữ 3 alert, U10 giữ phân nhóm 26 Flow / 6 Alert / 5 DNS, U11 báo không tìm thấy đúng với đối chứng rỗng, U21 trả 29 SSH so với 266 bản ghi do draft baseline dùng bộ lọc rộng, U24 giữ 3. U22 gặp API_FAILURE ở QU. U29 vẫn hỏi làm rõ không cần thiết. U41 và U45 hỏi mốc thời gian và không chạy retrieval.

| Nhóm lượt chính | Gemini calls | Retrieval calls | Input / output tokens có telemetry | p50 / p95 ms |
|---|---:|---:|---:|---:|
| Baseline | 33 | 51 | 80408 / 4716 | 2890 / 8735 |
| Bản cuối | 29 | 39 | 114771 / 5427 | 1681 / 7656 |

Baseline có 2 lỗi transport ngoài mẫu latency. Token và latency không phải so sánh cô lập vì các lượt có draft, trạng thái upstream và lượng evidence khác nhau. Trong lượt chính bản cuối, U01, U11, U21 và U24 có sinh đáp án NOT_RUN. Các lượt đó dùng đúng một lần gọi Gemini ở Query Understanding. Không thêm lượt Gemini mặc định.

## Lượt xác nhận, cách ly và kiểm thử

Sáu lượt xác nhận ở nhịp 12 giây được giữ riêng. U05 dùng fallback thật sau API_FAILURE và giữ 41/41 HTTP event có giờ và citation. U20 có đủ 3 cặp ở stage 2; prose chỉ nêu các luồng, còn từng cặp nằm trong bảng. U30 trả số 7 với đúng subtype và status, 0 lượt Gemini sinh đáp án. U35 giữ 75 ID theo hai nhóm, prose phân biệt SSH với HTTP và không quy hoạt động HTTP cho tài khoản. U40 vẫn bị chặn vì UNSUPPORTED_CAPABILITY. U48 hỏi làm rõ AMBIGUOUS_REQUEST thay vì xác nhận giới hạn DNS metadata. Sáu lượt dùng 10 Gemini calls, 14 retrieval calls, 38330 input và 1778 output token đo được; p50/p95 là 1883/4546 ms. [Log xác nhận](../data/simp06-after-recheck.jsonl)

Audit duy trì 266 projection và policy `e44339243b16d178f3dea9f6ebf74d3183cb6e1d99000870599e263a19f528c4`. Cả 368/368 citation pointer phân giải được. Trong 391 tham chiếu event tính theo lượt, không thấy event hoặc entity ngoài authority đã kiểm. Toàn bộ 216 event trình bày của bản cuối khớp event ID và giờ Neo4j trong audit. Đây là kiểm tra cấu trúc và dữ kiện, không đồng nhất với kiểm tra ngữ nghĩa prose. Cụ thể U14 gọi các path trả 404 là “không tồn tại”, trong khi evidence chỉ xác nhận mã HTTP. U44 có lỗi offset đã nêu. U19 dùng từ “dữ liệu bị cắt” khi giới hạn chỉ thuộc context phân tích. [Đối chiếu, câu trả lời thực tế, ground truth và metrics từng lượt](../data/simp06-adjudication.json)

- **Workspace** đạt 17/17, gồm bảy assertion liên quan đến `response.objective_results` đã lỗi ở baseline. Field có caller thật trong ResponsePanel. Test hiện kiểm payload, scope, danh sách, thứ tự giờ và ánh xạ citation, đồng thời giữ các assertion ẩn evidence khi bị chặn.
- **Backend** đạt 66 test trong bộ Workspace, retrieval execution và evidence retrieval với fixture/mock. Ba test caller tích hợp liên quan trực tiếp tới COUNT, timeout và citation bị lỗi cũng đạt. Tám lỗi rộng hơn ở Investigation/QU và import hypothesis được tái hiện khi nạp ResponseService baseline trong cùng suite. Suite response cũ chưa collect được vì baseline thiếu `response_generation.context_builder`. Không sửa các suite ngoài phạm vi để che lỗi.
- **Frontend** đạt typecheck và ESLint trên hai file sửa. Lint toàn frontend còn hai unused imports có sẵn ở `useGraphExplorer.ts`. Ruff và kiểm tra whitespace trên thay đổi đạt.
- **LOC production** thêm 191, xóa 131, net +60. Backend thêm 146, xóa 113, net +33; frontend thêm 45, xóa 18, net +27. Diff không tính fixture, test, report hoặc thay đổi đã tồn tại trong workspace.

Phép thử cố định đạt bảo toàn evidence đã xác minh; lượt Workspace thật xác nhận timeline fallback, exact COUNT và canonical pair trong các ca có retrieval tương ứng. Nghiệm thu end-to-end toàn bộ tập mục tiêu còn thiếu U28/U40/U48 và có sai số trong prose của Gemini. Dừng ở SIMP.06.
