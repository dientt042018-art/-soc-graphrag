# INT.07E – Validation & Evidence Quality Gate

## Nghiệm thu

ValidationService được nghiệm thu trên Windows AMD64 với Toolkit CLI v0.9.0 và OCSF compiled schema 1.7.0. Lượt RussellMitchell có archive attribution trả `READY` cho 100 Suricata và 2 Ansible. Lượt tắt attribution đưa 0 candidate vào Toolkit.

## Contract

`ValidationService.validate(built: EventBuildResult) -> ValidationGateResult` nhận kết quả Event Builder SOC. Kết quả giữ nguyên `build` và có `decision: ProcessingDecisionResult | None`. Candidate bị từ chối hoặc thiếu trả `HOLD`, `NOT_RUN` và `NOT_ASSESSED`, giữ nguyên diagnostics qua `build`. Toolkit và decision engine chỉ được gọi khi có native candidate đã build.

`ToolkitAdapter.validate(built.native, enrich=False)` kiểm candidate gốc. Service truyền kết quả Toolkit, Classification, native BuildResult và SourceEvidence vào `EvidenceInput`. `ProcessingDecisionEngine` đánh giá evidence một lần và quyết định `READY`, `HOLD` hoặc `RETRY`. Hai cờ eligibility lấy trực tiếp từ policy Core.

Handoff cho checkpoint sau dùng nguyên `result.decision.toolkit_result.final.json_bytes` khi `eligible_for_normalized_storage` là true. `validation_payload_sha256` nối bytes với `toolkit_report_reference.input_sha256`. Report reference giữ correlation ID, bytes report và SHA-256 của report. Processing run/unit IDs, environment/source IDs, ordered raw refs, mapping reference và transform revisions đến từ provenance gốc. INT.07E trả kết quả trong bộ nhớ và độc lập với backend lưu trữ.

## Toolkit CLI

Installer hiện có đã cài đúng release Windows AMD64 và xác nhận output `ocsf-toolkit v0.9.0`. Core tiếp tục xác minh executable, schema và version khi chạy. [Toolkit installer](../tools/ocsf-toolkit/README.md)

| Artifact | SHA-256 |
| --- | --- |
| Toolkit release ZIP | `57e2dbd412f61bfc8b5940655b8d16f605bb6ee488a502f3dd5a379ac2267cae` |
| Toolkit executable | `0b3e76b00797728baed9a6a351f271b942e1701f59d6442611a8caec4142cd22` |
| OCSF compiled schema | `ab3f913a0c94f802b50cfea83514deed7e5da3c83de877647eb06dd28ead99dd` |

Fixture Suricata hợp lệ có đủ evidence trả CLI exit `0`, `VALID`, `SATISFIED` và `READY`. Fixture thay `severity_id` bằng chuỗi trả CLI exit `1` và finding lỗi tại `severity_id`. Core trả `INVALID`, `CONFLICT` và `HOLD` vì candidate sai schema và mâu thuẫn với staged write. Fixture bỏ attribution refs vẫn `VALID` nhưng evidence `INSUFFICIENT` và quyết định `HOLD`. Cả ba giữ nguyên snapshot bytes, payload SHA-256, report và provenance qua handoff.

## Dữ liệu thực

Lượt bật archive attribution theo policy `russellmitchell-archive-v1` và opt-in draft. SQLite tạm bảo toàn raw bytes, receipts và `PENDING` của cả 137 bản ghi.

| Nguồn | Raw | Candidate | VALID / NOT_RUN | SATISFIED / NOT_ASSESSED | READY | HOLD | RETRY |
| --- | ---: | ---: | --- | --- | ---: | ---: | ---: |
| Suricata | 100 | 100 | 100 / 0 | 100 / 0 | 100 | 0 | 0 |
| OpenSSH | 29 | 0 | 0 / 29 | 0 / 29 | 0 | 29 | 0 |
| Ansible | 8 | 2 | 2 / 0 | 2 / 0 | 2 | 0 | 0 |
| **Tổng** | **137** | **102** | **102 / 29** | **102 / 29** | **102** | **29** | **0** |

Verifier hoàn tất `102/102` CLI validation và trả `COMPLETED`. Không có invalid, warning hoặc operational error trên 102 candidate. OpenSSH giữ `PRODUCER_EVIDENCE_MISSING` và `TRUSTED_SYSLOG_TIME_MISSING` từ upstream. Sáu Ansible facts fragments dừng tại Parser với `INVALID_RECORD_STRUCTURE`, trước khi có kết quả gate.

| Nguồn khi tắt attribution | Raw | Candidate | Toolkit calls | HOLD |
| --- | ---: | ---: | ---: | ---: |
| Suricata | 100 | 0 | 0 | 100 |
| OpenSSH | 29 | 0 | 0 | 29 |
| Ansible | 8 | 0 | 0 | 2 |
| **Tổng** | **137** | **0** | **0** | **131** |

Tất cả 131 kết quả gate ở `NOT_RUN` và `NOT_ASSESSED`. Sáu Ansible fragments vẫn dừng tại Parser. Summary của lượt này là `NOT_EXERCISED`.

## Hiệu năng đo được

Lượt CLI thật tuần tự hoàn tất 102 candidate. Tổng thời gian trong `ValidationService.validate` cho 102 candidate là **13,83 giây**, tương đương **7,38 candidate/giây**. Tổng trường `validation.execution.elapsed_seconds` là **6,59 giây**. Thước đo gate gồm integrity/version check, gọi Toolkit, đọc report và decision. Phạm vi đo loại thời gian nạp archive, SQLite và các bước trước gate. Kết quả là một lượt đo cục bộ. Lượt không có Toolkit trước nghiệm thu và lượt tắt attribution không có throughput kiểm định.

## Kiểm thử và file

| Kiểm tra | Kết quả |
| --- | --- |
| INT.07E pytest | 8 PASS |
| Full backend pytest | 1.094 PASS, cộng 786 subtest đạt |
| Verifier CLI thật có attribution | 102/102 hoàn tất |
| Verifier tắt attribution | 0 lượt Toolkit, 131 HOLD |
| Verifier chế độ INT.07D | SHA-256 JSON summary khớp baseline |
| Ruff check/format, uv lock check và sync sạch | PASS |

Các ca missing executable và timeout kiểm `UNAVAILABLE` với `RETRY` khi đủ evidence. Timeout kèm thiếu evidence trả `HOLD` theo precedence hiện hành. Timeout mô phỏng ở subprocess validation, dùng binary và probe version thật. Hai ca upstream thất bại dùng spy xác nhận Toolkit không được gọi. Kiểm chứng dùng SQLite tạm và CLI cục bộ. Full pytest phát một cảnh báo deprecation Starlette TestClient về HTTPX.

- `backend/src/soc_graphrag/modules/normalization/validation/{__init__,models,service}.py` được rà soát và chuẩn hóa format. Contract và thuật toán tích hợp hiện có đạt kiểm thử.
- `backend/tests/test_validation_gate.py` thêm 8 ca tích hợp ở ranh giới SOC.
- `scripts/verify-event-builder.py` kiểm lineage, snapshot, report và digest cho cả valid lẫn invalid validation hoàn tất. Thống kê tách thời gian candidate thực sự hoàn tất khỏi thời gian xử lý upstream HOLD. Tùy chọn `--validate` vẫn là opt-in.
- `docs/int07e_validation_quality_gate_report.md` ghi kết quả nghiệm thu.

## Chạy lại

```powershell
$pack = 'D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl'
$archive = 'D:\CDM5\russellmitchell_no-pcaps.zip'
uv run --project backend --locked python -B scripts/verify-event-builder.py --allow-draft --sample $pack --archive $archive --allow-archive-attribution --validate
uv run --project backend --locked python -B scripts/verify-event-builder.py --allow-draft --sample $pack --archive $archive --validate
```

## Giới hạn

Archive attribution chỉ cấp bằng chứng trong lượt kiểm chứng. OpenSSH thực tế cần producer evidence và trusted year/timezone. Toolkit CLI được nghiệm thu trên artifact Windows AMD64. Mốc `READY` xác nhận eligibility theo policy hiện hành. Handoff sang INT.07F vẫn dùng bytes đã validation từ Core.
