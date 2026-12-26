# REDESIGN.06A — GraphRAG Migration Rehearsal

**Quyết định production BLOCKED.** Nhánh thử nghiệm experiment/redesign06a di chuyển đường Workspace mặc định sang core R1 đã tích hợp. Checkpoint rollback REDESIGN.05B là 53e494bd2848479044b81e304eb8c06312dedf15 trên experiment/redesign03.

## Cấu trúc và caller

Core cuối nằm dưới backend/src/soc_graphrag/modules/graphrag. Ba thư mục query_understanding, graph_retrieval và response_generation dùng chung service.py. context.py, models.py và query_models.py giữ các kiểu lựa chọn nguồn, mode, time và trusted context. runtime.py mở catalog và Neo4j/SQLite như trước. archive.py và workspace.py giữ quyền archive có chữ ký và đổi shape ở ranh giới Workspace.

Workspace API gọi service_factory → GraphRAGRuntime.live_service → Workspace serializer → coordinator. Cả Query và Investigation đi qua QU B, R1 và projection. Request không có cờ thử nghiệm dùng initial-only. Cờ supplementary vẫn opt-in. Đối chứng nội bộ đưa scripted provider qua cùng service_factory và gọi endpoint mặc định. Graph Explorer tiếp tục dùng graph primitives và EvidenceInspector độc lập.

Các file dùng chung được giữ gồm graph_retrieval/graph.py, retrieval.py, inspector.py, storage.py, knowledge_graph/runtime_retrieval_v21.py, retrieval_v21.py, retrieval_rules_v21.py, sync và projection integrity. Không còn Objective, legacy plan/executor hoặc Investigation trong đường thực thi Workspace. Các bài test và công cụ nghiên cứu lịch sử còn tham chiếu lớp đã xóa phải chạy trên checkpoint của chúng hoặc được viết lại theo hành vi công khai. Chúng không được tính là suite đã pass của nhánh migration.

## LOC cùng phạm vi

Đo các file backend được Git theo dõi thuộc năm thư mục GraphRAG cũ và mới, API graphrag.py và ba file reader/rule KG dùng chung được liệt kê ở trên. Mỗi file tính một lần bằng git grep -c ^ trên baseline và index. Bao gồm blank lines. Loại tests, docs và dữ liệu. Shared infrastructure ngoài tập file này giữ nguyên và không được dùng để tính mức giảm.

| Phép đo | Kết quả |
|---|---:|
| Baseline REDESIGN.05B cùng phạm vi | 11.252 dòng / 43 file |
| Sau migration cùng phạm vi | 3.772 dòng / 20 file |
| Chênh lệch theo inventory | −7.480 dòng / −23 file |
| Git diff có nhận diện rename | +104 / −7.585 dòng |
| Public API graphrag.py | +3 / −211 dòng |

Diff hunks đo dòng thêm/xóa, inventory đếm dòng trên cả hai snapshot. Số đo chênh một dòng ở ranh giới cuối file. Không dùng subtotal dự kiến 2.233 để báo mức giảm. Số liệu chỉ áp dụng trên nhánh thử nghiệm.

## Gate còn mở

Chưa chạy Gemini vì quyền gửi workload SOC chưa được cấp. Chưa có live final-answer adjudication hoặc quality acceptance. Các kiểm tra archive và authority trên snapshot hiện hành dùng đọc nội bộ và scripted provider. Chúng chưa bao phủ graph fixture cô lập có duplicate stored edge, intermediate/destination trái quyền, chain cross-source và null-scope được chèn có chủ đích. Chưa nghiệm thu cancellation toàn request. Không đổi production graph để tạo ca kiểm thử.

## File xóa theo Git diff có nhận diện rename
- backend/src/soc_graphrag/experimental_graphrag/service.py
- backend/src/soc_graphrag/modules/graph_retrieval/assembler.py
- backend/src/soc_graphrag/modules/graph_retrieval/executor.py
- backend/src/soc_graphrag/modules/graph_retrieval/models.py
- backend/src/soc_graphrag/modules/graph_retrieval/planner.py
- backend/src/soc_graphrag/modules/graph_retrieval/service.py
- backend/src/soc_graphrag/modules/graph_retrieval/validator.py
- backend/src/soc_graphrag/modules/graphrag/business_evaluation.py
- backend/src/soc_graphrag/modules/graphrag/output_diagnostics.py
- backend/src/soc_graphrag/modules/graphrag/prompts.py
- backend/src/soc_graphrag/modules/graphrag/query_understanding.py
- backend/src/soc_graphrag/modules/graphrag/validator.py
- backend/src/soc_graphrag/modules/investigation/__init__.py
- backend/src/soc_graphrag/modules/investigation/evaluator.py
- backend/src/soc_graphrag/modules/investigation/hypothesis_generation.py
- backend/src/soc_graphrag/modules/investigation/investigation_seed.py
- backend/src/soc_graphrag/modules/investigation/models.py
- backend/src/soc_graphrag/modules/investigation/objective_builder.py
- backend/src/soc_graphrag/modules/investigation/playbooks.py
- backend/src/soc_graphrag/modules/investigation/service.py
- backend/src/soc_graphrag/modules/response_generation/__init__.py
- backend/src/soc_graphrag/modules/response_generation/models.py
- backend/src/soc_graphrag/modules/response_generation/service.py

## Kiểm thử đã chạy

- 143 test đạt từ sáu suite shared Data Access, Graph Query, Evidence Retrieval, Evidence Inspector, Graph Explorer và KG08R4 canonical rules.
- Endpoint Workspace mặc định chạy trên Neo4j thật với scripted provider. U30 exact count 7, U16 partial giữ 41 HTTP Event, U23 giữ 3 cạnh đồ thị và stage trace, U40 giữ sáu SSH Event, U20 ablation giữ ba cặp canonical ở lượt bổ sung. Citation evidence resolves, follow-up provider failure giữ bảng trước đó.
- Archive trả normalized và raw cho grant hợp lệ. Hết hạn, token bị sửa, sai record, sai digest, ngoài thời gian, scope rỗng và cross-origin đều trả 403. Chỉ lưu status trong kết quả archive.
- Expired request và ngân sách đọc cạn trả PARTIAL và không phát evidence mới. Frozen synthesis guard suite năm ca đạt. Frontend typecheck và ESLint trên GraphRAG cùng EvidenceInspector đạt.
- Các ca GraphRAG lịch sử phụ thuộc implementation đã xóa không nằm trong 143 test. Trace collection toàn bộ được giữ riêng.

## Runtime giữ lại trong phạm vi đếm
- backend/src/soc_graphrag/api/graphrag.py
- backend/src/soc_graphrag/modules/graph_retrieval/__init__.py
- backend/src/soc_graphrag/modules/graph_retrieval/graph.py
- backend/src/soc_graphrag/modules/graph_retrieval/inspector.py
- backend/src/soc_graphrag/modules/graph_retrieval/retrieval.py
- backend/src/soc_graphrag/modules/graph_retrieval/storage.py
- backend/src/soc_graphrag/modules/graphrag/__init__.py
- backend/src/soc_graphrag/modules/graphrag/archive.py
- backend/src/soc_graphrag/modules/graphrag/context.py
- backend/src/soc_graphrag/modules/graphrag/graph_retrieval/__init__.py
- backend/src/soc_graphrag/modules/graphrag/models.py
- backend/src/soc_graphrag/modules/graphrag/query_models.py
- backend/src/soc_graphrag/modules/graphrag/query_understanding/__init__.py
- backend/src/soc_graphrag/modules/graphrag/response_generation/__init__.py
- backend/src/soc_graphrag/modules/graphrag/runtime.py
- backend/src/soc_graphrag/modules/graphrag/service.py
- backend/src/soc_graphrag/modules/graphrag/workspace.py
- backend/src/soc_graphrag/modules/knowledge_graph/retrieval_rules_v21.py
- backend/src/soc_graphrag/modules/knowledge_graph/retrieval_v21.py
- backend/src/soc_graphrag/modules/knowledge_graph/runtime_retrieval_v21.py
