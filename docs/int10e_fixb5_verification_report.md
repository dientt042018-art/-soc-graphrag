# INT.10E-FIX.B.5 — Verification

**Gemini Live BLOCKED. Hồi quy offline có lỗi.** Verifier INT.10F vượt qua 26 test tích hợp mock, sau đó dừng ở preflight với `GEMINI_NOT_CONFIGURED`. Lệnh `run-graphrag.py --list-context` xác nhận SQLite cấu hình có file, nhưng kết nối Neo4j tại `127.0.0.1:7687` timeout và runtime trả `RUNTIME_UNAVAILABLE_OR_INCOMPATIBLE`. Cờ cho phép cloud của Workspace hiện là `false`. Không có lượt gửi câu hỏi hoặc dữ liệu SOC lên Gemini. Lượt này chỉ truy cập runtime ở chế độ kiểm tra và không đủ điều kiện đối chiếu Neo4j trước/sau.

## Bảy dạng câu hỏi

| Dạng câu hỏi | Gemini Live với Development | Bằng chứng offline hoặc phạm vi cần kiểm tra |
| --- | --- | --- |
| Đếm cảnh báo | BLOCKED | F01 của verifier INT.10F. Test mock bảo toàn số đếm chính thức. |
| Liệt kê cảnh báo | BLOCKED | Fixture INT.10E kiểm tra projection cảnh báo. Cần ca live riêng để đánh giá tên cảnh báo, tính đầy đủ và độ dư thừa. |
| Hoạt động HTTP của IP | BLOCKED | F02. Fixture INT.10F đối chiếu 72 Event đã xác minh với 20 hàng hiển thị và kiểm tra đường dẫn chỉ xuất cục bộ. Đây là số liệu fixture. |
| Nhiều Objective | BLOCKED | Ca đếm và kiểm tra tồn tại độc lập trong INT.10E giữ kết quả của từng Objective, cả khi một nhánh truy xuất chưa đầy đủ. Cần ca live độc lập, ngoài ca Alert–Flow có phụ thuộc. |
| Tương quan Alert–Flow | BLOCKED | F03. Fixture kiểm tra seed, match, rule và citation trong context có giới hạn. |
| Điều tra tài khoản | BLOCKED | F05. Regression mock chạy luồng Investigation và kiểm tra kết quả khi không có giả thuyết. |
| Điều tra dấu hiệu dò quét | BLOCKED | F04. Fixture INT.10E/11G kiểm tra citation theo stage, Assessment và cách giữ bằng chứng cục bộ. |

Các mã F01–F05 là ca có sẵn trong [`suite()`](../scripts/verify-int10f-graphrag.py#L47). Không có kết quả Gemini live để chấm tính đúng, đầy đủ hay dư thừa cho 7 dạng câu hỏi. Kết quả mock chỉ xác nhận hành vi giao tiếp và bảo toàn contract.

**Số đo live** — 0/7 ca thực thi, 0 lượt gọi Gemini. Token, độ trễ và số lượt gọi theo từng ca đều chưa đo. Runtime hiện có tổng số lượt gọi và token, thời gian toàn lượt cùng độ trễ Interpretation, Hypothesis và Response Generation. Retrieval có số lượt gọi tool. `RunMetrics` chưa có thời gian riêng cho Planning và từng Retrieval Stage, hoặc số token riêng cho mọi giai đoạn trong báo cáo verifier. [`RunMetrics`](../backend/src/soc_graphrag/modules/graphrag/models.py#L40) · [Tổng hợp metrics](../backend/src/soc_graphrag/modules/graphrag/service.py#L121)

## Dữ liệu từ Evidence đến Gemini và Frontend

| Lớp | Phát hiện |
| --- | --- |
| Backend, nguồn tên cảnh báo | Suricata mapping đưa `alert.signature` vào `finding_info.title` và `signature_id` vào `finding_info.analytic.uid`. Graph mapping giữ riêng `finding_title` và `analytic_uid`. [Suricata mapping](../resources/mapping_configs/suricata/alert.yaml#L54) · [Graph mapping](../resources/graph_mappings/detection_finding.yaml#L60) |
| Backend, nguyên nhân Gemini có thể dùng UID | `_safe_row()` bỏ tên cảnh báo dạng văn bản khi tạo cloud context và chỉ thêm `analytic_uid` khớp mẫu 1–12 chữ số. Probe trên cùng một Event fixture xác nhận Gemini projection có UID và Workspace projection có title. Vì vậy mã là định danh cảnh báo sẵn có cho Gemini. Việc model chọn cách diễn đạt nào trong lượt live hiện tại chưa kiểm chứng. Lọc trường xảy ra trước cắt giảm ngân sách. [Cloud projection](../backend/src/soc_graphrag/modules/response_generation/context_builder.py#L139) · [Workspace allowlist](../backend/src/soc_graphrag/api/graphrag.py#L30) |
| Backend, giảm dữ liệu gửi cloud | Context dùng alias và trường được phép, rồi giới hạn số hàng theo ngân sách. Số đếm chính thức, evidence đã truy xuất và evidence thực sự gửi Gemini có các trường riêng. Các fixture Regression xác nhận HTTP path được giữ ở danh sách cục bộ, nhóm chính thức còn ở Backend khi context bị rút gọn và fallback vẫn cấp được mã Assessment. [Context Builder](../backend/src/soc_graphrag/modules/response_generation/context_builder.py#L483) · [HTTP fixture](../backend/tests/test_int10f_fix01.py#L160) · [Fallback fixture](../backend/tests/test_int10e_response_generation.py#L1309) |
| Frontend, cách hiển thị | Workspace cho qua `finding_title`; Evidence List dùng nhãn loại Event cho tiêu đề, còn `eventFacts()` có trường Signature cho cảnh báo. Response Panel hiển thị narrative, Findings, bảng HTTP, Coverage và Assessment, nhưng contract TypeScript và panel chưa dùng `objective_results` hay `hypotheses` của B.1. Bằng chứng vẫn có thể xem ở danh sách chung, trong khi danh sách theo từng Objective và nội dung Hypothesis chưa có phần hiển thị riêng. Đây là kết quả rà soát mã, chưa kiểm chứng bằng trình duyệt. [EvidenceList](../frontend/src/features/graphrag/components/EvidenceList.tsx#L13) · [EventOverview](../frontend/src/shared/components/evidence/EventOverview.tsx#L42) · [ResponsePanel](../frontend/src/features/graphrag/components/ResponsePanel.tsx#L44) |

Nếu cần tên cảnh báo trong phần diễn giải, xử lý ở tầng cấp dữ liệu diễn giải bằng nhãn signature có căn cứ và được phê duyệt, hoặc hiển thị `finding_title` cục bộ theo citation. Không cần mở rộng tập văn bản log gửi cloud để xử lý lỗi hiển thị này.

## Hồi quy và TIME_REQUIRED

| Kiểm tra | Kết quả |
| --- | --- |
| Pytest INT.10A–F và INT.11G | **537 PASS, 2 FAIL, 12 ERROR** |
| Verifier INT.10F, nhánh offline trước live | **26 PASS** |
| Frontend `npm run typecheck` | **PASS** |
| Verifier nghiệp vụ INT.10A offline với ledger hiện có | **50/50 REPRESENTABLE, 22 PASS, 28 FAIL**. Cả 28 thất bại là `EVALUATOR_ERROR`. |
| Retest hành vi TIME_REQUIRED qua fixture hiện có | **PASS qua probe độc lập**. Objective neo có `start_ms=100, end_ms=null`. Objective độc lập dùng `start_ms=200`. `plan()` và `verify_plan()` đều READY cho kế hoạch bổ sung chỉ mang mốc 100. Bỏ mốc ở kế hoạch gốc vẫn bị `TIME_REQUIRED`; bỏ hoặc thay mốc neo ở kế hoạch bổ sung bị `TIME_OUTSIDE_REQUEST`; Query mode bị `INVESTIGATION_MODE_REQUIRED`. |

Hai nhóm lỗi offline có căn cứ riêng:

- Test `test_different_time_in_another_objective_is_not_copied_or_silently_removed` kỳ vọng `TIME_REQUIRED` theo hành vi cũ. Mã hiện tại tạo đúng kế hoạch bổ sung theo yêu cầu TIME_REQUIRED-FIX. Cần cập nhật assertion để kiểm tra đúng bound của Anchor và việc không sao chép bound từ Objective độc lập. [Test](../backend/tests/test_int10d_evidence_planning.py#L463) · [Planner](../backend/src/soc_graphrag/modules/retrieval_planning/planner.py#L383)
- Test review ledger INT.10A và 12 setup của benchmark không đạt vì hash kết quả thay đổi. Evaluator hash kết quả đã serialize, nay có thêm `supplementary_time: null` với truy vấn thông thường. So sánh trong bộ nhớ cho thấy **0/28** hash hiện hành khớp ledger, và **28/28** khớp khi chỉ bỏ trường null mới khỏi dữ liệu đem hash trong phép đối chiếu. Điều này giải thích lỗi pin mà không cần thay đổi oracle, ledger hay tiêu chí. [Trường mới](../backend/src/soc_graphrag/modules/query_understanding/models.py#L186) · [Phép hash](../backend/src/soc_graphrag/modules/query_understanding/business_evaluation.py#L392) · [Fixture](../backend/tests/test_int10a_business_evaluation.py#L381)

Chỉ tạo báo cáo này. Để hoàn tất nghiệm thu live cần runtime Development đã xác minh và kết nối được, Gemini key có trong môi trường vận hành, cùng Cloud Approval cho đúng đường truy cập. Cần chạy lại cả 7 dạng câu hỏi và đối chiếu trực tiếp với Evidence/Workspace trước khi kết luận chất lượng câu trả lời.
