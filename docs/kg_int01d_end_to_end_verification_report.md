# KG.INT.01D — Báo cáo nghiệm thu End-to-End

**PASS ngày 17/12/2026.** Đã chạy hết quy trình trên Kafka, SQLite và Neo4j hiện có. Sau khi khởi động lại Neo4j, báo cáo readback của 266 event khớp từng byte với báo cáo trước restart. Dữ liệu chính đã được giữ lại cho GraphRAG.

## Preflight và provision

- Kafka CLI và `KafkaAdmin` cùng xác nhận cluster `iUyD7dyN3UOAXB2QC3B_QA`, topic `soc.raw.logs.v1`, incarnation `uIYZDY5oT7Gu-98CN3fDFQ`. Ba partition đều trống và chưa có offset đã commit khi bắt đầu. Raw Consumer được cấu hình bằng ID này.
- SQLite có đủ migration 0001–0010. Neo4j chính 5.26.34 Community có đúng catalog v2.1 với 15 constraint và 19 managed index ONLINE. Graph và archive đều trống ở preflight.
- Đã tạo 17 nguồn, 17 binding và áp dụng 17 scope DS.02. Giữ nguyên 3 nguồn và binding ban đầu, tổng cuối là 20 nguồn và 20 binding. Hai backup do script provision tạo đã được xác minh.
- Dùng DS.02 Development thật, SSH time pack gốc của Simulator và audit FIX.06F đúng SHA-256. Ruff và Git whitespace check đạt. Dùng lại baseline FIX.07A đã nghiệm thu với 1.591 PASS, 61 FAIL, 61 ERROR, 13 SKIP và 803 subtest PASS. Danh sách 122 lỗi vẫn được giữ trong JSON. Không chạy lại regression trong lượt resume.

## Replay và recovery

| Giai đoạn | Kết quả thực tế |
| --- | --- |
| Replay đầu | 265 HTTP 202, 265 raw record, 265 normalized event READY, 265 graph event đã ACK. |
| Replay bổ sung | 1 HTTP 202 cho Flow giữ lại. Archive và normalized storage tăng lên 266. |
| Controlled process exit và resume | Helper trả mã 86 sau Neo4j commit và readback, trước SQLite ACK. Audit có 265 confirmed, 266 present, 1 pending, không có finding. Resume cùng job trả `PROJECTED/UNCHANGED` với đúng fingerprint, đưa tổng lên 266 ACK và 0 pending. |
| Gửi lại message | 1 HTTP 202, thêm đúng một receipt `DUPLICATE`. Vẫn có 266 raw record, 266 normalized event, 266 graph event và 0 quarantine. Graph job chọn 0 item và hoàn tất. |
| Restart Neo4j | Cùng container, cùng database ID, trạng thái healthy. Audit trước và sau restart khớp từng byte. |

Gateway và cả hai worker đã hoàn tất shutdown trước restart. Raw Consumer và Normalization Worker thoát mã 0. Uvicorn ghi nhận hoàn tất application shutdown rồi phát lại tín hiệu Ctrl+Break trên Windows, với mã thoát 3.

## Kết quả cuối

- SQLite `quick_check` trả `ok`. OCSF Toolkit cho **256 VALID** và **10 VALID_WITH_WARNINGS**. Cả 266 event đạt READY. Tổng 267 receipt gồm 266 `ARCHIVED` và 1 `DUPLICATE`.
- Kafka đã commit offset **13, 101, 153** lần lượt ở partition **0, 1, 2**. Mỗi offset khớp log end của partition tương ứng.
- Neo4j giữ **266 Event, 66 Entity, 437 relationship, 1 marker**, với 24 fallback occurrence và 9 Event cô lập. ID và fingerprint của toàn bộ 265 Event ban đầu giữ nguyên.
- RuntimeEvidenceReader kiểm chứng exact readback, phân trang, lọc, traversal và các truy vấn tương quan trên 60 seed. Entity ID, relationship ID sau khi quy đổi lineage và tập match khớp FIX.06F. EC.01 **9/9**, EC.02 **22/22**, EC.03-O **6/6** ứng viên quan sát. EC.03, EC.04 và EC.05 vẫn BLOCKED.
- Target `60a50675-09bb-453e-9d62-1025f7c16aff`, database ID `D3476FF96A48F1AA899E368362DEEEBFAB68D9564D41DF714E5EB9924034ADC1`.
- Job đầu `5543a7b6-f57a-46df-9412-133c9ec2782b`, job bổ sung `332fa6e5-8182-4075-8cae-1bee0ca7bfc8`, job rỗng `eaadb3d3-8c61-4e48-bc8f-454a8ba83f3e`. Cả ba `COMPLETED`. Không sửa module đã nghiệm thu, reset Kafka offset, tạo container mới hoặc commit.

## Bằng chứng

- HTTP receipt ledger [lô đầu](kg_int01d_initial_http.jsonl), [bổ sung](kg_int01d_incremental_http.jsonl), [gửi trùng](kg_int01d_duplicate_http.jsonl).
- Archive audit [265 record](kg_int01d_initial_archive.json), [266 record](kg_int01d_full_archive.json), [sau khi gửi trùng](kg_int01d_duplicate_archive.json).
- Recovery [trạng thái job trước ACK](kg_int01d_incremental_pre_ack_job.json), [target trước ACK](kg_int01d_pre_ack_target_audit.json), [trạng thái sau resume](kg_int01d_incremental_resumed_job.json).
- Graph readback [lô đầu](kg_int01d_initial_graph.json), [bổ sung](kg_int01d_incremental_graph.json), [trước restart](kg_int01d_final_graph.json), [sau restart](kg_int01d_restart_graph.json).
- [Kiểm kê database cuối](kg_int01d_final_database_inventory.json), [kiểm chứng container](kg_int01d_neo4j_restart_container.json) và [JSON nghiệm thu tổng hợp](kg_int01d_end_to_end_verification.json).
