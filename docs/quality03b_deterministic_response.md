# QUALITY.03B — Minimal Deterministic Evidence Response

Workspace giờ trả lời trực tiếp từ projection đã xác minh. Hàm trình bày dùng chung nhận các section, output và citation hiện có. Sáu operation, QU candidate, retrieval, authority và inference settings không đổi. Lượt này không bật synthesis và không gọi provider.

## Thay đổi serialization và câu trả lời

- Public coverage chuyển tiếp `groups`, `groups_truncated`, `next_offset` và cờ completeness. `exists` giữ nguyên true, false hoặc null khi không xác định. Exact count và observed count nằm ở hai trường riêng. Trạng thái EMPTY đầy đủ được giữ, trong khi output hoàn thành cục bộ nhưng branch còn thiếu coverage được hiển thị PARTIAL.
- Câu trả lời ưu tiên thống kê được xác minh, rồi tóm tắt các Event, scoped Entity, physical path và canonical pair đã công bố. Inspect giữ chi tiết sẵn có, chẳng hạn loại và thời gian Event. Dẫn chứng tiếp tục dùng mã citation trong Workspace. Event được nhóm riêng theo nguồn và subtype. Tên nguồn, scope và chứng cứ witness vẫn truy được từ citation và evidence, không suy danh tính từ một giá trị quan sát.
- Dedup dùng record ID cho Event, scoped entity ID cho Entity, edge IDs cho path và rule/version cùng hai endpoint có hướng cho pair. Số bản ghi trong bảng được diễn đạt là số bằng chứng hiển thị. Với nhóm nhiều bản ghi, citation trong phần tóm tắt được ghi rõ là ví dụ, còn bảng giữ toàn bộ dẫn chứng đã công bố. Câu trả lời không cộng independent aggregates, suy total từ trang hoặc nói một observation candidate EC.03-O là cùng phiên.
- Kết quả từng bước vẫn hiển thị khi nhánh khác bị chặn. Câu trả lời nêu bước chưa hoàn thành, pagination, group truncation hoặc seed chưa kiểm tra. Chỉ kết luận không có kết quả khi mọi section đều EMPTY với coverage đầy đủ. Context sampling của synthesis không tham gia quyết định coverage ở đường deterministic.

Frontend đọc cờ completion để không gắn cảnh báo thiếu coverage cho EMPTY đầy đủ. Coverage giữ các trạng thái per-branch và per-seed cùng mã lý do. Dữ liệu evidence, graph, stage trace, canonical references và đường phát hành archive grant giữ nguyên.

## Actual response trước và sau

Bảng trích các đoạn chính của câu trả lời thực tế do serializer trả. Artifact có toàn văn, coverage và citation refs trước/sau.

| Ca | Trước | Sau |
| --- | --- | --- |
| U02 | Xem kết quả truy xuất bên dưới. | Bằng chứng hiển thị gồm 3 bản ghi alert từ cùng một nguồn [E1][E2][E3]. |
| U28 | Xem kết quả truy xuất bên dưới. | Bằng chứng hiển thị gồm 3 danh tính theo phạm vi [E1][E3][E5]. |
| U15 | Xem kết quả truy xuất bên dưới. | Tóm tắt riêng 2 scoped identities, 3 alert và 41 HTTP theo nguồn, dẫn về các bản ghi đã công bố. Không kết luận hai nguồn mô tả cùng một hoạt động. |
| H01 | Xem kết quả truy xuất bên dưới. | Đếm được chính xác 3 cặp tương quan trong tập bằng chứng ở bước 2 [E16]. Các cặp EC.03-O là ứng viên liên hệ, chưa xác minh cùng phiên đăng nhập. |
| H02 | Xem kết quả truy xuất bên dưới. | Đếm được chính xác 1 danh tính theo phạm vi trong tập bằng chứng ở bước 2 [E19]. Phần còn lại nêu 3 đường liên kết vật lý và 5 flow đã hiển thị. |
| Grouped aggregate | Xem kết quả truy xuất bên dưới. | Đếm được chính xác 18 bản ghi khớp bộ lọc (alert 3, dns 8, flow 7) [E1]. |
| Pagination | PAGE_COVERAGE | Đếm được chính xác 72 bản ghi http_request khớp bộ lọc [E51]. Câu trả lời ghi rõ chỉ có 50 bản ghi trên trang và bước 1 chưa hoàn thành đầy đủ. |
| Partial upstream | UPSTREAM_COVERAGE | Đã quan sát 0 danh tính theo phạm vi trong tập bằng chứng ở bước 2. Chưa xác định tổng đầy đủ [E13]. Evidence hợp lệ của các bước trước vẫn xuất hiện. |
| Identity EMPTY | Không có kết quả phù hợp trong phạm vi đã truy xuất. | Không có kết quả phù hợp trong phạm vi đã kiểm tra. |
| Unauthorized endpoint | ENDPOINT_SCOPE | Vẫn nêu 3 SSH events và 3 physical paths hợp lệ, kèm giới hạn ở bước 3. Không lấy scoped identity trái quyền làm seed. |
| Unsupported grouped exists | GROUPED_EXISTS | GROUPED_EXISTS, giữ trạng thái BLOCKED. |

## Bằng chứng kiểm chứng

Harness replay **11 frozen projections** từ QUALITY.02A–02D qua serializer hiện tại, không truy xuất lại graph. Sau replay, evidence, graph, stage trace, status và public citation references giống artifact cũ. Mọi citation trong câu trả lời đều trỏ tới reference có trong response. Harness xác minh cùng tập Event đủ điều kiện archive grant với signer giả lập. Các fixture isolated Neo4j chạy riêng để kiểm tra issuance/revalidation và authority thật trên graph cô lập.

Regression cuối đạt **89 test**, gồm Workspace, QU dispatcher, coordinator, Graph Explorer, provider mock và isolated Neo4j security. Tests thêm kiểm tra exists true/false/unknown, exact total với nhóm truncated và nhánh EMPTY đi cùng một dependency chưa hoàn thành. Frontend typecheck và ESLint đều đạt. Artifact [quality03b-frozen-responses.json](../data/quality03b-frozen-responses.json) kèm answer, coverage và citations cho từng ca. Tái lập bằng `backend/.venv-deepseek/Scripts/python.exe scripts/quality03b_frozen_responses.py`.

## LOC và giới hạn còn lại

| Runtime/client | LOC trước | LOC sau |
| --- | ---: | ---: |
| response_generation/generation.py | 204 | 287 |
| graphrag/workspace.py | 121 | 128 |
| graphragTypes.ts | 65 | 66 |
| ResponsePanel.tsx | 195 | 196 |
| Tổng | 585 | 677 |

Net **+92 LOC**, gồm +90 Python runtime và +2 frontend. Chỉ thêm một hàm trình bày theo dạng evidence, không thêm intent router hoặc analysis engine. Trên các câu cần phân tích, phần hiện tại nêu evidence và giới hạn nhưng chưa tổng hợp mức độ liên hệ cross-source, giả thuyết sự cố hoặc ưu tiên điều tra. Những câu đó là phạm vi đánh giá synthesis riêng, cùng kiểm chứng semantic citation support và khả năng diễn đạt bất định. Không merge production.
