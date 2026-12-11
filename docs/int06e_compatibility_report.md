# INT.06E – CDM5 Contract & Runtime Compatibility Precheck

## Kết luận

Có thể đặc tả MappingInput Builder dựa trên contract CDM5 đã kiểm chứng. Phần `kind/data` của ParsedRecord SOC có đường chuyển đổi trực tiếp. Builder còn cần mô tả kênh thu nhận có căn cứ, processing identity do caller cấp và cách mang source evidence. Producer chưa có căn cứ vẫn cho phép một envelope đúng cấu trúc nếu đủ các trường bắt buộc, với kết quả `SOURCE_UNVERIFIED`. Import package CDM5 theo đường chuẩn bị chặn trên lockfile SOC hiện tại do thiếu PyYAML. Kiểm chứng khi bổ sung dependency chỉ thực hiện trong venv tạm.

Mốc INT.06D ghi 352 test INT.06, 688 test backend, 131/137 record `PARSED` và sáu Ansible fact rời bị từ chối. INT.06E dùng fixture tổng hợp để kiểm contract và Classification. [Kết quả INT.06D](int06d_parsing_report.md)

## Contract CDM5

| Thành phần | Trường, kiểu và validation |
| --- | --- |
| `MappingInput` | Bắt buộc ba object `parsed_record`, `source_context`, `provenance`. Base Pydantic dùng `strict=True`, `extra="forbid"`, `allow_inf_nan=False`. `NonBlank` là chuỗi có ít nhất một ký tự khớp `\S`, giữ nguyên whitespace còn lại. |
| `ParsedRecord` | `kind` bắt buộc là literal `physical_record` hoặc `logical_event`. `data` bắt buộc là `dict[str, JsonValue]`. Các trường trace của SOC nằm ngoài model CDM5 này. |
| `SourceContext` | Bắt buộc `environment_id`, `source_id`, `source_type` kiểu `NonBlank`. `producer_type`, `original_event_type`, `collector_type`, `source_version` mặc định null, kiểu `NonBlank \| None`. `trusted_time_context` mặc định null. Các token nguồn là chuỗi, với vocabulary do upstream và cấu hình mapping thống nhất. |
| `TrustedTimeContext` | Tất cả tùy chọn. `year` là int 1–9999, `fold` là int 0 hoặc 1, `utc_offset`, `iana_zone`, `snapshot_time_iso8601` là `NonBlank`. Validator từ chối offset và IANA zone cùng có giá trị. Model chấp nhận object rỗng hoặc một phần. Cú pháp timezone và timestamp thực tế cùng bằng chứng phải được kiểm thêm ở lớp phù hợp. |
| `Provenance` và `RawReference` | `processing_run_id`, `processing_unit_id` bắt buộc là chuỗi không trắng. `raw_refs` là list có ít nhất một phần tử. Mỗi ref là chuỗi không trắng hoặc object JSON không rỗng. Model chấp nhận opaque references và bảo toàn thứ tự. Việc định vị, xác thực, khử trùng và phân quyền raw record thuộc caller hoặc storage. |
| `SourceEvidence` | Dataclass frozen có `context: SourceContext` và `provenance: Provenance` bắt buộc. `attribution_refs` và `input_issues` mặc định tuple rỗng, `time` mặc định null. Đây là sidecar do upstream cung cấp. |
| `TimeEvidence` | Dataclass frozen với `origin` thuộc `adapter`, `parser`, `manifest`, `collection_system`. `context: TrustedTimeContext` và `references` bắt buộc tại constructor. `ambiguous_local_time` mặc định false, `fold_references` mặc định tuple rỗng. |
| `InputEvidenceIssue` | Dataclass frozen có `code: str`, `kind` thuộc `INSUFFICIENT`, `CONFLICT`, `WARNING`, và `references` mặc định tuple rỗng. Evidence engine dùng mã dạng `[A-Z][A-Z0-9_]{0,95}`, với fallback `UPSTREAM_EVIDENCE_ISSUE` cho mã khác. |

Annotation của ba dataclass evidence mô tả contract cho caller. Các dataclass này không có validator kiểu như Pydantic, và frozen ở đây kiểm soát gán field. Chúng không tự xác minh nội dung hoặc nguồn gốc của một ref. Evidence engine có kiểm riêng về ref không rỗng, độ nhất quán của provenance, context đã áp dụng so với attestation và lỗi upstream. Trạng thái evidence gồm `NOT_ASSESSED`, `SATISFIED`, `INSUFFICIENT`, `CONFLICT`. [Models CDM5](../CDM5/mapping_engine/models.py) · [Evidence quality](../CDM5/mapping_engine/evidence_quality.py) · [MappingInput contract](../CDM5/docs/mapping_contracts.md) · [SourceContext contract](../CDM5/docs/mapping_engine_source_context_contract.md)

### Classification

`ClassificationEngine.classify(envelope: dict)` xác thực `MappingInput` trước. Thiếu `producer_type` hoặc `original_event_type`, kể cả explicit null, trả `SOURCE_UNVERIFIED`. Classifier chỉ tra RuleIndex bằng cặp token chính xác từ `SourceContext`, sau đó chạy điều kiện trên `record#` và `context#` từ context dump với `exclude_unset=True`. `eq/in` so scalar theo cả kiểu và giá trị, `present` yêu cầu giá trị tồn tại và khác null. Envelope sai hoặc điều kiện đi qua container sai trả `INPUT_INVALID`. Không có match trả `NO_MATCH`. Một match trả `CLASSIFIED`. Nhiều match trả `RULE_CONFLICT`, priority khai báo chưa được dùng để giải xung đột P0. Thiếu time context có thể vẫn `CLASSIFIED` và tiếp tục thiếu dữ liệu ở bước xử lý thời gian. [Classification](../CDM5/mapping_engine/classification.py) · [Conditions](../CDM5/mapping_engine/conditions.py)

## Đối chiếu SOC → CDM5

| Đích CDM5 | SOC hiện có | Việc cần ở Builder hoặc upstream |
| --- | --- | --- |
| `parsed_record.kind` | `ParsedRecord.kind: RecordKind` | Dùng `.value` để xuất literal. INT.06D tạo physical record. Logical event cần quy trình assembly xác định rõ. |
| `parsed_record.data` | JSON object đã parse | Tạo bản sao để chuyển sang wire shape và bảo toàn missing, null, false, 0. Alias Ansible chỉ tác động bản sao này. |
| `source_context.environment_id/source_id` | UUID nội bộ trong `raw_record.source` | Chuyển thành chuỗi UUID canonical qua cùng archived snapshot. |
| `source_context.source_type` | `source_type_hint` như `network-flow`, `authentication`, `host-inventory` và content type | Cần quy tắc có version gắn với nguồn thu nhận đã kiểm, ví dụ kênh `eve_json`, `syslog_text`, `gathered_facts_json`. Hint định tuyến có nghĩa khác tên kênh. |
| `source_context.producer_type` | `producer_candidate`, `producer_hint`, profile và raw source snapshot | Cần attestation liên kết producer với nguồn và record đang xử lý, kèm `attribution_refs`. Thiếu căn cứ thì để vắng hoặc null. |
| `source_context.original_event_type` | Token từ rule khớp và `ParsingEvidence` gồm rule ID, field refs | Có thể chuyển khi semantic rule, parser/config refs và nguồn áp dụng được chấp nhận cho chính record đó. Không suy từ `log_type_hint`, tên tệp hoặc token trong payload đơn lẻ. |
| `collector_type/source_version` | Contract parser hiện thiếu metadata đã kiểm chứng cho hai field này | Chỉ cung cấp nếu có nguồn chứng minh. Version của profile, parser hoặc config giữ trong trace riêng. |
| `trusted_time_context` và `TimeEvidence` | Timestamp nguồn hoặc `timestamp_text` nếu parser trích được. Snapshot có received/authorized time và raw có archived time | Cần context và bằng chứng năm, offset hoặc IANA zone, fold nếu liên quan, hoặc anchor đúng snapshot. Các timestamp ingestion chỉ mô tả vòng đời nhận log. |
| `provenance.raw_refs` | Raw UUID SQLite, payload SHA-256, payload pointer, archive source snapshot và receipts tra bằng raw ID | Quy định ref có format/version, resolver theo raw ID và phạm vi môi trường/nguồn, đối chiếu digest và pointer. Raw refs chứa định danh và trace tối thiểu, tránh mang payload, key, credential hoặc đường dẫn máy. Receipt xác nhận lần giao nhận và giữ ở kho Raw. |
| `processing_run_id / processing_unit_id` | `raw_processing_state` ở mức raw ID và `PENDING`. Parser không có processing IDs | Orchestrator hoặc caller của processing run cấp hai ID trước khi gọi Builder. Builder nhận và chuyển nguyên vẹn. Retry trong cùng đơn vị giữ identity theo chính sách của orchestrator. |
| `SourceEvidence.input_issues`, refs và trace | `ParsedRecord.issues`, parser/profile/config ref, rule evidence, raw provenance | Cần ánh xạ mã và mức độ theo chính sách, refs có thể truy được và sidecar cùng identity với MappingInput. Giữ lại trace versions/digests của profile, parser, config và alias ngoài strict envelope. |

[SOC ParsedRecord](../backend/src/soc_graphrag/modules/normalization/parsers/models.py) · [RawRecord và SourceSnapshot](../backend/src/soc_graphrag/modules/raw_ingestion/models.py) · [RawRepository](../backend/src/soc_graphrag/modules/raw_ingestion/repository.py)

## Năm vấn đề cần xử lý

### A. Suricata `IPv6-ICMP`

Bốn record giữ nguyên token `IPv6-ICMP`. Rule S8 case-fold ASCII nhưng chỉ có `icmpv6: 58`. Đề xuất thêm `ipv6-icmp: 58` vào revision có version và digest của mapping do SOC quản lý, giữ cả token hiện có và nguyên EVE data. Giữ guard port cho TCP, UDP và SCTP. Kiểm thử cả hai spelling cho protocol 58, và giữ policy hiện tại với token chưa biết. Đây là thay đổi lookup ở Mapping, không cần sửa Builder hoặc Parser. Fixture xác nhận token cũ vẫn được Classification chọn theo `event_type=flow`, trước bước lookup protocol. [Draft Suricata](../CDM5/mapping_configs/suricata/flow.yaml) · [IANA Protocol Numbers](https://www.iana.org/assignments/protocol-numbers/protocol-numbers.xhtml)

### B. OpenSSH thiếu year và timezone

Giữ nguyên `timestamp_text` cho cả 29 record. Nếu tìm được manifest hoặc collector attestation đáng tin, gắn năm ứng với record và chính sách rollover, một offset hoặc IANA zone, và fold có ref nếu thời gian địa phương lặp. Attestation cần gắn với đúng host và artifact hoặc phạm vi record, cùng kiểm xung đột. Bỏ trống context time nếu chưa có bằng chứng. Ngày máy chạy, ngày ingest, ZIP mtime và timestamp host khác không đủ làm căn cứ. Sau này để cơ chế xử lý chất lượng báo thiếu thời gian theo policy hiện có. [Draft OpenSSH](../CDM5/mapping_configs/linux_auth/ssh_login_accepted.yaml) · [Temporal evidence](../CDM5/mapping_engine/evidence_quality.py)

### C. Ansible alias có trace

Tạo alias set có ID, version và SHA-256, giới hạn theo profile và layout đã kiểm. Cho hai snapshot đã parse, các key gốc `hostname`, `date_time`, `default_ipv4`, `system`, `distribution`, `distribution_version` tương ứng các key `ansible_*` của draft. Chỉ chiếu các path draft dùng lên bản sao. Nếu hỗ trợ layout bọc `ansible_facts` ở bước sau, khai báo pointer nguồn cho từng layout. Khi cùng một field có hai hoặc nhiều giá trị, so sánh kiểu và giá trị JSON ở path liên quan, phân biệt missing/null. Nếu mâu thuẫn, phát `InputEvidenceIssue(code="ANSIBLE_FACT_ALIAS_CONFLICT", kind="CONFLICT", ...)` và giữ đơn vị để rà soát. Không chọn giá trị thắng bằng thứ tự key. Trace ghi source pointer, destination pointer, alias revision và raw ref, tránh nhân bản giá trị nhạy cảm. Không ghép sáu fragment thành snapshot giả. Dùng `date_time.iso8601` đã có nếu đạt validation. Fallback `snapshot_time_iso8601` đòi hỏi attestation từ `collection_system` cho đúng snapshot. [Draft Ansible](../CDM5/mapping_configs/ansible/host_facts.yaml) · [Nguồn snapshot INT.06D](int06d_parsing_report.md)

### D. Producer attribution

Cần liên kết nguồn thu nhận và producer bằng cấu hình nguồn do quản trị phê duyệt hoặc attestation có thẩm quyền từ collector hay manifest. Bằng chứng phải bao phủ đúng environment/source, artifact hoặc phạm vi record, thời điểm/hiệu lực và version cấu hình. Sau đó đối chiếu với record digest, parser evidence và token sự kiện, lưu ref có thể truy lại. Gateway authorization xác định client/binding đã tiếp nhận record. Nó không chứng minh danh tính phần mềm phát dòng log. Giữ producer ở mức candidate nếu chỉ có hints, pattern đã match, tên file hoặc collector. Tách báo cáo mismatch thành issue. Cặp token tổng hợp trong fixture chỉ kiểm hành vi Classification. [Ranh giới tin cậy CDM5](../CDM5/docs/mapping_engine_source_context_contract.md)

### E. Raw reference và processing identity

Đề xuất object raw ref phiên bản hóa với loại SQLite raw record, UUID record, phạm vi environment/source, SHA-256 và pointer khi có adaptation. Builder giữ thứ tự do caller cung cấp, loại bản sao của cùng định danh nếu có assembly và yêu cầu ít nhất một ref. Evidence sidecar phải tham chiếu cùng ordered refs và cùng processing IDs. Raw resolver dùng RawRepository và kiểm quyền đọc. Orchestrator sở hữu vòng đời run, unit và quy tắc retry. Builder dùng ID caller truyền vào, không lấy message ID hay Kafka offset làm processing identity. [Provenance CDM5](../CDM5/docs/mapping_contracts.md) · [Raw SQLite schema](../backend/src/soc_graphrag/infrastructure/migrations/0002_raw_persistence.sql)

## Các thay đổi cần cho Builder

1. Định nghĩa đầu vào gồm ParsedRecord, processing IDs do caller cấp, ordered raw refs hoặc dữ liệu đủ để tạo các ref, cùng source/time attestations được chấp nhận. Dùng validation ở boundary cho dữ liệu evidence do caller truyền.
2. Chiếu JSON theo contract CDM5 và giữ riêng source evidence, input issues và trace đầy đủ. Tạo bộ alias Ansible có version, trace, kiểm xung đột và fixture cho missing/null hoặc giá trị trái nhau.
3. Xác định vocabulary source type, policy chấp nhận attestation và owner của raw resolver. Từ chối hoặc giữ đơn vị khi thiếu trường bắt buộc. Giữ producer/time ở trạng thái chưa biết nếu chỉ thiếu bằng chứng cho trường tùy chọn.
4. Chốt đường import cho contract. Nếu tái dùng package nguyên bản, pin dependency còn thiếu và cách phân phối asset schema cho preflight. Nếu chỉ dùng contract, chọn boundary/đóng gói độc lập được review và giữ contract tests để phát hiện drift. Việc nạp từng file trong probe chỉ xác minh tính độc lập của model.
5. Giữ ba mapping ở trạng thái draft tới khi được phê duyệt. Protocol alias, trusted time cho SSH và đường dẫn Ansible cần kiểm riêng trước khi đánh giá Mapping. Bất kỳ thay đổi Quality Gate nào đều ngoài phạm vi Builder.

## Runtime và kiểm thử

- Import bình thường dùng `mapping_engine.models`, `mapping_engine.evidence_quality` và `mapping_engine.classification`, với thư mục `CDM5` trên `PYTHONPATH` vì `schema_registry` là module top-level cùng cây. `mapping_engine.__init__` eager import Classification, ConfigPreflight, MappingRuntime và các Toolkit adapter types. Đường import này kéo `yaml_config.py` và cần `PyYAML`. Test ConfigPreflight đọc compiled OCSF schema 1.7.0 với compile version 1 và ba draft. Việc nạp module không chạy Toolkit binary hoặc mở storage/graph. [Package exports](../CDM5/mapping_engine/__init__.py) · [Config preflight](../CDM5/mapping_engine/config.py) · [Schema registry](../CDM5/schema_registry/registry.py)
- Dùng hai venv tạm trên Windows AMD64, CPython 3.12.16. Venv SOC dựng bằng `uv sync --locked --no-python-downloads` và có Pydantic 2.14.4/Core 2.50.5. Cả PyYAML và tzdata vắng trong bản dựng chỉ có lock. Venv này bổ sung tạm PyYAML 6.0.4 và tzdata 2026.6 để thử import chuẩn. Sau khi bổ sung, `ZoneInfo("Europe/Vienna")` resolve được. Venv thứ hai dùng `CDM5/requirements-mapping.txt`, với Pydantic 2.12.5. [Backend lockfile](../backend/uv.lock) · [CDM5 dependency pins](../CDM5/requirements-mapping.txt)
- Chạy 24 test upstream không sửa nội dung qua `python -B -m unittest`, gồm 12 Classification, 6 audit SourceContext và 6 audit warnings. Probe tạm kiểm tra fixture strict, required fields, JSON round-trip, clock context, ba draft có opt-in, phân loại khi thiếu producer và sidecar evidence. Các status mapping và quyết định chất lượng chưa được chạy trong lượt kiểm chứng này.

| Môi trường và phép thử | PASS | FAIL | BLOCKED |
| --- | ---: | ---: | ---: |
| SOC lock, import trực tiếp file `models.py` bằng `importlib`, chỉ dùng để chẩn đoán | 5 | 0 | 0 |
| SOC lock, import chuẩn `mapping_engine.models` | 0 | 0 | 1 |
| SOC lock + PyYAML 6.0.4 và tzdata 2026.6 trong venv tạm, probe contract/evidence và ba draft | 7 | 0 | 0 |
| Cùng venv SOC bổ sung tạm, test CDM5 chọn lọc | 24 | 0 | 0 |
| Venv CDM5 theo requirements, Pydantic 2.12.5/Core 2.41.5, cùng probe contract/evidence và ba draft | 7 | 0 | 0 |
| Cùng venv CDM5 theo requirements, test CDM5 chọn lọc | 24 | 0 | 0 |

Cả hai phiên bản Pydantic đã xác thực cùng fixture và cho kết quả Classification nhất quán. Với producer và event type được cung cấp tường minh trong fixture, draft lần lượt chọn class UID 4001, 3002 và 5001. Khi bỏ producer, cả ba trả `SOURCE_UNVERIFIED`. Draft bị từ chối nếu không opt-in qua `allow_draft=True`. Kết quả chứng minh tương thích trong phạm vi phép thử, chưa phải xác nhận toàn bộ CDM5 trên Pydantic của SOC.

## Blocker và rủi ro còn lại

- Import package mặc định trên dependency SOC hiện tại bị chặn bởi `ModuleNotFoundError: yaml`. Việc thử thành công trong venv tạm chưa bổ sung dependency vào production lock. Khi triển khai IANA time trên Windows, cần pin hoặc chứng minh nguồn timezone data ở môi trường đích.
- Còn thiếu attestation producer có căn cứ cho luồng thực, year/timezone cho 29 OpenSSH records, quy tắc cấp processing IDs, cách truy raw refs theo phạm vi, và alias trace Ansible. Các draft cần phê duyệt trước triển khai. ParsedRecord đạt contract dữ liệu nguồn và vẫn chưa đủ căn cứ để kết luận `READY`.
- Báo cáo xác minh model, import và Classification trên fixture. Mapping Runtime, Quality Gate, Toolkit, storage và graph chưa được tích hợp trong INT.06E.
