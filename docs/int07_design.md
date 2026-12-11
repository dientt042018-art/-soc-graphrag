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
