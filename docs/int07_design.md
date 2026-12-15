# INT.07 – CDM5 và mapping OCSF

## Ranh giới tích hợp

SOC giữ luồng chuẩn bị đầu vào ở INT.06. `soc_graphrag.cdm_core` chứa runtime được kế thừa từ CDM5. `cdm_core.contracts` giữ một type identity dùng chung cho Builder, Mapping Runtime và Event Builder. `cdm_core.schema_snapshot` nạp bản OCSF 1.7.0 đã pin trong `resources/ocsf/` hoặc tài nguyên được đóng gói trong wheel. [FIX-CDM-01](fix_cdm01_independence_report.md)

## Mapping snapshot

`MappingRegistry.from_directory()` mặc định dùng `resources/mapping_configs/`, định vị từ source checkout. Caller có thể truyền thư mục tuyệt đối khác và dùng chung một `SchemaSnapshot` cho nhiều tập cấu hình. Mỗi YAML được CDM5 `ConfigPreflight` kiểm và chuyển thành một `PreparedMapping`. CDM5 xác thực cú pháp reference, định dạng, version, đích OCSF, transform, enum và khả năng phủ các required target. Harness đối chiếu độ phủ tham chiếu với `MappingInput` thật.

Registry giữ `SchemaSnapshot`, tuple các `PreparedMapping` và một CDM5 `RuleIndex`. `references` trả identity gồm mapping ID, version, SHA-256 của bytes file và OCSF target. `get_prepared(ref)` chỉ trả mapping khớp toàn bộ ref. `PreparedMapping.config` cung cấp bản sao tách rời. Thay đổi file yêu cầu dựng snapshot mới. Nếu hai mapping cùng ID xuất hiện, CDM5 báo `DUPLICATE_MAPPING_ID` hoặc `MULTIPLE_ACTIVE_VERSIONS`.

`classifier()` dùng RuleIndex gốc của snapshot. Cặp producer và original event type phải có căn cứ từ Builder hoặc caller tin cậy. Nhiều match trả `RULE_CONFLICT`. Khi có draft, loader mặc định từ chối cả tập với `DRAFT_NOT_ALLOWED`. Harness bật `allow_draft=True` tường minh, còn trạng thái trên đĩa tiếp tục là `draft`.

## Tài nguyên

| Mapping | Revision | Class / activity / type |
| --- | --- | --- |
| `suricata.flow` | `0.2.0` | Network Activity `4001 / 6 / 400106` |
| `linux_auth.ssh_login_accepted` | `0.1.0` | Authentication `3002 / 1 / 300201` |
| `ansible.host_facts` | `0.1.0` | Device Inventory Info `5001 / 2 / 500102` |

Suricata thêm token `ipv6-icmp` vào lookup protocol. OpenSSH dùng `timestamp_text` cùng trusted context từ upstream. Ansible đọc alias có trace của Builder từ snapshot đã qua Parser. INT.07A/B dừng ở preflight cấu hình và Classification. [Báo cáo runtime](int07a_runtime_report.md) · [Báo cáo mapping](int07b_mapping_config_report.md)

## Thực thi mapping

`MappingService(registry, time_zones=...).map(built: BuildResult) -> MappingResult` kiểm `MappingInput`, `SourceEvidence` và raw provenance từ Builder. Trace của Builder giữ digest của envelope, binding đã archive, thời điểm nhận và producer attestation đã được chấp nhận. Service kiểm lại tính nhất quán của trace và sidecar trước khi gọi CDM5. Digest giúp phát hiện envelope bị sửa trong tiến trình. Thẩm quyền cấp attestation vẫn thuộc caller nội bộ tin cậy hoặc cấu hình đã được quản trị phê duyệt.

Classification và runtime dùng chung `RuleIndex` và `SchemaRegistry` của snapshot. Chỉ `CLASSIFIED` với đầy đủ mapping ID, version, config SHA-256 và OCSF target khớp snapshot mới được thực thi. `MappingResult` giữ quyết định Classification và đối tượng `MappingExecutionResult` gốc nếu runtime đã chạy. Đối tượng này mang staged writes, rule trace, mapping issues, source usage, required targets và provenance. Lỗi hợp đồng ở ranh giới có mã riêng. Nếu reference lệch sau Classification, kết quả giữ `CLASSIFIED` và ghi `MAPPING_REFERENCE_MISMATCH`.

Caller có thể truyền các `ZoneInfo` đã nạp sẵn cho CDM5. Năm và timezone đến từ trusted time evidence. Với draft, việc opt-in vẫn diễn ra khi nạp Registry. Harness RussellMitchell có opt-in riêng cho attribution giới hạn theo archive và từng record. [Báo cáo INT.07C](int07c_mapping_runtime_report.md)

## Tạo OCSF candidate

`EventBuilderService(registry).build(mapped: MappingResult) -> EventBuildResult` dùng cùng instance của `MappingRegistry` đã thực thi Mapping Runtime. `MappingResult` giữ reference tới registry và đúng `PreparedMapping` đã chọn. Service chỉ chuyển tiếp execution committable của một quyết định `CLASSIFIED` sau khi đối chiếu toàn bộ mapping reference, schema version/compile version/SHA-256 và provenance với sidecar. Resource được giữ trong snapshot đã nạp, nên bước dựng candidate không cần đọc YAML hoặc chạy lại classifier hay transforms.

`EventBuildResult.native` giữ kết quả Event Builder gốc nếu CDM5 đã chạy. Trường hợp dừng ở boundary, `gate_issue` giữ lý do, và `mapping` bảo toàn Classification, Mapping Runtime và diagnostics gốc. CDM5 kiểm cấu trúc và dựng bản sao OCSF độc lập. `SourceEvidence`, preparation/alias trace, mapping reference, schema digest, processing IDs, raw references có thứ tự và transform/rule trace nằm ngoài JSON candidate. Candidate thành công ở `PENDING_VALIDATION` với Toolkit `NOT_RUN` và evidence quality `NOT_ASSESSED`. Kết quả từ chối ở `HOLD`. [Báo cáo INT.07D](int07d_event_builder_report.md)

## Validation và normalized persistence

`ValidationService` chuyển candidate qua Toolkit và Processing Decision. `NormalizedStorageService.persist(ValidationGateResult)` lưu khi quyết định là `READY` và có quyền lưu normalized. Hai bước có trạng thái riêng. Một lỗi ghi SQLite giữ nguyên quyết định Core. [Báo cáo INT.07E](int07e_validation_quality_gate_report.md)

Kiến trúc SQLite-only thay thế phương án Normalized JSONL + SQLite. Migration 0003 thêm `normalized_events` và `normalized_event_raw_refs` vào SQLite hiện có. Snapshot UTF-8 đã được Toolkit kiểm định lưu dưới dạng JSON TEXT. Report và raw payload lưu dạng BLOB. JSONL được giữ làm định dạng export cho giai đoạn sau.

UUIDv5 của event dựa trên environment, source, processing run và processing unit. Transaction `BEGIN IMMEDIATE` kiểm raw evidence và ghi event với ordered raw references. Replay cùng payload và lineage trả bản đã lưu, gồm report Toolkit đầu tiên. Payload hoặc lineage khác trong cùng identity phát conflict. [Báo cáo INT.07F](int07f_normalized_persistence_report.md)

## Normalization Worker

`NormalizationPipeline.process(raw, identity)` điều phối Decoder, Adapter, Parser, MappingInput Builder, Mapping, Event Builder, Validation và Normalized Storage trên cùng mapping snapshot. Pipeline giữ kết quả upstream tại stage dừng, mã diagnostics, processing decision và kết quả ghi nếu có. Sau Parser, runtime kiểm producer approval trong source snapshot và chuyển attestation hợp lệ qua `BuildContext`. MappingInput Builder vẫn kiểm phạm vi raw record, source và semantic evidence. Evidence provider được truyền tường minh có thể thay đường runtime cho caller nội bộ. Archive verifier dùng đường này khi có opt-in.

Approval được cập nhật qua Source Registry trong transaction quản trị. Gateway lấy cấu hình khi authorize và Raw Storage giữ cấu hình trong snapshot. Worker kiểm thời gian nhận và authorize so với cửa sổ hiệu lực và thời điểm áp dụng. Retry đọc lại cùng snapshot. Reference chứa policy ID, revision, scope và digest của approval đã áp dụng, đi cùng approval reference trong `SourceEvidence`. INT.07F lưu raw reference để truy ngược đến source snapshot. Trusted time tiếp tục là bằng chứng độc lập. [Báo cáo FIX-ATTR.01](fix_attr01_runtime_attribution_report.md)

Worker dùng khóa file do hệ điều hành quản lý theo SQLite path. Worker claim từng record từ micro-batch và ghi processing run/unit ID cùng digest mapping/schema snapshot trong một transaction ngắn. Các bước normalization và Toolkit chạy ngoài transaction claim. `COMPLETED` giữ riêng `READY` hoặc `HOLD`. Lỗi vận hành có thể vào `RETRY_WAIT`, lỗi vĩnh viễn hoặc hết retry vào `FAILED`.

Sau khi lấy khóa, worker phục hồi `PROCESSING`. Nếu đã có normalized event cùng scope, run/unit và raw link, worker khôi phục `COMPLETED`. Nếu chưa có commit, worker giữ identity và tiếp tục trong retry budget. Mapping/schema snapshot khác làm dừng lần xử lý tiếp theo cho identity đó. [Báo cáo INT.07G](int07g_normalization_worker_report.md)

## INT.07H – Knowledge Graph Data Handoff

`NormalizedStorageService.read_graph_events(environment_id, *, source_id=None, limit=50, after_event_id=None)` trả một `GraphHandoffPage` gồm normalized event đủ graph eligibility và ordered raw references. Environment bắt buộc, source tùy chọn. Mỗi trang tối đa 100 event. Repository đọc event và raw references trong cùng SQLite read transaction, kiểm digest và toàn vẹn raw evidence, rồi chuyển snapshot đã lưu cho caller.

Thứ tự tăng dần theo `event_id`. Caller giữ cùng scope qua các trang và dùng `next_after_event_id` của trang trước. Cursor dùng để duyệt một tập cố định, độc lập với timestamp trong log. Mỗi trang đọc snapshot SQLite riêng. Khi dữ liệu đổi giữa hai trang, mức đảm bảo chỉ áp dụng trong từng trang.

INT.07I nghiệm thu Data Pipeline đến Normalized Storage. Knowledge Graph được cập nhật tăng dần theo yêu cầu của Analyst. INT.08E chịu trách nhiệm projection state, đồng bộ và recovery sau khi có Graph Schema và Graph Projection. Graph Outbox đầy đủ là phương án tùy chọn. [Roadmap hiện hành](roadmap.md) · [Báo cáo INT.07H](int07h_knowledge_graph_handoff_report.md)

## INT.07I – Data Pipeline Acceptance

Verifier điều khiển Simulator qua HTTP, gửi tới Gateway thật, rồi đối chiếu Kafka readback và receipt ở SQLite. Raw Consumer commit offset sau khi archive. Normalization Worker áp dụng approved source configuration từ snapshot và chạy đến Toolkit cùng Normalized Storage. Các ca restart dừng từng worker để tạo backlog tại SQLite hoặc Kafka rồi đối chiếu identity và dữ liệu đã commit sau khi chạy lại.

Đầu ra nghiệm thu dùng `read_graph_events()` để duyệt event đủ graph eligibility trên tập đã ổn định. HTTP accepted, raw archived và normalized committed được đo riêng. Phạm vi kết thúc ở giao diện đọc cho Knowledge Graph. [Báo cáo INT.07I](int07i_data_pipeline_acceptance_report.md)
