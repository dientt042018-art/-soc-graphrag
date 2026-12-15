# FIX.04 – Time Context Integration & Simplification

## Kết quả kiểm chứng

**PASS cho luồng FIX.04 trên dịch vụ thật.** Simulator phát 135 log. Hai Ansible snapshots bổ sung qua cùng HTTP Gateway đưa tổng lên 137 raw records. Kafka 4.3.2, OCSF Toolkit 0.9.0, SQLite tạm và Neo4j 5.26.34 Community xử lý cùng workload.

| Nguồn | Raw archive | Normalized READY, có `time` | Toolkit `VALID` | Graph records |
| --- | ---: | ---: | ---: | ---: |
| Suricata | 100 | 100 | 100 | 100 |
| OpenSSH | 29 | 29 | 29 | 29 |
| Ansible | 8 | 2 | 2 | 2 |
| **Tổng** | **137** | **131** | **131** | **131** |

- Verifier tính lại từng timestamp OpenSSH từ tiền tố syslog gốc cùng `year` và `utc_offset` đã archive, rồi so khớp 29/29 giá trị ở JSON, SQLite và Neo4j. Verifier đối chiếu `time_context` trên Kafka, receipt và RawRecord, trace về tệp facts, cùng raw bytes và SHA-256. Các bản ghi thiếu metadata vẫn được archive. Test ca OpenSSH thiếu metadata xác nhận mapping dừng ở `MISSING_DATA` và chưa gọi Toolkit hoặc lưu normalized event.
- Sáu Ansible fragments đi qua Structured Parser đã giản lược ở FIX.02 và dừng tại Mapping với `REQUIRED_TARGET_MISSING`. Hai snapshot đủ dữ liệu vẫn có thời gian từ facts gốc. Cả 100 Suricata vẫn chuẩn hóa được timestamp gốc.
- Replay cùng message ID tạo một receipt duplicate và một receipt quarantine cho payload xung đột, không tăng raw hoặc normalized event. Test SQLite riêng xác nhận đổi hoặc bỏ `time_context` với cùng message ID và raw bytes cũng là conflict. Graph sync lại chọn 0 item. Kiểm tra trace từ graph về đủ 131 raw references đạt. Các container và tệp SQLite thử nghiệm được dọn.

## Nguồn Time Context

`dataset.yaml` ghi khoảng mô phỏng từ 21 đến 25 tháng 1 năm 2022. Đối chiếu `year`, `tz`, `tz_offset` và `iso8601` trong `gather/<host>/facts.json` xác nhận cả năm máy có năm 2022, `tz=UTC`, `tz_offset=+0000` và `iso8601` dùng `Z`. Pack chuẩn hóa cách viết offset thành `+00:00` và lưu `source_ref` của từng máy.

| Host | OpenSSH records |
| --- | ---: |
| `davey_mail` | 9 |
| `inet-dns` | 7 |
| `intranet_server` | 3 |
| `mail` | 3 |
| `morris_mail` | 7 |

Giả định của pack là cấu hình năm và offset trong facts áp dụng cho tập log đã chọn của cùng máy, kể cả log nằm ngoài khoảng scenario. Các timestamp OpenSSH thực tế trải từ `2022-01-20T11:19:24Z` đến `2022-01-25T07:02:45Z`. `iso8601` của facts dùng để đối chiếu metadata. Giờ của event đến từ dòng syslog. Pack và manifest được tạo lại sau khi 135 record IDs, vị trí trong archive, payload bytes và raw digests đều khớp từng bản ghi cũ. Pack mới có SHA-256 `2830ab19389ea8c4bc483f91aaafb1c974c6271376ef819e743a7713ec5b10cd`. Hai nhóm `log_type_hint` OpenSSH và Ansible nay dùng các tên định tuyến đã được cập nhật trong script từ FIX.01.

## Luồng thời gian và chính sách

- Trước FIX.04, luồng OpenSSH thường thiếu context. Caller nội bộ có thể cấp `TemporalAttestation`, rồi Builder phân tích lại syslog và xử lý timezone trước khi Mapping chuyển đổi. Candidate OpenSSH thiếu thời gian có thể lưu theo ngoại lệ cũ với report Toolkit `INVALID`.
- Sau FIX.04, metadata tùy chọn theo `ExternalMessage` → Kafka envelope → receipt và RawRecord → Builder → `TrustedTimeContext` → `syslog_to_epoch_ms`. Builder gắn `TimeEvidence` với raw ID/digest và tham chiếu facts. `TrustedTimeContext` vẫn là contract input của Mapping Engine. `TimeEvidence` giữ lineage cho Quality Gate. `TemporalAttestation` và `BuildContext` còn phục vụ caller nội bộ có IANA zone/fold hoặc collection snapshot, với kiểm tra scope và nguồn evidence.
- Đã bỏ việc Builder phân tích lại tháng, ngày, giờ syslog, dựng lại các candidate thời gian DST và kiểm khả năng tra cứu IANA zone. Mapping Engine thực hiện các bước đó. Builder vẫn kiểm provenance của evidence nội bộ và xử lý mâu thuẫn giữa metadata raw với context caller. Đường Ansible collection fallback vẫn kiểm mâu thuẫn với thời gian có trong snapshot.
- OpenSSH mapping `0.1.2` yêu cầu `time`, `user.name` và `src_endpoint.ip`. Digest LF là `0d91cd0af49d570156a726f9f00f134b1b1d864a9ac5a85240ea0195ea49bc81` và digest CRLF là `d7974208052ef2334350cd90a9578fd7a7df73eeb9c75a661cc2ef4e7fc4907f`. Bỏ `allows_unknown_event_time`, `OCSF_TIME_MISSING_CDM_ALLOWED` và nhánh nới lỏng time ở Event Builder. Evidence policy OpenSSH và Processing Decision policy tăng lên `1.2.0`.
- Migration 0008 bổ sung cột context và điều kiện cho bản ghi normalized mới. Migration runner cho phép `quick_check` chỉ đọc mà SQLite dùng khi `ALTER TABLE` trên bảng STRICT. Các migration đã có giữ nguyên. Graph giữ pin đọc bản ghi lịch sử OpenSSH `0.1.1`, còn `0.1.2` yêu cầu thời gian. Graph Schema và `syslog_to_epoch_ms` được dùng hiện trạng.

## File thay đổi

- **Simulator** `scripts/prepare-dataset.py`, `backend/src/log_replay_simulator/modules/catalog/models.py`, `backend/src/log_replay_simulator/infrastructure/http/contracts.py`, `resources/contracts/ingestion-v1.md` và `resources/datasets/russellmitchell-sample/{records.jsonl,manifest.json}`.
- **SOC runtime** `modules/acquisition/contracts.py`, `modules/raw_ingestion/{models,repository}.py`, `modules/normalization/mapping_input/{builder,evidence,models}.py`, `cdm_core/mapping_engine/{evidence_quality,event_builder,processing_decision,schema_checks}.py`, `modules/normalized_storage/service.py`, `modules/knowledge_graph/extraction/{profiles,service}.py`, migration runner và `0008_ingestion_time_context.sql`. Đường dẫn module tương đối với `backend/src/soc_graphrag/`. Cấu hình OpenSSH nằm tại `resources/mapping_configs/linux_auth/ssh_login_accepted.yaml`.
- **SOC verification** `scripts/verify-{data-pipeline,source-adapter,raw-consumer,mapping-runtime,mapping-configs,event-builder,entity-extraction,entity-resolution,graph-projection}.py`. Fixtures và assertions liên quan trong `backend/tests/` cập nhật HTTP/Kafka contract, raw persistence, migration, mapping, validation và Graph pin. `README.md` ghi trường mới cho client.
- **SOC tests** Thay đổi fixtures hoặc kỳ vọng trong `test_ingestion_contracts.py`, `test_raw_persistence.py`, `test_source_persistence.py`, `test_payload_decoder.py`, `test_parser_integration.py`, `test_normalized_storage.py`, `test_normalization_worker.py`, `test_runtime_attribution.py`, `test_mapping_input_builder.py`, `test_mapping_input_integration.py`, `test_mapping_config_registry.py`, `test_mapping_runtime_integration.py`, `test_event_builder_integration.py`, `test_validation_gate.py`, `test_graph_sync_recovery.py`, `test_graph_synchronization.py` và ba file `cdm_core/test_{mapping_runtime,processing_decision,toolkit_cli_integration}.py`.
- Không xóa file. Các thay đổi đang có trong hai workspace, gồm `gather/` ở Simulator, được bảo toàn. Các database chính không tham gia lượt chạy.

## Regression và giới hạn

- Simulator full pytest **73 PASS**. Bộ SOC gồm ingestion contracts, raw/source/normalized persistence, CDM mapping, processing decision, Toolkit CLI và hai ca migration **236 PASS, 74 subtests PASS**. Các lượt tập trung bổ sung đạt 11 ca Builder, 3 ca Validation Gate, 1 ca pipeline thiếu thời gian, 3 ca đối chiếu pack/registry và 9 ca mapping ba nguồn. Ca Toolkit CLI gọi binary đã pin. Các unit tests có dùng mock cho nhánh từ chối và một số thao tác persistence.
- Lượt mở rộng trên năm module test Mapping Input, Registry, Mapping Runtime và Event Builder còn **65 PASS, 33 FAIL**. Các ca còn lỗi gồm fixture kỳ vọng producer attestation cũ, test sửa điều kiện phân loại Suricata đã được bỏ và verifier archive attribution opt-in vẫn đòi semantic rule mà Structured Parser đã giản lược. Luồng FIX.04 dùng source metadata và đã qua nghiệm thu thật. Chưa nghiệm thu toàn suite hiện tại.
- `verify-mapping-configs.py` chạy trên pack và archive thật đạt. Ruff lint hai repo, `uv lock --check` ở SOC và Git diff whitespace check đạt. Các điều kiện vận hành là dùng Simulator pack mới và áp dụng migration 0008 cho database được chọn trước khi thu nhận metadata thời gian.
