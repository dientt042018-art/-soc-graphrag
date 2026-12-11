# INT.06 – Chuẩn hóa raw log

INT.06 chuẩn hóa log sau khi raw record đã được lưu bền vững. Luồng xử lý một record đi từ Decoder qua Source Adapter và Parser đến MappingInput Builder. Thu thập và chuẩn hóa sẽ chạy tự động khi được tích hợp, còn Knowledge Graph chỉ cập nhật theo yêu cầu của người dùng.

## Cấu trúc và interface

| Package | Interface | Trách nhiệm |
| --- | --- | --- |
| `normalization/decoder/` | `PayloadDecoder.decode(raw_record: RawRecord) -> DecodeResult` | Xác minh kích thước và SHA-256 của bytes đã lưu, kiểm tra content type và UTF-8, rồi gọi handler đã đăng ký. |
| `normalization/source_adapter/` | `SourceAdapterService.adapt(decoded: DecodeResult) -> AdaptResult` | Chọn profile theo source snapshot, payload kind và detection, rồi dùng Generic Adapter để lấy phần payload được cấu hình. |
| `normalization/parsers/` | `ParserService.parse(adapted: AdaptResult) -> ParseResult` | Định tuyến theo parser family và trả dữ liệu nguồn đã parse kèm evidence và provenance. |
| `normalization/mapping_input/` | `MappingInputBuilder.build(parsed, context) -> BuildResult` | Tạo MappingInput và SourceEvidence từ ParsedRecord với processing ID, provenance và evidence của caller. |

Decoder dùng `RawRecord` của `raw_ingestion`, chạy thuần trong bộ nhớ và có thể được gọi từ code đọc `RawRepository`. Repository vẫn sở hữu dữ liệu archive và receipts.

## Decoder Registry

- `base.py` định nghĩa `DecoderHandler.decode(record: RawRecord, text: str) -> DecodeResult`. Handler nhận text UTF-8 đã qua kiểm tra chung và giữ đúng tham chiếu `RawRecord` trong kết quả.
- `registry.py` đăng ký handler theo media type đã chuẩn hóa, bỏ khoảng trắng ở hai đầu và so sánh không phân biệt hoa thường. Media type đăng ký không kèm tham số. Khai báo trùng bị từ chối.
- `PayloadDecoder()` tạo registry mặc định cho `application/json` và `text/plain`. Có thể truyền `PayloadDecoder(registry=...)` để dùng registry cấu hình tường minh. Media type chưa đăng ký trả `UNSUPPORTED_MEDIA_TYPE`.
- `service.py` thực hiện kiểm tra chung trước khi gọi handler. `handlers/json_decoder.py` và `handlers/text_decoder.py` giữ chính sách riêng của từng định dạng. P0 dùng hai loại kết quả `JSON_OBJECT` và `TEXT`. Việc thêm media type thực hiện bằng đăng ký handler, không cần sửa luồng điều phối.

Refinement đã kiểm chứng 84 ca, gồm 73 ca hợp đồng hiện có và 11 ca bổ sung. [Báo cáo INT.06A](int06a_decoder_report.md)

## Contract của Decoder

- `DecodeResult.raw_record` tham chiếu đúng đối tượng đầu vào. `raw_record_id` lấy từ đối tượng đó. Source snapshot và provenance được đọc qua cùng tham chiếu.
- `DECODED` trả `JSON_OBJECT` với `dict` hoặc `TEXT` với `str`. Các trạng thái thất bại trả `error_code` và bỏ payload. Decoder chưa ghi trạng thái xử lý vào DB.
- Kiểm tra payload rỗng và trần 262.144 byte trước khi đối chiếu kích thước và SHA-256 đã lưu. Kích thước hoặc digest sai trả `INTEGRITY_ERROR`.
- Content type hỗ trợ `application/json` và `text/plain`, mặc định UTF-8. Chấp nhận một tham số `charset` dạng token HTTP hoặc token đặt trong dấu ngoặc kép. Tên media type, tên tham số và giá trị charset được so sánh không phân biệt hoa thường. Khai báo lặp, tham số khác và cú pháp sai trả `INVALID_CONTENT_TYPE`. Media type hoặc charset ngoài P0 trả `UNSUPPORTED`.
- JSON chỉ nhận một object ở root. Giới hạn nesting là 64 container, tính root là mức 1. Số nguyên được giới hạn 4.300 chữ số và vẫn tuân theo giới hạn thấp hơn của Python nếu được cấu hình. Float overflow trả `JSON_LIMIT_EXCEEDED`, còn literal `NaN` và `Infinity` trả `INVALID_JSON`. Một UTF-8 BOM ở đầu JSON được bỏ trong bản giải mã và ghi `UTF8_BOM_REMOVED`.
- Text giữ nguyên Unicode hợp lệ, whitespace, kiểu xuống dòng và BOM nếu có. Text trắng hoặc chứa NUL trả `INVALID_TEXT`. JSON lỗi kết thúc tại Decoder.

## Source Profiles và Generic Adapter

INT.06B dùng cấu hình để chọn nguồn và định tuyến parser. B-1 cung cấp model, loader, registry và selector. B-2 dùng một Generic Adapter để áp dụng `adaptation.payload_pointer` và kiểm tra `output_kind` sau khi chọn profile. Bước Parser sẽ kiểm chứng cú pháp và diễn giải nội dung theo route đã chọn.

| Trường Profile | Contract P0 |
| --- | --- |
| `schema_version`, `profile_id`, `version` | Schema là số nguyên 1. ID dùng tối đa 128 ký tự ASCII, theo mẫu `[a-z0-9][a-z0-9._-]*`. Version là chuỗi tối đa 32 ký tự, gồm 1–3 thành phần số ngăn bằng dấu chấm với chữ số 0 đứng riêng. |
| `selector` | Phải có ít nhất một trong `producer_hint`, `source_type_hint`, cùng `payload_kind` từ Decoder. So khớp chính xác, phân biệt hoa thường. Nhiều hint trong một profile phải cùng khớp. |
| `detection` | Tùy chọn. `required_paths` là danh sách pointer phải tồn tại. `equals` là ánh xạ pointer sang scalar, gồm null. Các rule kết hợp AND. Bool, int, float, string và null được so sánh theo đúng kiểu và giá trị. |
| `adaptation` | Khai báo `payload_pointer` và `output_kind` để Generic Adapter sử dụng ở B-2. Với input TEXT, pointer là root và output là TEXT. |
| `producer_candidate`, `parser` | Candidate là hint khai báo. Parser family và `parser_config_id` tùy chọn dùng cùng quy tắc ID. Registry xác định family khả dụng. TEXT chấp nhận profile không có JSON detection và chuyển việc kiểm chứng cú pháp cho Parser. |

`load_profile(path)` nhận JSON UTF-8 và kiểm tra cấu hình trước khi tạo `ProfileReference` gồm ID, version và SHA-256 của bytes file gốc. Các giới hạn P0 là 65.536 byte mỗi file, 64 rule detection tổng cộng và 512 ký tự mỗi JSON Pointer. Lỗi cấu hình dùng `ProfileConfigError` với mã cố định cho I/O, giới hạn, encoding, JSON, khóa trùng, schema version, profile không hợp lệ hoặc ID profile trùng.

`ProfileRegistry.from_directory(directory)` đọc tối đa 128 file `.json` ở cấp trực tiếp, xác thực toàn bộ trước khi trả snapshot bất biến, và từ chối mọi ID lặp kể cả khác version. Selector nhận registry qua constructor. Chọn profile chỉ đọc snapshot trong bộ nhớ.

JSON Pointer dùng dạng chuỗi của RFC 6901. Chuỗi rỗng chỉ root. Pointer giải escape `~0` và `~1`, đọc object và index mảng từ 0. Index sai cú pháp và token append bị từ chối khi gặp mảng. Đường dẫn thiếu trả sentinel riêng với null. Mỗi token tra cứu một key hoặc một index cụ thể. [RFC 6901](https://www.rfc-editor.org/rfc/rfc6901)

### Thứ tự chọn profile

| Mã kết quả | Điều kiện |
| --- | --- |
| `UPSTREAM_DECODE_FAILED` | Decoder không trả `DECODED`. |
| `PROFILE_NOT_FOUND` | Không profile nào khớp source snapshot đã archive. |
| `PAYLOAD_KIND_MISMATCH` | Có profile khớp source snapshot nhưng không profile nào trong số đó khớp loại payload. |
| `STRUCTURE_MISMATCH` | Có profile khớp source và loại payload nhưng không profile nào đạt toàn bộ detection trên payload đã decode gốc. |
| `PROFILE_AMBIGUOUS` | Có nhiều profile thỏa mọi điều kiện. |
| `SELECTED` | Đúng một profile phù hợp. Kết quả có reference, tên các trường metadata đã khớp, payload kind và số rule đã khớp. |

`ProfileSelector.select(decoded: DecodeResult) -> ProfileSelectionResult` chỉ dùng `RawRecord.source.producer_hint` và `source_type_hint` cho điều kiện metadata. Cả hai là căn cứ định hướng từ source snapshot. `SELECTED` xác nhận đã tìm được cấu hình duy nhất cho record. Producer vẫn là candidate, kể cả với profile text đã chọn thành công.

### Contract của Generic Adapter

`SourceAdapterService(registry).adapt(decoded: DecodeResult) -> AdaptResult` gọi `ProfileSelector` trước. Khi chọn thành công, service tra theo ID trong cùng snapshot và đối chiếu đầy đủ `ProfileReference`, gồm version và SHA-256. Selector thất bại thì service trả ngay mã lý do gốc. Việc tra profile trong snapshot không cần I/O.

`Adapter.adapt(decoded, selected, evidence)` là interface cho bước thích nghi. `GenericAdapter` dùng chung JSON Pointer với selector. JSON object có thể được lấy tại root hoặc ở một pointer trỏ đến object. Pointer tới string trong JSON có thể tạo payload TEXT. TEXT trực tiếp giữ root và nội dung gốc. Wrapper metadata nằm ngoài phần được chiếu, và string giữ nguyên ngay cả khi nội dung trông giống JSON. Một lần gọi cho tối đa một record.

Khi `status=ADAPTED`, `AdaptResult.adapted_record` chứa tham chiếu tới `DecodeResult`, `RawRecord` và ID gốc, cùng profile reference, payload, kind, pointer, producer candidate, parser route và selection evidence. `issues` chuyển tiếp warning của Decoder, gồm warning BOM nếu có. Object đầu ra được sao chép sâu, còn string giữ nguyên giá trị. Điều này cho phép bước sau chỉnh bản sao mà vẫn giữ nguyên payload đã decode để truy vết.

| Stage | Mã lỗi | Điều kiện |
| --- | --- | --- |
| `SELECTION` | Mã thất bại gốc của `ProfileSelector` | Decoder thất bại hoặc hồ sơ không thể chọn duy nhất. |
| `ADAPTATION` | `PAYLOAD_PATH_NOT_FOUND` | Pointer thiếu đích hoặc index mảng không hợp lệ. |
| `ADAPTATION` | `PAYLOAD_KIND_MISMATCH` | Giá trị tại pointer sai kind, gồm null, array hoặc scalar ngoài trường hợp output TEXT là string. |
| `ADAPTATION` | `INVALID_ADAPTED_TEXT` | String rỗng, chỉ có whitespace hoặc chứa NUL. |

Kết quả `REJECTED` có stage và mã lỗi. Chỉ `ADAPTED` chứa `AdaptedRecord`. Service kết thúc khi profile đã chọn gặp lỗi adaptation. Mã lỗi không chứa nội dung record.

### Source profiles P0

Ba profile trong `resources/source_profiles/` dùng root pointer, giữ nguyên payload kind và khớp cả hai hint đã archive. Bảng dưới mô tả lựa chọn của Source Adapter.

| Profile | Producer hint / Source type hint | Kind / Parser family | Detection |
| --- | --- | --- | --- |
| `suricata.eve` | `suricata` / `network-flow` | `JSON_OBJECT` / `structured` | Có `/flow` và `/event_type` bằng chuỗi `flow`. |
| `openssh.auth` | `openssh` / `authentication` | `TEXT` / `text` | Dựa vào metadata và kind. Kiểm chứng cú pháp thuộc Parser. |
| `ansible.facts` | `ansible` / `host-inventory` | `JSON_OBJECT` / `structured` | Dựa vào metadata và kind. Hai dạng object `lsb` và `memory_mb` của mẫu không có key chung để dùng trong điều kiện AND. |

Chạy `uv run --project backend --locked python scripts/verify-source-adapter.py` để kiểm chứng 135 record RussellMitchell qua RawRepository, PayloadDecoder, ProfileSelector và GenericAdapter. Script đọc pack cục bộ ở chế độ chỉ đọc, cho phép chỉ định `--sample`, và tạo database tạm từ development provisioning. Fixture mở rộng thêm profile JSON có wrapper cùng một nguồn thử nghiệm. [Báo cáo INT.06B-3](int06b3_integration_report.md)

## Parser Foundation

`ParserService(registry).parse(adapted: AdaptResult) -> ParseResult` dùng family ID trong `AdaptedRecord.parser_route`. Source Profile kiểm tra family theo cùng cú pháp ID đã dùng cho profile. `ParserRegistry.register(family, handler, implementation_id=..., version=..., payload_kinds=...)` đăng ký tường minh một handler cùng version và tập payload kind. Registry từ chối family trùng hoặc ID sai cú pháp. Family mới có thể được đăng ký mà không đổi service.

Handler thực hiện `Parser.parse(payload, *, config) -> ParserOutput | ParserFailure` trên bản sao payload. Handler trả dữ liệu nguồn dạng JSON object, record kind và evidence. Record kind mặc định là `physical_record` và phải khớp config nếu route dùng config. Kiểu `logical_event` tương thích vocabulary CDM5 và dành cho dữ liệu đã được xác định như một event có căn cứ. Nếu handler cung cấp `original_event_type`, token cần có rule đã khớp trong parsing evidence.

`ParsedRecord` giữ tham chiếu `AdaptedRecord`, raw identity, source profile reference, parser implementation reference, issues từ upstream và parser, cùng provenance gồm raw ID, SHA-256 và payload pointer. Producer candidate được lấy từ Adapter. Khi route khai báo config ID, service resolve snapshot trước khi dispatch và lưu reference của đúng config đã cấp cho handler.

| Trạng thái | Mã lỗi hoặc điều kiện |
| --- | --- |
| `PARSED` | Handler trả JSON object hợp lệ và đủ contract. |
| `REJECTED` | `UPSTREAM_ADAPTATION_FAILED`, `PAYLOAD_KIND_MISMATCH` hoặc lỗi dữ liệu từ handler gồm `INVALID_RECORD_STRUCTURE`, `UNSUPPORTED_RECORD_TYPE`, `PARSE_FAILED`. |
| `CONFIGURATION_ERROR` | `PARSER_NOT_FOUND`, `PARSER_CONFIG_NOT_FOUND` hoặc `PARSER_CONFIG_FAMILY_MISMATCH`. |

Service gọi tối đa một handler và chỉ trả record hoàn chỉnh khi thành công. Vi phạm contract của handler hoặc lỗi lập trình được ném ra cho caller. Parser giữ dữ liệu ở dạng đầu vào cho MappingInput Builder. Việc xác minh producer, cấp processing IDs, chuẩn hóa OCSF và đánh giá `READY` thuộc các bước sau. [Đối chiếu CDM5 và kiểm thử C-1](int06c1_parser_report.md)

## Parser Configuration

`ParserConfigRegistry.from_directory(directory, validators=None)` nạp snapshot lúc cấu hình hệ thống. `load_parser_config(path, validators=None)` trả model đã xác thực cùng `ParserConfigReference` gồm ID, version và SHA-256 trên bytes file gốc. Snapshot chứa tối đa 128 file JSON trực tiếp trong thư mục, mỗi file tối đa 65.536 byte và chỉ giữ một version cho mỗi config ID. Việc parse và preflight chỉ tra snapshot trong bộ nhớ.

`ConfigValidators.defaults()` đăng ký typed model cho `structured` và `text`. Để thêm family, code cấu hình gọi `validators.register(family, model)` với lớp con của `ParserConfig` và đăng ký handler tương ứng. Loader chọn validator theo family đã khai báo. Model có schema version số nguyên `1`, `config_id`, `version`, `family`, `record_kind` và `rules` theo family. ID và version dùng cùng cú pháp Source Profile. Loader kiểm tra UTF-8 strict, khóa JSON trùng, số không hữu hạn, field lạ và schema sai. Payload cấu hình trong snapshot dùng model frozen, tuple và các giá trị bất biến.

| Family | Cấu trúc rule | Validation P0 |
| --- | --- | --- |
| `structured` | `rules` là object có `rule_id`, `required_paths` dạng cặp `pointer/value_type`, `equals` dạng cặp `pointer/value`, và `original_event_type` tùy chọn. | Tối đa 64 điều kiện kết hợp AND, pointer tối đa 512 ký tự. Kiểu gồm object, array, string, integer, number, boolean và null. Kiểu number gồm int và float, phân biệt bool. Equality giữ đúng kiểu scalar. Rule định một event type phải có điều kiện để dùng làm căn cứ. |
| `text` | `rules` là danh sách có thứ tự. Mỗi rule có `rule_id`, `pattern`, `captures` dạng `group/output_field/value_type`, `required_groups`, `constants` dạng `output_field/value`, và `original_event_type` tùy chọn. | Tối đa 32 pattern, mỗi pattern tối đa 1.024 ký tự, 32 named capture và 32 constant. Mỗi capture trong regex có đúng một khai báo, với kiểu string hoặc integer. Required groups là tập con của captures. Trong một rule, output field không trùng giữa captures và constants. |

Text pattern đến từ cấu hình quản trị đáng tin cậy. Config kiểm cú pháp và đối chiếu nhóm capture bằng chính engine chạy matching.

`ParserService(registry, config_registry).preflight(profiles)` dùng cùng điều kiện tra route với parse. Với mỗi profile, preflight lấy family và config ID từ parser route rồi kiểm tra kind đầu ra của Adapter. Kết quả là tuple lỗi theo profile, với lỗi đầu tiên của mỗi route. Route thiếu config trả `PARSER_CONFIG_NOT_FOUND` nếu handler đăng ký `requires_config=True`. Handler hỗ trợ chế độ không config nhận `None`. Preflight hiện được gọi tường minh trong fixture, chưa gắn vào startup production. [Báo cáo INT.06C-2](int06c2_config_report.md)

## Reusable Structured và Text Parsers

`ParserRegistry.defaults()` đăng ký `structured.generic` cho `JSON_OBJECT` và `text.generic` cho `TEXT`, cả hai ở version `1.0.0` và yêu cầu config. App hoặc test chọn registry tường minh. Preflight và parse dùng cùng quy tắc kiểm tra route.

- **Structured** đọc JSON Pointer trên payload đã adapt. Tất cả điều kiện phải khớp. Required path thiếu hoặc sai kiểu trả `INVALID_RECORD_STRUCTURE`. Scalar equality không khớp trả `UNSUPPORTED_RECORD_TYPE`. Null được phân biệt với missing, bool với int, và equality phân biệt int với float. Dữ liệu JSON đầu ra giữ nguyên hình dạng. Evidence ghi rule ID và các pointer đã kiểm.
- **Text** dùng pattern đã biên dịch trong snapshot và `fullmatch` trên nguyên text. Chỉ một pattern được khớp cú pháp trước khi trích capture hoặc thêm constant. Không khớp trả `UNSUPPORTED_RECORD_TYPE`. Nhiều pattern khớp trả `AMBIGUOUS_PARSE_RULE`. Required group vắng trả `INVALID_RECORD_STRUCTURE`. Optional group vắng không xuất hiện trong dữ liệu. Capture số dùng dấu tùy chọn, từ 1 đến 19 chữ số ASCII và miền signed 64-bit. Giá trị ngoài phạm vi hoặc sai cú pháp trả `INVALID_CAPTURE_VALUE`. Evidence ghi rule ID và tên group có giá trị.
- **Giới hạn thực thi Text** là 16.384 ký tự và một deadline monotonic 100 ms cho toàn bộ lần matching. Mỗi pattern nhận ngân sách còn lại qua timeout native. Input vượt giới hạn trả `TEXT_TOO_LARGE`. Hết ngân sách trả `PARSE_TIMEOUT`, kể cả khi đã có một pattern khớp. Pattern do quản trị cung cấp, được kiểm tra và biên dịch cùng engine `regex` ở mode `VERSION0`. Khai báo mode xung đột bị từ chối. [Tài liệu regex](https://pypi.org/project/regex/2026.11.30/)

## Source-specific Parser Configs

Source profiles P0 `suricata.eve`, `openssh.auth` và `ansible.facts` tăng lên `1.1.0` để pin config ID. Cả ba config `1.0.0` tạo `physical_record`. Preflight với các registry mặc định xác nhận đủ ba route. Profile vẫn chọn theo điều kiện INT.06B. Parser chịu trách nhiệm nhận diện kiểu record cụ thể.

| Profile | Config | Đầu ra |
| --- | --- | --- |
| `suricata.eve` | `suricata.eve.flow` | EVE object nguyên dạng khi `event_type=flow` và các field core có đúng kiểu. Port vẫn tùy theo protocol. |
| `openssh.auth` | `openssh.auth.accepted` | Captures cho thông điệp Accepted của `sshd`. Giữ nguyên `timestamp_text`. Year, zone và chuyển đổi epoch cần trusted context ở bước sau. |
| `ansible.facts` | `ansible.facts.host` | Host snapshot với hostname, thời điểm, địa chỉ IPv4 và dữ liệu hệ điều hành ở tên key gốc. Các object `lsb` hoặc `memory_mb` riêng lẻ bị từ chối. |

Các draft Mapping vẫn có điều kiện riêng. Ansible draft dùng tên `ansible_*`, trong khi snapshot chính xác theo ranh giới object trong ZIP dùng tên không tiền tố. Chuyển alias cần được thực hiện và kiểm chứng ở MappingInput Builder. Suricata sample có token `IPv6-ICMP` mà bảng protocol trong draft chưa chứa. Parser giữ nguyên token. [Audit và kiểm chứng INT.06D](int06d_parsing_report.md)

## MappingInput Builder

`normalization/mapping_input/` nhận một `ParseResult` và `BuildContext` nội bộ. Caller cấp processing run ID và unit ID. Builder trả `BUILT` với `mapping_engine.models.MappingInput`, `SourceEvidence`, trace và issues, hoặc trả `UPSTREAM_FAILED`, `INVALID_INPUT`, `CONFIGURATION_ERROR` hay `EVIDENCE_CONFLICT` với issues. Thiếu attestation tùy chọn giữ record `BUILT` và phát issue. Raw reference `cdm.raw.record.v1` định vị một record SQLite qua raw ID, environment/source ID, SHA-256 và adaptation pointer.

Policy kênh `soc.source-channel@1.0.0` kiểm profile ID/version, parser implementation/version, config ID/version, payload kind và root pointer trước khi chọn `eve_json`, `syslog_text` hoặc `gathered_facts_json`. Builder chỉ nhận attestation từ cấu hình đã được phê duyệt hoặc caller tin cậy. Scope gắn với raw record, digest, environment/source, binding nếu khai báo và khoảng hiệu lực. Rule event type phải khớp parser evidence.

Alias Ansible có ID/version/SHA-256 từ file cấu hình, giới hạn ở layout root không tiền tố. Chỉ các path draft đọc được chiếu trên bản sao JSON. Trace giữ pointer nguồn và đích, alias ref và raw ref. Mâu thuẫn trả `ANSIBLE_FACT_ALIAS_CONFLICT` và chặn đơn vị. Mốc thời gian SSH và Ansible chỉ được chuyển vào context khi có evidence hợp lệ. Builder giữ nguyên timestamp nguồn.

MappingInput Builder dùng contract nội bộ `soc_graphrag.cdm_core.contracts`. Cài backend từ lockfile rồi cung cấp đường dẫn artifact tường minh cho harness dữ liệu thật. [FIX-CDM-01](fix_cdm01_independence_report.md) · [Cách cấp test artifacts](../evaluation/README.md)

## Nguyên tắc một raw record

Mỗi lần gọi nhận một raw record và trả một kết quả cùng ID. Decoder không tách JSONL hoặc tách nhiều event từ một chuỗi text. Các bước sau chỉ nhận kết quả hợp lệ và dùng cùng ID, bytes gốc và source snapshot để truy vết. Payload đã decode là dữ liệu nội bộ. Mã lỗi và warning cố định phục vụ chẩn đoán mà không cần ghi raw payload hoặc credential.
