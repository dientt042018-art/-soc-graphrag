# QUALITY.03D — Minimal Synthesis Contract Correction

## Nguyên nhân và thay đổi

| Lỗi đã quan sát | Sửa tối thiểu |
| --- | --- |
| Restricted có ba path dùng chung alias của Account ngoài identity scope | Payload runtime chỉ gửi `{"scope_eligible": false}` cho endpoint bị hạn chế. Bỏ alias, scope, identity value và entity type. Cạnh, role và Event occurrences được phép vẫn giữ nguyên |
| U15 và H02 gắn `correlation` cho tương cận thời gian và physical path | Đổi enum nội bộ sang `canonical_correlation` và mô tả ba loại trong schema. `observation` bao gồm observed facts, physical relationships và temporal proximity. `canonical_correlation` cần citation của verified pair. `assessment` là nhận định có điều kiện. Validator vẫn từ chối loại claim không phù hợp |
| H01 bị chặn vì “hai bản ghi” | Thu hẹp bộ lọc số viết bằng chữ, bỏ các danh từ Event và record khỏi quy tắc bắt lượng từ. Giữ chặn chữ số, cụm exact/observed count và các mẫu đếm pair hoặc identity đã có |
| H01 mô tả PID match như điều kiện thiếu, U15 chưa phân biệt trường bị omit và evidence không tồn tại | Instruction yêu cầu giữ nguyên authoritative statistics và điều kiện đã được canonical rule xác minh. Cần phân biệt thông tin không gửi trong sample với evidence không tồn tại. Chỉ thêm diễn giải có giá trị và tránh lặp facts hoặc caveat |

Kind chỉ dùng giữa provider và validator. Public Workspace vẫn nhận text có citation và metadata của generation. Không có alias cho kind cũ và không tự đổi nhãn output. All-or-nothing validation và deterministic fallback giữ nguyên.

## Restricted payload trước và sau

```json
{"entity":"entity-1","scope":null,"scope_eligible":false,"entity_type":"Account"}
```

Ba paths trước đây có cùng giá trị trên. Runtime payload mới gửi riêng ở mỗi path.

```json
{"scope_eligible":false}
```

Replay byte JSON thực tế ở ranh giới nhận payload của scripted provider xác nhận cả ba path giữ các Event được phép nhưng không còn bất kỳ định danh nào để nối restricted identity. Các giá trị quan sát thuộc Event vẫn được giữ theo authority đã có.

## Replay và regression

| Ca | Bản sao đã sửa | Kết quả |
| --- | --- | --- |
| U15 | Sửa claim về tương cận thành observation và giới hạn kết luận trong sample. Chỉnh assessment để tránh diễn giải trường bị omit thành không có evidence | 6/6 qua validation |
| H01 | Đổi nhãn ở claim verified pair. Giữ cụm “hai bản ghi” và nói rõ PID match đã được rule xác minh, còn định danh phiên cần bằng chứng khác | 6/6 qua validation |
| H02 | Physical relationship là observation. Giữ các citation xác minh SOURCE_IP và Flow expansion | 6/6 qua validation |

Tổng cộng **18/18 claim** qua replay sau khi chỉnh thủ công. Raw trace live giữ nguyên từng byte. Ba answer replay giữ nguyên deterministic prefix, coverage và citation refs. Một claim U15 phải diễn đạt lại giới hạn theo sample vì bộ lọc hiện tại vẫn chặn cụm phủ định rộng. Không thay regex để cho riêng câu đó qua.

Bộ 18 scripted trials của QUALITY.03C giữ nguyên năm trường hợp hợp lệ và 13 fallback mong đợi. Kết quả bao gồm sai số, citation sai hoặc ngoài sample, physical path giả canonical, kết luận quá authority hay coverage, provider error và context limit. Regression backend đạt **91 test**, gồm provider mock và isolated Neo4j security. Replay không phải bằng chứng DeepSeek sẽ tuân theo instruction mới.

## Runtime và giới hạn

`generation.py` tăng từ 400 lên 407 physical LOC. Đây là file runtime duy nhất thay đổi. Deterministic response, QU, retrieval, knowledge graph và inference settings giữ nguyên. DeepSeek calls bằng 0. Synthesis tiếp tục mặc định tắt.

Validator vẫn có thể bỏ sót số liệu viết bằng từ ngoài mẫu nhận diện. Mã citation hợp lệ và kind đúng không chứng minh nội dung được evidence hỗ trợ. Việc bỏ alias ở path trái scope chặn liên kết identity qua payload, trong khi các giá trị quan sát được phép vẫn có thể xuất hiện trên Event.

[Artifact trước/sau](../data/quality03d-synthesis-contract-replay.json) chứa instruction, schema, Restricted payload và từng corrected claim. [Negative regression artifact](../data/quality03d-synthesis-negative-regression.json) chứa scripted outputs và fallback thực tế. Không chạy live validation bổ sung.
