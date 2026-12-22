# INT.11G — Báo cáo nghiệm thu GraphRAG Workspace

GraphRAG Workspace đã qua kiểm thử API, Chrome và truy vấn chỉ đọc trên SQLite và Neo4j Development với provider mock. Gemini live: **NOT_RUN**.

## Tích hợp

- Main API cung cấp `GET /api/v1/graphrag/context` và `POST /api/v1/graphrag/query`. ContextCatalog của INT.10 tự chọn environment, source hoặc scope khi chỉ có một lựa chọn hợp lệ. Request ngoài quyền bị chặn trước khi gọi provider.
- API tái sử dụng GraphRAGService, runtime, truy xuất, Playbook, đánh giá giả thuyết và sinh phản hồi của INT.10. Cloud yêu cầu cả cờ cấu hình server và đồng ý cho từng lượt. Kết quả trả về trạng thái từng giai đoạn, coverage, diagnostics, plan, metrics và evidence được kiểm soát.
- Giao diện có Query, Investigation, Advanced Filters, câu trả lời, đánh giá giả thuyết, Evidence List, Evidence Graph và chi tiết thực thi. Citation liên kết bằng `stage, kind, key`. GraphCanvas hiển thị Event, Entity và quan hệ vật lý từ kết quả của lượt hỏi. Evidence Inspector kiểm tra lại source, payload digest và projection fingerprint trước khi hiển thị bằng chứng. Raw Log chỉ tải theo yêu cầu.

## Kết quả thực tế

| Kiểm tra | Kết quả |
| --- | --- |
| Backend tập trung INT.09E, dashboard, INT.10 và INT.11G | 466 PASS |
| Frontend | 11 test PASS. TypeScript, ESLint và production build PASS |
| Chrome trên Development với provider mock | Query, Investigation, bộ lọc, citation, highlight, Inspector, Raw Log, chống gửi trùng, Dark/Light, chiều rộng 1024/1366/1920 và các trang Dashboard, Events, Graph Explorer PASS |
| Đếm cảnh báo | 6 cảnh báo khi chọn sensor scope. Mặc định nhiều scope trả `SCOPE_SET_NOT_EXPRESSIBLE_BY_OPERATION` |
| Hoạt động web | 20 dòng HTTP qua host scope |
| Investigation IP và tài khoản | COMPLETE qua PB.01 và PB.02 |
| Entity cùng giá trị trên Development | 3 Entity ID khác nhau trong 3 host scope tương thích. Truy vấn có nhiều scope khác loại bị chặn bởi `ENTITY_TYPE_AND_IDENTITY_SCOPE_NOT_COMPATIBLE` |
| Trạng thái và fallback | Làm rõ, không dữ liệu, scope bị từ chối, rate limit ở lượt đầu và fallback ở lượt sau đã kiểm chứng. Source ngoài quyền, cạnh vật lý và hai cổng đồng ý Cloud có test fixture |
| Retrieval Partial và kiểm tra fingerprint sai | Đã kiểm chứng trình bày Partial và từ chối Inspector bằng phản hồi HTTP kiểm thử có kiểm soát |
| SQLite và Neo4j | SHA-256 của SQLite và digest nội dung graph giữ nguyên trước/sau lượt kiểm thử |
| Gemini live và benchmark 50 câu | NOT_RUN |

Lượt Chrome dùng app Main với override test ở biên provider và không chạy Kafka lifespan. Kết quả Partial dùng phản hồi kiểm thử tại trình duyệt. Vite ghi cảnh báo bundle chính vượt 500 kB. GraphRAG tải theo route riêng.

## File thay đổi

- Backend tạo `api/graphrag.py` và `tests/test_int11g_graphrag_workspace.py`. Cập nhật `main.py`, `core/config.py` và `modules/graphrag/runtime.py` trong package `soc_graphrag`.
- Frontend tạo `GraphRAGPage.tsx`, `graphrag.css`, `api/graphragApi.ts`, `types/graphragTypes.ts`, `hooks/useGraphRAG.ts` cùng các component `AdvancedFilters`, `GraphRAGContextBar`, `QuestionComposer`, `ResponsePanel`, `HypothesisAssessment`, `EvidenceWorkspace`, `EvidenceList`, `ExecutionDetails` trong `src/features/graphrag/`.
- Frontend cập nhật `src/app/router.tsx`, `vite.config.ts` và component dùng chung `EvidenceInspector.tsx`.
- Tài liệu gồm hướng dẫn, báo cáo này và JSON nghiệm thu. Ảnh Chrome nằm trong thư mục dữ liệu local đã được Git ignore.

[Hướng dẫn Windows PowerShell](./int11g_graphrag_workspace.md) · [JSON nghiệm thu](./int11g_graphrag_workspace_verification.json) · [Ảnh Query](../data/.int11g-query.png) · [Ảnh Investigation](../data/.int11g-investigation.png)
