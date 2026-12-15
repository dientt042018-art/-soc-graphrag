# INT.08C.2 – Entity Resolution Implementation

**Algorithm Acceptance: PASS.** Resolver, policy pins, synthetic cross-source fixture và oracle dữ liệu thật đạt yêu cầu.

**Real-world Cross-source Linkage Acceptance: BLOCKED.** RussellMitchell hiện có 0 IP overlap giữa hai nguồn READY. Các bằng chứng hiện có chưa xác minh network scope ở thời điểm hoạt động hoặc issuer UID cho Device. Trước INT.08F, cần workload thật có địa chỉ chung và policy scope được phê duyệt với evidence phủ role, vantage và thời điểm quan sát. [Khảo sát INT.08C.1](int08c1_identity_scope_review_report.md)

## Schema, extraction và interface

- Graph Schema giữ `graph_schema_version=1.0.0`, `identity_version=1` và DDL hiện có. Projection contract tăng lên `1.1.0` do thêm `inventory_address` tại `/device/ip`, ordinal `0`, kind IPAddress. Device subject và Observation ở `/device` giữ nguyên vai trò, ID và tham chiếu. Hai extraction profiles lên `1.1.0`.
- `ExtractionResult` giữ `payload_sha256` cùng references hiện có. Flow giữ OCSF enum `0`, `1`, `2`, `99` và sibling string có locator riêng. Missing khác `0` và `null`. Sai kiểu hoặc caption mâu thuẫn được ghi diagnostics, giữ lại participant có IP hợp lệ. OCSF scope là observed hint. KG `network_scope_id` đến từ chính sách đã xác minh.
- `load_policy_snapshot(...)` kiểm approved manifest SHA-256, JSON có unique keys, policy/version pins, immutable Source Registry binding pins và evidence bytes/locators. Operator cung cấp digest phê duyệt qua trust boundary và chịu trách nhiệm xác minh nội dung assertion. `occurrence_binding` gắn raw UUID/digest và normalized payload digest/locator/value. `verified_domain` dùng approved vantage, role và selector hữu hạn theo interface hoặc IP/CIDR. Policy được chọn theo event time, cả flow interval khi có, và approval tại `as_of` cố định.
- `prepare_policy_context(handoff, snapshot, reader.get_raw_record)` dùng `RawRepository.read()` để đối chiếu raw bytes, IDs, digest và source snapshot theo ordinal. Raw/storage failure giữ loại lỗi riêng với `UNRESOLVED`. `resolve_entities(handoff, extracted, context)` là hàm thuần, đối chiếu lại extraction với normalized bytes. Nó loại bỏ placeholder và địa chỉ đặc biệt theo policy P0, gom assertions theo typed canonical key và đòi coverage trên tất cả raw references. Hai policy cùng key giữ cả hai căn cứ. Hai key có căn cứ dẫn đến `AMBIGUOUS`.
- `ResolutionResult` giữ provenance cấp record và ordered decisions. `IPAddressIdentity` mang environment, namespace, scope, family, IP và ID. `EndpointIdentity` mang port/protocol và companion `IPAddressIdentity`. `DeviceIdentity` mang UID theo đúng casing issuer, environment và namespace. Provisional scope chưa phân giải được giữ bằng diagnostics, evidence và competing supports nếu có. INT.08D nhận inputs đã pin để tạo materialized graph và dùng companion address cho `HAS_ADDRESS`. [Contract và ví dụ kiểm thử](int08c_identity_scope_design.md)

## Kiểm chứng RussellMitchell với Toolkit thật

Verifier tái sử dụng Normalization Worker và extraction oracle trên **SQLite tạm** với Toolkit CLI v0.9.0, draft opt-in và runtime producer approvals. Identity policy snapshot của lượt này rỗng, có digest `2af36d73535c830a0188d2bdf9ea8fe328c10677eeb689016094971d1aebd7d7`. Trong 137 raw records, 29 OpenSSH HOLD và 6 Ansible fragments FAILED nằm ngoài handoff.

| Nguồn | READY | Endpoint | IPAddress | Device | Observations | RESOLVED | UNRESOLVED | AMBIGUOUS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Suricata | 100 | 192 | 8 | 0 | 0 | 0 | 200 | 0 |
| Ansible | 2 | 0 | 2 | 2 | 2 | 0 | 4 | 0 |
| Tổng | 102 | 192 | 10 | 2 | 2 | 0 | 204 | 0 |

204 quyết định có diagnostics. `SCOPE_EVIDENCE_MISSING` có 198, `DEVICE_UID_MISSING` có 2 và `SPECIAL_ADDRESS` có 4 multicast occurrences. Đối chiếu bằng công thức v1 độc lập cho thấy 202 occurrence cũ giữ ID trên cùng normalized handoff. Hai inventory address refs mới khác nhau và không trùng các ref cũ. Hai lần duyệt cùng handoff và snapshot cho kết quả giống nhau. SQLite logical snapshot giữ nguyên. Canonical targets và verified cross-source links đều bằng 0. Audit coverage chạy lại trên profile `1.1.0` ghi nhận 12 IPv4, 5 IPv6, 92 transport tuples duy nhất và 0 IP overlap.

## Synthetic cross-source và baseline comparison

Fixture có ground truth dùng một flow Endpoint với port `0` và một inventory address cùng IP đã xác minh. Companion của Endpoint và inventory address có cùng IPAddress key, còn ref IDs khác nhau. Khi scope khác hoặc thiếu evidence, fixture không tạo liên kết đã xác minh. Device subject vẫn `UNRESOLVED` vì thiếu UID.

So sánh nhỏ dùng sáu occurrence cùng kind IPAddress. Có 10 pairs được gắn nhãn và 5 pairs UNKNOWN nằm ngoài precision/recall. Ground truth gồm collision giữa hai scope trong cùng environment, collision giữa environments và một match thật mà resolver thiếu evidence ở một phía. Coverage tính trên đủ sáu occurrence.

| Cách so khớp | TP | FP | FN | Precision | Recall | False merge | False split | Missed by abstention | Coverage |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| ER-M1 · Typed exact value | 3 | 7 | 0 | 30% | 100% | 7 | 0 | 0 | 6/6 |
| ER-M2 · Exact trong environment | 3 | 3 | 0 | 50% | 100% | 3 | 0 | 0 | 6/6 |
| ER-M3 · Evidence-aware scope | 1 | 0 | 2 | 100% | 33,3% | 0 | 0 | 2 | 4/6 |

Hai FN của ER-M3 đều do thiếu bằng chứng, chưa có kết luận tách hai identity đã phân giải. Các tỷ lệ trên áp dụng cho fixture có nhãn. RussellMitchell chỉ có oracle coverage và diagnostics vì thiếu ground truth identity đầy đủ.

## Verification và file thay đổi

| Kiểm tra | Kết quả |
| --- | --- |
| Unit/contract Entity Resolution | 47 PASS, gồm synthetic cross-source và ER comparison |
| Entity Extraction và Graph Schema local tests | 90 PASS. Full regression có ca Neo4j tạm. |
| Real resolution verifier và extraction oracle | PASS với Toolkit và SQLite tạm |
| Audit identity coverage cập nhật | PASS trên cùng dataset, Toolkit thật và SQLite tạm |
| Full backend regression | 1.283 PASS, 786 subtest PASS, 0 FAIL, 0 SKIP. Có một cảnh báo deprecation từ Starlette TestClient. Fixture RussellMitchell và Neo4j Community tạm được bật trong lượt này. |
| Ruff check và format trên các file liên quan | PASS |

- Thêm `modules/knowledge_graph/resolution/{__init__,models,policy,service}.py`, `backend/tests/test_entity_resolution.py` và `scripts/verify-entity-resolution.py`.
- Cập nhật `schema.py`, `extraction/{models,profiles,service}.py`, `test_entity_extraction.py`, `test_graph_schema.py`, `verify-entity-extraction.py` và `audit-identity-coverage.py`. Kết quả nghiệm thu lịch sử INT.08B vẫn được ghi trong báo cáo gốc.
- Cập nhật Graph Schema, thiết kế INT.08C và roadmap. Checkpoint dừng ở Python handoff cho projection. Verifier INT.08C.2 sử dụng SQLite tạm và Toolkit. Kafka, Simulator và Gateway nằm ngoài lượt kiểm chứng này.

```powershell
backend\.venv\Scripts\python.exe -B scripts/verify-entity-resolution.py --allow-draft --sample "D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl" --archive "D:\CDM5\russellmitchell_no-pcaps.zip"
backend\.venv\Scripts\python.exe -B -m pytest -q -s backend/tests/test_entity_resolution.py
```
