# Roadmap triển khai SOC GraphRAG

Normalized Storage trong SQLite là điểm bàn giao từ Data Pipeline sang Knowledge Graph. Analyst yêu cầu cập nhật Knowledge Graph khi cần. Mỗi lần cập nhật sẽ chiếu tăng dần các event đủ điều kiện.

| Mốc | Phạm vi |
| --- | --- |
| INT.07H – Knowledge Graph Data Handoff | Đọc normalized event đã commit và đủ graph eligibility theo environment và source. Bàn giao payload đã kiểm định cùng provenance và ordered raw references. |
| INT.07I – Data Pipeline Acceptance | Đã nghiệm thu đường vận hành đến Normalized Storage. Interface INT.07H đã bàn giao đủ 106 eligible event của workload kiểm thử. [Báo cáo INT.07I](int07i_data_pipeline_acceptance_report.md) |
| INT.08 – Knowledge Graph | Xây dựng Graph Schema và Graph Projection trước khi thêm trạng thái đồng bộ. |
| INT.08A.2 – Graph Schema Implementation & Constraints | Contract Python, stable IDs, DDL Community và CLI kiểm tra/khởi tạo tường minh. [Báo cáo INT.08A.2](int08a2_schema_implementation_report.md) |
| INT.08B – Entity Extraction | Hai profile OCSF trích xuất participant occurrences, typed hints và inventory observations từ eligible handoff. [Báo cáo INT.08B](int08b_entity_extraction_report.md) |
| INT.08C.1 – Identity Scope & Resolution Design Verification | Chốt evidence policy, canonical keys và oracle. [Báo cáo INT.08C.1](int08c1_identity_scope_review_report.md) |
| INT.08C.2 – Entity Resolution | Handoff cho projection gồm typed identities và provenance theo policy snapshot. Nghiệm thu thuật toán và liên kết đa nguồn thực được theo dõi riêng. [Báo cáo INT.08C.2](int08c2_entity_resolution_report.md) |
| INT.08D – Graph Projection | Materialize từng record theo transaction, kiểm graph thực tế khi replay và thay canonical target có expected fingerprint. [Báo cáo INT.08D](int08d_graph_projection_report.md) |
| INT.08E.1 – Synchronization State & Incremental Update | Job theo yêu cầu với fixed membership, durable intent và một Neo4j writer cục bộ. [Nghiệm thu INT.08E.1](int08e1_incremental_update_report.md) |
| INT.08E.2 – Recovery & Controlled Re-projection | Resume theo durable intent, retry có ngân sách, compare-and-set re-projection và verify-target read-only. [Nghiệm thu INT.08E.2](int08e2_recovery_reprojection_report.md) |
| INT.08F – Modeling Pattern Comparison | Đo các modeling patterns theo cùng workload và oracle, gồm trade-off của EntityRef, Observation chọn lọc và materialized graph. Trước nghiệm thu CQ.012, bổ sung workload thực có địa chỉ chung cùng policy identity scope được phê duyệt và có bằng chứng phủ observation time. |

Graph Outbox đầy đủ trở thành phương án tùy chọn. Cursor INT.07H chỉ dùng để duyệt trang. INT.08E.1 dùng fixed membership và current projection state theo target/event để log đến muộn vẫn được chọn.

Các mốc này cập nhật phần chuyển tiếp Data Pipeline sang Knowledge Graph của roadmap baseline. [Hồ sơ nghiên cứu và kiến trúc, mục V](SOC_GraphRAG_Tong_hop_Nghien_cuu_va_Kien_truc.docx) · [Thiết kế INT.07](int07_design.md)
