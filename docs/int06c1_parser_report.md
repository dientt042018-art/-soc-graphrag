# INT.06C-1 – Parser Contract, Interface, Registry & Service

## Contract thực tế

- `ParserService(registry).parse(adapted)` kiểm tra kết quả upstream, tra family ID, kiểm tra payload kind, rồi kiểm tra yêu cầu config trước khi dispatch. Khi chưa có resolver, config ID đã khai báo trả `CONFIGURATION_ERROR/PARSER_CONFIG_NOT_FOUND`.
- `Parser.parse(payload)` nhận bản sao tách biệt của payload và trả `ParserOutput` hoặc `ParserFailure`. Service kiểm tra dữ liệu đầu ra là JSON object và xây `ParsedRecord` cùng provenance từ Adapter. Handler lỗi dữ liệu chỉ trả mã cố định. Lỗi lập trình được ném ra.
- `ParsedRecord` giữ raw ID, digest, pointer, profile reference, parser reference, evidence và issues. `original_event_type` chỉ có nếu handler chỉ ra rule đã khớp. Producer giữ vai trò candidate. `ParserConfigReference` định nghĩa ID, version và SHA-256 cho bước resolve sau.
- `ParserRoute.family` dùng cú pháp ID sẵn có của Source Profile, tối đa 128 ký tự theo mẫu `[a-z0-9][a-z0-9._-]*`. Registry quyết định family nào khả dụng. Ca B-1 trước đây từ chối family hợp lệ vì ngoài danh sách nay dùng ID sai cú pháp và vẫn kiểm tra `INVALID_PROFILE`.

## Đối chiếu CDM5

`ParsedRecord.kind` và `data` cùng hình dạng với phần `parsed_record` của CDM5. `MappingInput` còn yêu cầu `SourceContext` và provenance theo processing run/unit. Các ID môi trường và nguồn đã có qua RawRecord. Việc cung cấp `source_type`, producer có căn cứ, trusted time context và danh sách raw refs của đơn vị xử lý thuộc bước Builder hoặc upstream tương ứng. [MappingInput và các model CDM5](../CDM5/mapping_engine/models.py) · [Ranh giới SourceContext](../CDM5/docs/mapping_engine_source_context_contract.md)

| Draft | Điều kiện đầu vào cần ở bước sau |
| --- | --- |
| [Suricata Flow](../CDM5/mapping_configs/suricata/flow.yaml) | Giữ hình dạng EVE, gồm `event_type=flow`, timestamp, địa chỉ và object `flow`. Rule Index cần token `suricata/flow` có căn cứ. |
| [OpenSSH Accepted](../CDM5/mapping_configs/linux_auth/ssh_login_accepted.yaml) | Parser cần tạo object `program=sshd`, `result=Accepted`, `timestamp_text`, `user`, `address` và `port`. Chuyển thời gian cần trusted time context khi bản ghi thiếu năm hoặc múi giờ. |
| [Ansible Host Facts](../CDM5/mapping_configs/ansible/host_facts.yaml) | Draft kỳ vọng snapshot theo host với hostname, thời điểm snapshot và các tên `ansible_*` tương ứng. Hai dạng fact rời `lsb` và `memory_mb` của mẫu B-3 chưa cung cấp các trường đó. |

Ba draft được đọc để đối chiếu cấu trúc. Route của từng profile được kiểm chứng bằng fixture. Việc hoàn thiện parser, resolve config và preflight production được chuyển sang C-2/C-3 và INT.06D.

## Kết quả

| Kiểm tra | Kết quả |
| --- | --- |
| `test_parser_foundation.py` | 29/29 PASS. Bao phủ dispatch, family mở rộng, config thiếu, kind mismatch, các mã lỗi dữ liệu, provenance, tính xác định và bảo toàn input. |
| Các bộ INT.06A/B | 192/192 PASS, gồm 84 Decoder, 74 Source Profile, 31 Generic Adapter và 3 kiểm thử tích hợp B-3. |
| Ruff | Lint và format check PASS trên 8 tệp Python liên quan. |

Tổng 221 PASS, 0 FAIL, 0 BLOCKED trên Python 3.12.16. Các ca C-1 dùng fixture handler trong tiến trình. Bộ A/B chạy lại cả ca SQLite tạm và mẫu B-3 cục bộ ở chế độ chỉ đọc.

## Tệp, sai lệch và giới hạn

- Thêm `normalization/parsers/{__init__,models,base,registry,service}.py` và `backend/tests/test_parser_foundation.py`.
- Cập nhật `source_adapter/models.py` và ca kiểm tra family trong `backend/tests/test_source_profiles.py`. Cập nhật `docs/int06_design.md` và thêm báo cáo này.
- Không phát hiện blocker. C-1 bao phủ dispatch và contract bằng fixture. Kết quả parsing thực tế, chất lượng mapping và trạng thái `READY` nằm ngoài phạm vi xác minh.
