# Git baseline đến INT.10B

## Phạm vi

Branch fix05b-parser bắt đầu tại 33c23610b91f0c6f1c4140517c6527127eb97f4c. Index ban đầu trống. Khoanh vùng 23 tracked modifications đã có, thay đổi .gitignore, 55 file backend/test mới, 22 script, 9 tài nguyên/fixture, 7 file frontend/vendor, 46 tài liệu Markdown và 13 dữ liệu kiểm chứng đã rà soát. Báo cáo này là file thứ 177 trong commit.

Giữ lại tài nguyên được dùng bởi test và CLI, gồm fixture kỹ thuật và nghiệp vụ INT.10A, review ledger INT.10A, graph mappings, DDL v2.1 và scope plan DS.02. File lớn nhất trong tập commit là Cytoscape 434.037 byte, có license đi kèm và được Graph Explorer nạp trực tiếp. Tập chọn đã được quét mẫu secret và soát theo loại file. Các mẫu credential trong test được xác nhận là mock và trình kiểm chứng runtime lấy credential từ đối tượng đã cấp trong lúc chạy.

Chỉ thêm rule ignore cho các bản xuất CLI cục bộ. Rule đã kiểm tra riêng với các fixture được giữ. File .env, runtime dưới data/, cache, virtual environment, archive và database vẫn áp dụng ignore hiện có.

## Kiểm thử

- Full backend offline với virtual environment hiện có: 1.955 PASS, 61 FAIL, 61 ERROR, 19 SKIP và 803 subtest PASS. Tất cả 122 FAIL/ERROR khớp node ID và trạng thái của baseline FIX.07A, kể cả khi chuẩn hóa dấu phân cách Windows. Không có lỗi mới hay lỗi đổi trạng thái.
- 19 SKIP gồm 5 test Neo4j thật và 14 test cần sample, archive hoặc DS.02 tùy chọn. Không bật các opt-in này.
- Hồi quy tập trung INT.09–INT.10B: 370 pytest PASS.
- Graph Explorer: 5 Node test PASS. uv lock check offline PASS.
- Verifier offline INT.10A và INT.10B: mỗi bộ 50/50 oracle PASS. INT.10B lập kế hoạch cho 40 ca, chặn đúng 10 ca ranh giới. U36 vẫn có giới hạn về bộ lọc candidate USER_ACCT.
- Staged diff giữ nguyên hai dòng có cảnh báo whitespace sẵn trong retrieval_rules_v21.py và int09c_evidence_retrieval_bundle.md. Không đổi checksum của module đã nghiệm thu.

## File giữ ở local

Không stage dữ liệu nghiên cứu, file credential, database vận hành, raw log storage hay file runtime. Báo cáo vận hành có snapshot từng bản ghi, ledger HTTP, inventory, job status, định danh hạ tầng hoặc traceback chi tiết vẫn ở working tree. Một số live verifier đọc các snapshot cục bộ dưới docs/ khi chạy theo kịch bản cũ. Không thêm ignore cho những đầu vào đó và không dùng chúng để kiểm chứng offline.

tatus --short là bản chụp đầu ra terminal ANSI, 11.845 byte. File vẫn nằm ở working tree ngoài index. Hai file lịch sử tatus và .gitignore copy đã được Git theo dõi từ trước và giữ nguyên.

Output CLI đã ignore gồm compatibility-fix02.json, diagnose-fix04-U07.json, diagnose-fix04-U34.json, offline-fix02.json, offline-fix03.json, docs/offline-fix05-local.json và các cặp smoke-fix02, smoke-fix03, smoke-fix05 ở dạng JSON/Markdown.

### Danh sách file chưa stage và vẫn hiện trong Git status

- `docs/fix06b_event_to_graph_mapping_verification.json`
- `docs/fix06b_mapping_preview_audit.json`
- `docs/fix06c_resolution_preview_audit.json`
- `docs/fix06c_scoped_identity_matching_verification.json`
- `docs/fix06d_direct_graph_projection_verification.json`
- `docs/fix06d_projection_readback_audit.json`
- `docs/fix06e_baseline_sync_traceback.txt`
- `docs/fix06e_sync_readback_audit.json`
- `docs/fix06e_synchronization_recovery_verification.json`
- `docs/fix06f_kg_query_audit.json`
- `docs/fix06f_knowledge_graph_acceptance_verification.json`
- `docs/fix07a_kafka_topic_identity_compatibility_verification.json`
- `docs/fix08a_int09_code_quality_verification.json`
- `docs/int09_integration_verification.json`
- `docs/int09e_graph_explorer_verification.json`
- `docs/int10a_query_understanding_verification.json`
- `docs/kg08_correlation_verification.json`
- `docs/kg08r1_fix_verification.json`
- `docs/kg08r1_verification.json`
- `docs/kg08r3_metadata_handoff_verification.json`
- `docs/kg08r4_event_correlation_verification.json`
- `docs/kg_int01b_database_inventory.json`
- `docs/kg_int01b_schema_scope_integration_verification.json`
- `docs/kg_int01c_synchronization_integration_verification.json`
- `docs/kg_int01d_duplicate_archive.json`
- `docs/kg_int01d_duplicate_http.jsonl`
- `docs/kg_int01d_duplicate_job_status.json`
- `docs/kg_int01d_end_to_end_verification.json`
- `docs/kg_int01d_final_database_inventory.json`
- `docs/kg_int01d_final_graph.json`
- `docs/kg_int01d_full_archive.json`
- `docs/kg_int01d_incremental_graph.json`
- `docs/kg_int01d_incremental_http.jsonl`
- `docs/kg_int01d_incremental_pre_ack_job.json`
- `docs/kg_int01d_incremental_resumed_job.json`
- `docs/kg_int01d_initial_archive.json`
- `docs/kg_int01d_initial_graph.json`
- `docs/kg_int01d_initial_http.jsonl`
- `docs/kg_int01d_initial_job_status.json`
- `docs/kg_int01d_neo4j_restart_container.json`
- `docs/kg_int01d_pre_ack_target_audit.json`
- `docs/kg_int01d_preflight_audit.json`
- `docs/kg_int01d_restart_graph.json`
- `tatus --short`
