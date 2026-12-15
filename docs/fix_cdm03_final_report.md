# FIX-CDM.03 – Final Integration & Regression

**Kết luận PASS.** Lượt end-to-end thực tế đạt mục tiêu 131 normalized events và 131 graph records. Sau lượt full backend, ba ca có kỳ vọng lỗi thời đã được sửa và chạy lại đúng phạm vi bị ảnh hưởng. Cả 1.320 ca backend có kết quả cuối PASS khi tính các lượt chạy lại.

## Kết quả end-to-end

**PASS.** Simulator → HTTP Gateway → Kafka 4.3.2 → Raw Worker → Normalization Worker → Toolkit thật → SQLite 3.54.1 → Neo4j 5.26.34 Community. Lượt chạy dùng đúng tập RussellMitchell của FIX-CDM.02, với 135 records qua Simulator và hai Ansible snapshots qua cùng HTTP Gateway. Không cấp attestation độc lập hoặc trusted time cho lượt này.

| Nguồn | Raw archive | READY / đã lưu | Toolkit | Có thời gian | Thiếu thời gian | Graph records |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| Suricata | 100 | 100 | 100 `VALID` | 100 | 0 | 100 |
| OpenSSH | 29 | 29 | 29 `INVALID`, chỉ thiếu `time` | 0 | 29 | 29 |
| Ansible | 8 | 2 | 2 `VALID` | 2 | 0 | 2 |
| **Tổng** | **137** | **131** | **102 `VALID`, 29 `INVALID`** | **102** | **29** | **131** |

- Simulator nhận 135 HTTP/Kafka acceptances, 0 failed, 0 unconfirmed và 0 retry. Sáu Ansible fragments dừng tại Parser với `INVALID_RECORD_STRUCTURE`. Có 131 processing units `COMPLETED / READY` và 6 `FAILED / NOT_EVALUATED`.
- Cả 29 OpenSSH có `event_time` NULL. JSON payload vắng `time`, report Toolkit giữ đúng lỗi `validation_attribute_required_missing` tại `time` và Neo4j ghi `time_kind=unknown` mà không tạo `record_time`.
- Retry cùng message ID không tạo raw hoặc normalized event mới. Payload xung đột được quarantine. Có 139 receipts gồm 137 `ARCHIVED`, 1 `DUPLICATE` và 1 `QUARANTINED`. Committed offsets cuối là `{0: 139, 1: null, 2: null}`. Request trả 401 và 403 giữ nguyên Kafka high watermarks lẫn SQLite counts.
- Handoff đọc đủ 131 events qua 8 trang. Neo4j có 395 node nghiệp vụ, 1 ownership marker và 266 relationships. Graph ghi 129 activity events, gồm 100 network và 29 authentication, cùng 2 inventory records có observations. Kiểm chứng đủ 131 đường dẫn graph record → normalized SQLite → ordered raw references → raw bytes và digest. Audit xác nhận 131 projections. Lượt sync lặp chọn 0 item và job dùng pin cũ bị chặn bằng `INCOMPATIBLE_JOB_PIN`.

## Bản sửa và phạm vi

- Đối chiếu thay đổi có sẵn trong `normalization/mapping/service.py` và `normalization/mapping_input/source_context.py` với FIX-CDM.02. Mapping Service chấp nhận producer được nhận diện từ source profile, parser và semantic rule hợp lệ. Đây là nhận diện phục vụ mapping. Evidence sidecar vẫn để trống attribution references khi không có attestation độc lập.
- Sửa `normalization/pipeline.py` để chặn approval lưu trữ bị resolver báo là không hợp lệ hoặc mâu thuẫn về scope, parser hoặc raw. Diagnostic được giữ và xử lý dừng trước Mapping, Toolkit và storage. Approval vắng mặt hoặc ngoài hiệu lực giữ đường nhận diện theo source/parser. Test trực tiếp kiểm raw reference, input digest, parser mismatch, semantic mismatch và explicit attestation.
- Cập nhật backend tests cho migration 0007, OpenSSH mapping `0.1.1`, evidence policy `1.1.0`, producer recognition và ngoại lệ CDM khi chỉ thiếu `time`. Các ca kiểm tra upstream failure vẫn đưa đầu vào thiếu trường bắt buộc hoặc producer chưa được nhận diện. Các ca graph kiểm đúng account occurrence, time chưa xác định, compatibility pin, sync và re-projection. Production Entity Resolution được giữ nguyên.
- Cập nhật `scripts/verify-data-pipeline.py` để chạy workload 137 raw records trên cùng SQLite đến Neo4j qua `--graph-uri`. Tái sử dụng `verify-graph-projection.py` cho graph readback và cập nhật oracle của `verify-entity-extraction.py`, `verify-entity-resolution.py` cùng các verifier mapping, event builder, normalization worker, raw consumer và source adapter.

| Nhóm | File đã sửa |
| --- | --- |
| Migration và raw | `backend/tests/test_payload_decoder.py`, `test_raw_persistence.py`, `test_source_persistence.py`, `scripts/verify-raw-consumer.py`, `verify-source-adapter.py` |
| Mapping và validation | `backend/tests/test_mapping_config_registry.py`, `test_mapping_input_builder.py`, `test_mapping_input_integration.py`, `test_mapping_runtime_integration.py`, `test_event_builder_service.py`, `test_event_builder_integration.py`, `test_validation_gate.py`, `scripts/verify-mapping-configs.py`, `verify-mapping-input.py`, `verify-mapping-runtime.py`, `verify-event-builder.py` |
| CDM Core regression | `backend/tests/cdm_core/test_mapping_runtime.py`, `test_event_builder.py`, `test_processing_decision.py`, `test_toolkit_adapter.py`, `test_toolkit_cli_integration.py` |
| Worker và Knowledge Graph | `backend/src/soc_graphrag/modules/normalization/pipeline.py`, `backend/tests/test_normalization_worker.py`, `test_runtime_attribution.py`, `test_graph_synchronization.py`, `test_graph_sync_recovery.py`, `scripts/verify-normalization-worker.py`, `verify-data-pipeline.py`, `verify-entity-extraction.py`, `verify-entity-resolution.py`, `verify-graph-projection.py` |

## Regression và giới hạn

- Full backend pytest một lượt với dữ liệu RussellMitchell, Toolkit thật và fixture Neo4j thật ghi 1.317 PASS, 3 FAIL, 786 subtests PASS và 0 ERROR. Lượt chạy gồm unit tests dùng fixture hoặc mock và các integration tests kết nối dịch vụ thật. Cảnh báo Starlette TestClient đã có từ baseline.
- Ba lỗi thuộc kỳ vọng kiểm thử. Verifier resolution chờ `SCOPE_EVIDENCE_MISSING` cho IP OpenSSH không có thời gian, trong khi diagnostic thực tế là `TIME_EVIDENCE_MISSING`. Hai ca migration vẫn chờ catalog dừng ở 0006. Ca recovery nay kiểm riêng V5 → V6 và V6 → V7, gồm bảo toàn confirmed fingerprint, intent `COMMIT_UNKNOWN`, FK, integrity và rerun.
- Chạy lại đúng ba ca sau sửa và đạt 3/3. Ca projection dùng Neo4j và Toolkit thật. Hai ca migration dùng SQLite tạm và fixture graph. Các chỉnh sửa sau lượt full giới hạn ở test và oracle verifier. Kết quả cuối gồm 1.320/1.320 ca PASS khi tính ba ca chạy lại và 786 subtests PASS từ lượt full.
- Ruff lint, uv lock và Git whitespace check đạt. Ruff format đạt trên phạm vi file được định dạng trong đợt sửa. Kiểm tra format toàn repository vẫn báo 54 file như FIX-CDM.02. Hạn chế hiện hành của graph là 262 EntityRefs chưa resolve khi dùng identity policy trống.
- Không còn blocker cho phạm vi nghiệm thu này. DB SOC được giữ nguyên. HEAD vẫn là `d8b79cfc3d9861bfda22f1770bc4ea71eca208d0` và Git index rỗng. Kafka topic, group và các container test được dọn sau lượt chạy.

## Lệnh nghiệm thu

Chạy tại `D:\soc-graphrag`. Kafka và Neo4j chạy từ image cục bộ trong container disposable, dùng cổng loopback riêng. Graph schema được khởi tạo trên instance Neo4j thử nghiệm với `scripts/init-graph-schema.py --database neo4j --apply`. Verifier bật draft mappings tường minh và dùng schema OCSF 1.7.0, Toolkit CLI v0.9.0 đúng pin. Simulator chạy bằng Python environment riêng của nó.

```powershell
$sample = 'D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl'
$archive = 'D:\CDM5\russellmitchell_no-pcaps.zip'
backend/.venv/Scripts/python.exe -X faulthandler -B -u scripts/verify-data-pipeline.py `
  --simulator 'D:\soc-log-replay-simulator' --sample "$sample" --archive "$archive" `
  --broker "$broker" --graph-uri "$graphUri" --rate 30 --allow-draft

$env:SOC_TEST_GRAPH_SCHEMA_NEO4J = '1'
$env:SOC_TEST_RUSSELL_SAMPLE = $sample
$env:SOC_TEST_RUSSELL_ARCHIVE = $archive
backend/.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider backend/tests --tb=short -ra
backend/.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider backend/tests/test_graph_projection_integration.py::test_real_dataset_projection --tb=short -ra
backend/.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider `
  backend/tests/test_graph_sync_recovery.py::test_migration_0006_preserves_confirmed_state_and_legacy_unknown_intent `
  backend/tests/test_graph_synchronization.py::test_upgrade_from_0004_and_atomic_membership_constraints --tb=short -ra
backend/.venv/Scripts/ruff.exe check --no-cache backend scripts
uv lock --project backend --check --offline --no-cache
git -c core.safecrlf=false diff --check
```
