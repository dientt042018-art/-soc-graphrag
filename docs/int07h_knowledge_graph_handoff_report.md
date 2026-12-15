# INT.07H – Knowledge Graph Data Handoff

## Interface

```python
NormalizedStorageService.read_graph_events(
    environment_id,
    *,
    source_id=None,
    limit=50,
    after_event_id=None,
) -> GraphHandoffPage
```

Environment UUID là bắt buộc. Có thể giới hạn theo source UUID. Mỗi trang trả tối đa 100 event đủ graph eligibility đã commit. `GraphHandoffPage.items` chứa `GraphHandoffItem`, gồm `NormalizedEvent` đã lưu và raw references theo thứ tự `ordinal`. Event giữ ID, UTF-8 payload JSON, SHA-256, event time, scope, processing run/unit, mapping và schema references, transform revisions và validation report.

Repository đọc event và raw references trong cùng transaction chỉ đọc. Đường đọc tái sử dụng cách dựng event, đọc ordered refs và đối chiếu raw evidence của Normalized Storage. Nó cũng kiểm digest payload, report và tính liên tục của raw reference ordinal. Bất nhất integrity làm lỗi cả trang.

Trang sắp xếp tăng dần theo `event_id`. Truyền `next_after_event_id` vào `after_event_id` của lần đọc tiếp theo với cùng scope. Giá trị `None` đánh dấu hết trang. Mỗi trang có SQLite snapshot riêng. Cam kết duyệt đủ và duy nhất áp dụng cho một tập cố định. Cursor dùng để duyệt trang, độc lập với event time. INT.08E sẽ định nghĩa checkpoint đồng bộ xử lý cả log đến muộn.

## Kiểm chứng

Verifier FIX-ATTR.01 dùng 137 raw records, SQLite tạm, approved source configuration và Toolkit CLI thật. Chế độ `--verify-graph-handoff` đọc lại output đã commit bằng page limit 17 và so sánh toàn bộ event cùng ordered raw references với dữ liệu đã lưu.

| Phạm vi | Event đã bàn giao | Số trang |
| --- | ---: | ---: |
| Environment development | 102 | 6 |
| Suricata | 100 | 6 |
| Ansible | 2 | 1 |

102 event có ID duy nhất và đầy đủ theo baseline. Kiểm thử tập trung bao phủ scope, eligibility chưa commit, tập rỗng, timestamp trùng, page limit, raw references có nhiều phần tử, integrity và việc đọc giữ nguyên các bảng SQLite. Fixture SQLite dùng Toolkit mock để tạo đầu vào. Verifier dùng Toolkit thật để tái tạo baseline, còn handoff chỉ đọc các snapshot đã commit.

```powershell
uv run --project backend --locked python -B scripts/verify-normalization-worker.py --allow-draft --sample "D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl" --archive "D:\CDM5\russellmitchell_no-pcaps.zip" --use-runtime-approval --verify-graph-handoff
```

| Kiểm thử | Kết quả |
| --- | --- |
| Normalized Storage và Normalization Worker | 33 PASS, gồm 10 ca handoff mới |
| Full backend pytest, gồm fixture RussellMitchell | 1.145 PASS, 786 subtest PASS, 0 FAIL, 0 SKIP, 1 cảnh báo deprecation từ Starlette TestClient |
| Ruff check và format | PASS |

## Thay đổi và phạm vi tiếp theo

- Bổ sung interface và DTO trong `normalized_storage/{repository,service,models,__init__}.py`.
- Bổ sung test trong `backend/tests/test_normalized_storage.py` và chế độ handoff trong `scripts/verify-normalization-worker.py`.
- Cập nhật thiết kế INT.07 và ghi các mốc triển khai trong roadmap Markdown, có liên kết với hồ sơ Word baseline.

INT.07I nghiệm thu Data Pipeline đến Normalized Storage. INT.08E phụ trách trạng thái projection, synchronization và recovery sau khi có Graph Schema và Graph Projection. Graph Outbox đầy đủ là phương án tùy chọn. INT.07H dùng schema SQLite hiện hành. [Thiết kế INT.07](int07_design.md) · [Roadmap hiện hành](roadmap.md)
