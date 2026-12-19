# INT.10C – Báo cáo kiểm chứng Retrieval Execution

**Offline PASS. Runtime PASS trên Neo4j và SQLite Development.** Cả 39 case nghiệp vụ đạt, 10 case bị chặn đúng kỳ vọng và U36 giữ giới hạn typed constraint `USER_ACCT`. U31, U33 và U35 đạt sau khi thêm đường đọc observation chọn lọc theo scope.

## Contract truy xuất observation

Giữ nguyên contract INT.10A và RetrievalPlan INT.10B. INT.09C thêm selector tùy chọn `ObservationSelection(scope, source_id, projection_fingerprint)` cho `GetEvent`. Request mặc định và detail đầy đủ giữ nguyên. Chỉ dùng selector khi đã xác minh Event seed và scope cụ thể thuộc quyền được cấp.

Neo4j lọc identity scope từ truy vấn, trước khi trả thuộc tính occurrence. Đường đọc đối chiếu Event với ACK và projection dựng lại từ archive đã commit. Nó đọc dữ liệu archive của chính Event đã được cấp quyền để kiểm tra lineage, gồm kiểm tra digest của các raw reference. Bundle chỉ trả Event summary, observation thuộc scope và pin provenance. Bước thực thi giữ `observation_scope`. Entity ngoài scope, cạnh vật lý và fallback chưa có scope không có trong bundle. Thiếu Event, thiếu ACK hoặc sai fingerprint dẫn tới chặn hoặc lỗi integrity.

## Nguyên nhân và bản sửa verifier

`Benchmark.__init__` trước đây lấy row từ `EvidenceRetrievalService.retrieve(FindEvents(...)).data["events"]`. Row có dạng `{"labels": [...], "props": {...}}`. Khi dựng bundle, `EvidenceRetrievalService._event` chuyển raw pins sang provenance và chủ động bỏ `props["observations_json"]`. `correlation_view` lại cần trường này khi `class_uid == 2004` để đếm `EVIDENCE_OCCURRENCE` của Alert. Baseline KG.INT.01D chỉ cung cấp ID, fingerprint và kết quả kiểm kê. Nó không phải nguồn Event rows cho correlation view.

Verifier nay phân trang qua `GraphQueryService.events()` để lấy Event đầy đủ đã được RuntimeEvidenceReader đối chiếu với SQLite ACK và projection đọc lại từ Neo4j. Sau khi xác nhận exact membership và fingerprint với baseline, verifier dựng correlation view từ `observations_json` gốc. Các cặp kỳ vọng được tính từ inventory bằng quy tắc R.4 rồi so với các cặp truy xuất qua executor. Hai ca hồi quy bao phủ Alert có một và hai occurrence, bao gồm hành vi giữ hai occurrence tách biệt.

Lượt regression đầu tiên phát hiện phần xử lý lỗi archive mới làm đổi mã `ARCHIVED_LINEAGE_INVALID` của Evidence Inspector INT.09D. Bộ xử lý lỗi đó đã được chuyển vào riêng nhánh truy xuất chọn lọc. Ca INT.09D liên quan đạt lại với nguyên assertion.

## Kết quả đã kiểm chứng

| Hạng mục | Kết quả |
| --- | --- |
| Oracle INT.10A và contract INT.10B | 50/50 PASS. Planner tạo 40 plan và chặn 10 case giới hạn. Trong 40 plan, 39 thuộc phạm vi nghiệp vụ dự kiến và U36 còn thiếu typed constraint `USER_ACCT` cho candidate. |
| Unit và integration INT.10C | 23 PASS bằng SQLite tạm, graph double và `EvidenceRetrievalService` thật. Có ca host-scoped, Entity Account ngoài quyền, detail đầy đủ vẫn tương thích và thiếu Event hoặc ACK. |
| Regression tập trung INT.09–INT.10C | 393 PASS, gồm 370 ca INT.09–INT.10B và 23 ca INT.10C. |
| Unit frontend INT.09E | 5 PASS qua `node --test`. |
| Full backend regression | 1.978 PASS, 61 FAIL, 61 ERROR, 19 SKIP và 803 subtest PASS. Cả 122 FAIL/ERROR khớp node ID và trạng thái baseline. |
| Runtime Development | 39 PASS, 10 EXPECTED_BLOCK, 1 KNOWN_CONTRACT_LIMIT. Executor chạy 39 case. 11 case còn lại được đánh giá ở ranh giới plan/contract. SQLite và Neo4j giữ nguyên trạng thái theo kiểm tra trước và sau. Raw digest khớp trên mẫu của 17 source. |
| Ruff | Check đạt trên mọi file Python của milestone. |

## Kết quả 50 case nghiệp vụ

| Kết quả | Case |
| --- | --- |
| PASS (39) | U01–U35, U37–U40 |
| EXPECTED_BLOCK (10) | U41–U50 |
| KNOWN_CONTRACT_LIMIT (1) | U36 |

Tập cặp tương quan khớp ở cả 12 objective tương quan đã chạy, gồm 3 cặp đúng của U33. U31, U33 và U35 mỗi case tìm đúng 3 OpenSSH Event và lấy được observation đúng scope từ cả 3 Event. U35 cũng truy xuất đúng tập 72 HTTP Event. Verifier dùng inventory Neo4j độc lập để đối chiếu chính xác observation nào có Entity thuộc scope được cấp.

## Giới hạn ảnh hưởng nghiệm thu

- Full detail vẫn bị chặn nếu Entity liên kết có thể vượt quyền được cấp. Observation chọn lọc cần một identity scope có căn cứ trên Event seed và không thay thế full detail.
- U36 giữ riêng giới hạn `USER_ACCT` ở phía candidate. Verifier ghi giới hạn này tách khỏi 10 case phải bị planner chặn.
- Phân trang và từng bước dùng các lượt đọc độc lập. Handoff ghi rõ không có snapshot xuyên suốt. Kết quả tương quan giữ ở mức bằng chứng theo rule và scope.

## File bàn giao

- `backend/src/soc_graphrag/modules/retrieval_execution/` gồm `__init__.py`, `models.py`, `executor.py`, `bundle_validation.py` và `assembler.py`.
- `backend/src/soc_graphrag/modules/evidence_access/graph.py` và `retrieval.py` thêm đường đọc observation có chọn lọc.
- `backend/tests/test_int10c_retrieval_execution.py` và `scripts/verify-int10c-retrieval-execution.py`.
- `docs/int10c_retrieval_execution.md`, báo cáo này và `docs/int10c_retrieval_execution_verification.json`.

Lệnh PowerShell và contract bàn giao nằm trong [INT.10C – Retrieval Execution](int10c_retrieval_execution.md). Các lượt kiểm chứng dùng venv hiện có. Không gọi LLM, không ghi vào database vận hành và không thay đổi Docker hay Kafka.
