# GraphRAG — Resolve QU Inference Budget

**N07 đạt. N04 vẫn hết output budget.** Chạy đúng hai lượt DeepSeek Flash qua Workspace API với Neo4j thật, một lượt mỗi case. Synthesis tắt. Hai lượt dùng cấu hình QUALITY.01C arm D với reasoning `high`, `max_output_tokens=8192`, provider timeout hiệu lực 90 giây và reader deadline 120 giây. Cấu hình chỉ có hiệu lực trong tiến trình thí nghiệm.

Request Workspace, selection, authority, instruction và schema khớp lượt trước. Harness so sánh wire payload và chỉ chấp nhận thay đổi `max_output_tokens` từ 3.072 lên 8.192. Snapshot và trusted context khớp trước và sau. Không thay đổi implementation ứng dụng.

## N04 · Alert và HTTP theo scoped IP identity

DeepSeek trả HTTP 200 với `incomplete_details.reason=max_output_tokens`. Cả 8.192 output tokens dùng cho reasoning. Raw text output là `[]`. Workspace công bố `INCOMPLETE`, không có operation, evidence, graph relationships hoặc lần đọc Neo4j trong request.

Oracle chỉ đọc vẫn tìm thấy 3 cạnh `SOURCE_IP` từ Alert tới identity trong `sensor:intranet_server`, và 72 cạnh từ HTTP tới một identity khác trong `host:intranet_server`. Hai identity cùng mang giá trị IP được hỏi. Đối chứng này yêu cầu kiểm tra ID đầu mút và nguồn ghi nhận. Kết quả live chưa kiểm chứng QU có tạo được phép đối chiếu đó hay reader có thực thi được chuỗi tương ứng. Ca này không có trang kết quả hoặc coverage công bố. Số 75 là cardinality của oracle, không phải số kết quả Workspace.

## N07 · Alert được chọn và nhánh SSH độc lập

Raw text output khớp với operation sequence đã parse.

```json
{"requests":[{"operation":"correlate","selected_seed":0,"rule":"alert_flow"},{"operation":"search","event":"ssh_login_accepted","status":1,"start_ms":1642757940000,"end_ms":1642758060000,"source_ref":19,"scope_ref":16,"account":"jhall"}]}
```

`Correlate` dùng đúng Alert được chọn và khớp cặp canonical EC.01 của fixture, với outcome `IDENTIFIER_MATCH_MS`. `Search` chạy độc lập và giữ tài khoản `jhall`, trạng thái thành công, nguồn OpenSSH của `mail`, scope `host:mail` và cửa sổ 16:39–16:41 UTC+07:00 ngày 21/01/2022. Search trả đúng SSH Event của oracle lúc 16:40:06 UTC+07:00. Workspace công bố ba Event trong hai nhánh. Cả hai coverage entries là `COMPLETE`, không có trang tiếp theo hoặc seed chưa kiểm tra.

> Bằng chứng hiển thị gồm 1 cặp tương quan EC.01 [E2].
>
> Bằng chứng hiển thị gồm 1 bản ghi ssh_login_accepted từ cùng một nguồn [E4].

Hai citation trỏ đúng cặp và Event. Câu dẫn deterministic vẫn lược tài khoản, host và thời gian, vốn có trong evidence và effective filters.

## Telemetry

| Ca | Input | Cached input | Output | Reasoning | Output còn lại | Provider | Workspace | USD ước tính |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| N04 | 2.977 | 2.816 | 8.192 | 8.192 | 0 | 38,812 s | 39,000 s | 0,004948 |
| N07 | 3.048 | 2.816 | 2.839 | 2.765 | 74 | 9,593 s | 10,578 s | 0,001747 |

Tổng ước tính **0,006694 USD** theo giá Flash ngoài giờ cao điểm cuối tuần. Reasoning đã nằm trong output và được tính một lần. Đây là chi phí tính từ telemetry, chưa đối soát hóa đơn. [Bảng giá DeepSeek](https://api-docs.deepseek.com/quick_start/pricing/)

Artifact `data/graphrag-context-budget-live.jsonl` lưu đúng hai lượt cùng payload, raw output, effective filters, graph, evidence, citations, oracle và kết quả fingerprint cuối.
