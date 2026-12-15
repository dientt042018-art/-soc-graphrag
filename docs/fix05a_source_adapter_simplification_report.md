# FIX.05A – Simplify Source Adapter

## Kết quả

Source Adapter đã trở thành bước trích xuất tùy chọn. Trên Development Dataset ở `D:\SOC-Datasets\russellmitchell_development`, **266/266** bản ghi có trạng thái `BYPASSED` và giữ đúng object `DecodeResult`, raw bytes, source snapshot, log hint và Time Context. **52 Flow + 29 OpenSSH** tạo Candidate Event 4001/3002 với thời gian khớp nguồn. **185** bản ghi của sáu nhóm chưa hỗ trợ dừng ở stage `PARSE` với `PARSER_ROUTE_NOT_FOUND`.

## Contract và thay đổi

- **Adapter** nhận `DecodeResult`. Điều kiện match dùng producer, các điều kiện log/source hint nếu khai báo và loại dữ liệu Decoder đã xác thực. So rule trước khi trích pointer để phân biệt payload thiếu trường với việc không có rule. Registry rỗng và không có rule phù hợp đều trả `BYPASSED`. Một rule trả `ADAPTED` kèm payload trích và reference ID/version/SHA-256. Lỗi pointer, giá trị sai kind hoặc text không hợp lệ trả `REJECTED`. Nhiều match trả `CONFIGURATION_ERROR/PROFILE_AMBIGUOUS`. Kết quả lỗi không mang payload một phần.
- **Parser Service** nhận trực tiếp `DecodeResult` hoặc `AdaptedRecord`, cũng nhận `AdaptResult` để pipeline chuyển tiếp. Route thuộc Parser Service theo archived producer và log hint, với các canonical types, legacy hints và mapping source types cũ. Parser ref/config ref giữ nguyên. `ParsedRecord` giữ decode gốc và adaptation tùy chọn.
- **Builder** đọc producer từ `RawRecord.source`, dùng original event type và mapping source type từ `ParsedRecord`. `PreparationTrace.adaptation_reference` có thể là `None`. Raw reference vẫn giữ raw ID, SHA-256, environment/source ID và pointer gốc. Pointer là chuỗi rỗng cho record trực tiếp. Với collector, pointer là `/message` và raw vẫn chứa cả JSON envelope.
- **Cấu hình** bỏ ba profile root passthrough. Rule duy nhất được cung cấp là `openssh.collector` cho JSON OpenSSH có hint `ssh_login_accepted`. SSH text trực tiếp không khớp rule đó. Parser route Ansible cũ được giữ cho caller đang sử dụng. Ansible nằm ngoài Development Dataset.
- **Đã bỏ khỏi Adapter** `ParserRoute`, parser config ID, `DetectionConfig`, counters `required_paths_matched`/`equals_matched`, producer candidate, original event type và mapping source type. Bỏ selector riêng và các DTO lỗi/trace chỉ dùng cho contract chọn profile cũ. Giữ JSON Pointer, loader/registry snapshot và kiểm tra loại dữ liệu đầu ra.

## Kiểm chứng

| Phạm vi | Kết quả |
|---|---|
| Development thực tế | 266 SHA-256 khớp provenance. 266 bypass nguyên object. 52 Flow và 29 SSH mapped/built. Đối chiếu epoch ms với timestamp gốc, dùng đúng Time Context theo SHA-256 của từng SSH record. 185 nhóm chưa có route báo đúng lỗi Parser. |
| Adaptation JSON | Các ca nested pointer, copy riêng object trích, pointer thiếu, kiểu sai, text rỗng/NUL, ambiguity và registry rỗng đều đạt. Collector fixture đi qua Parser SSH, giữ metadata, pointer và Time Context trên raw gốc. |
| Raw repository | Fixture tổng hợp dùng SQLite tạm xác nhận raw bytes, raw digest, receipt và trạng thái PENDING giữ nguyên qua bypass. |
| Suite tập trung | **191 PASS, 1 SKIP** cho Source Adapter/Profile và Parser Foundation/Config/Structured. Ca skip dùng pack lịch sử tùy chọn. |
| So sánh DS.03 | Cùng năm module regression được **63 PASS, 30 FAIL, 5 SKIP**, từ 62 PASS, 31 FAIL, 5 SKIP. Ca hai event của một producer đã pass sau khi fixture chuyển route sang Parser Service. Ba mươi failure còn lại trùng danh sách DS.03, gồm producer attestation cũ, `match.when` và các guard được ghi trong audit. |
| Kiểm tra mở rộng | Lượt Adapter/Parser + Builder/Mapping Runtime được **264 PASS, 32 FAIL, 4 SKIP**. Các lỗi ngoài nhóm Mapping gồm sáu ca kỳ vọng config Flow/Ansible kiểm cấu trúc và một ca giới hạn Text Parser. Hai ca Decoder test riêng vẫn pin migration 0001–0008, workspace đã có 0009. |
| Công cụ | Ruff check/format và Git diff whitespace đạt. Thu thập toàn bộ pytest thành công. Không chạy full suite hay Toolkit/Kafka/Neo4j thật. |

Development lấy bytes bằng offset/length trong provenance DS.02. Time Context SSH được đối chiếu với 29 dòng cùng digest trong pack Simulator tại chỗ, chỉ đọc. Pack tại chỗ hiện có 134 dòng và vượt giới hạn verifier 135 dòng lịch sử, nên ca pack lịch sử không được dùng làm kết quả nghiệm thu DS.02.

## File thay đổi

- `normalization/source_adapter/{__init__,base,generic_adapter,models,service}.py`, xóa `selector.py`.
- `normalization/parsers/{models,service}.py` và `normalization/pipeline.py`.
- `normalization/mapping_input/{builder,models,provenance,source_context,attribution}.py`.
- `resources/source_profiles/` thay ba profile passthrough bằng `openssh_collector.json`.
- `scripts/verify-{source-adapter,parsers,mapping-input,mapping-runtime}.py` chuyển sang contract mới.
- Các test `test_source_{adapter,adapter_integration,profiles}.py`, `test_parser_{foundation,config,integration}.py`, `test_{structured,text}_parser.py`, `test_mapping_{input_builder,runtime_integration}.py` và báo cáo này.

## Phụ thuộc cho bước sau

Chưa thêm route, parser config hay mapping cho Alert, DNS, Apache và ba loại Audit. Đưa kiểm tra phân biệt loại sự kiện về Parser là công việc tiếp theo. Lỗi Alert mang hint `flow` trong DS.03 vẫn cần kiểm tra consistency trong config Flow trước khi mở rộng route. Chuỗi collector được thử bằng fixture, chưa nghiệm thu đủ 37 dòng Research. Các hợp đồng producer evidence và fixture lịch sử còn cần đồng bộ với chính sách hiện hành.
