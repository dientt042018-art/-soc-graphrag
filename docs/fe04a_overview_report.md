# FE.04A – Knowledge Graph Overview

Overview dùng Cytoscape với nền chấm, Event Group hình tròn và Entity Group bo góc. Node kéo độc lập, tự tách khi thả nếu chồng lấn. Canvas hỗ trợ tìm nhóm, lọc loại nhóm, chọn và làm nổi bật vùng liên quan, bật nhãn cạnh, zoom, pan, fit và reset. Inspector hiển thị số lượng và chuyển sang Explore với truy vấn giới hạn.

## File thay đổi

- Mới: `frontend/src/features/graph-explorer/components/AggregatedOverview.tsx`.
- Sửa: `GraphExplorerPage.tsx`, `GraphSearchPanel.tsx`, `graphExplorer.css`, `useGraphExplorer.ts`, `GraphCanvas.tsx`, `graphStyles.ts` và `frontend/vite.config.ts`.
- Backend: `api/graph_explorer.py` và `modules/graph_retrieval/graph.py`. Loại bỏ nhánh tải đồ thị con của Overview cũ trong hook. Explore tiếp tục dùng nhánh truy xuất hiện có.

## Dữ liệu và phạm vi

`GET /api/explorer/overview` dùng reader và transaction chỉ đọc hiện có. Neo4j đếm Event theo loại sự kiện, Entity theo loại định danh quan sát và cạnh thực tế theo loại, nhóm nguồn và nhóm đích. API trả các nhóm cùng số lượng. Phạm vi đếm là graph vật lý của runtime target và environment, không phải số raw log.

EC.01, EC.02 và EC.03-O hiện được đánh giá khi truy xuất. Overview chưa tính tổng correlation từ các quy tắc này. Ô Correlations hiển thị dấu gạch để biểu thị thiếu số liệu. Bộ lọc hiện áp dụng trên nhóm và cạnh đã tổng hợp, chưa hỗ trợ tổng hợp lại theo nguồn hoặc thời gian.

## Kiểm chứng

- Regression Explorer: 30 test PASS.
- TypeScript: lượt kiểm tra sau sửa không báo lỗi trong Graph Explorer hoặc canvas dùng chung. Build toàn frontend vẫn dừng ở lỗi đã ghi nhận trong `HypothesisAssessment.tsx` và `ResponsePanel.tsx`.
- `git diff --check` đạt tại lượt kiểm tra.
- Tiến trình Explorer đang chạy trên cổng 8010 trả 404 cho endpoint mới. Chưa kiểm chứng số đếm và hiệu năng trên Neo4j thật, thao tác kéo trên trình duyệt hoặc ảnh chụp thực tế. FE.04A chưa nghiệm thu đầy đủ.
