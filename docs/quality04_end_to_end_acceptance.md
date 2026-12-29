# QUALITY.04 — GraphRAG End-to-End Acceptance

**Phù hợp thử nghiệm có giám sát với dữ liệu đã xác minh.** Luồng scripted qua public Workspace API đi từ câu hỏi đến evidence, graph, citations và câu trả lời trực tiếp. Lượt này chưa đủ để kết luận sẵn sàng sử dụng độc lập trong SOC. Kiểm thử browser và probe live trước đó đo các phần khác nhau của hệ thống.

## Kiến trúc và luồng thực tế

```mermaid
flowchart LR
    UI[Workspace frontend] --> API[Public Workspace API]
    API --> CTX[Resolve trusted context]
    CTX --> QU[Query Understanding]
    QU --> R1["Search · EntitySearch · Traverse · Aggregate · Correlate · Inspect"]
    R1 --> KG[Neo4j và nguồn xác minh]
    R1 --> RG[Projection và deterministic answer]
    RG --> UI
    RG -. opt-in nội bộ .-> SYN[Synthesis trên evidence đã xác minh]
    SYN --> RG
    UI --> ARC[Citation và archive grant theo request]
```

Frontend lấy target và môi trường từ endpoint context. API kiểm origin loopback, cloud approval và selector được phép. Workspace truyền context đã resolve cho QU và reader. Dispatcher dùng ordinal và endpoint có kiểu để nối sáu operation. Reader kiểm nguồn, scope, thời gian và provenance khi đọc KG. Projection giữ Event, scoped Entity, physical path, canonical pair, exact/observed count và coverage. Workspace dựng câu trả lời deterministic cùng references mà giao diện dùng để mở evidence hoặc Inspect.

Đường mặc định không gọi synthesis. Đường opt-in Python dùng cùng projection và reader deadline. Khi structured synthesis thất bại, Workspace giữ câu trả lời deterministic và evidence đã công bố. Kiểm tra acceptance chỉ override dependency provider bằng scripted responses lấy từ fixture QUALITY.02A–02D. Các endpoint, QU parser, dispatcher, retrieval, serializer, archive authorization và React UI là implementation hiện hành.

## Workspace API và câu trả lời thực tế

| Fixture hiện có | Trạng thái | Trích câu trả lời thực tế |
| --- | --- | --- |
| U02 · Event lookup | COMPLETE | Bằng chứng hiển thị gồm 3 bản ghi alert từ cùng một nguồn [E1][E2][E3]. |
| U28 · Scoped Account | COMPLETE | Bằng chứng hiển thị gồm 3 danh tính theo phạm vi [E1][E3][E5]. |
| U15 · Cross-source | COMPLETE | Hai danh tính theo phạm vi, 3 alert và 41 HTTP được nhóm riêng theo nguồn. |
| U26 · SSH–Audit | COMPLETE | Bằng chứng hiển thị gồm 3 cặp tương quan EC.03-O [E5][E8][E11]. Đây là các ứng viên liên hệ, giới hạn xác minh cùng phiên được nêu trong câu trả lời. |
| H01 · Correlate, Inspect và Aggregate | COMPLETE | Đếm được chính xác 3 cặp tương quan trong tập bằng chứng ở bước 2 [E16]. |
| H02 · Physical path và aggregate theo identity | COMPLETE | Một scoped identity, 3 physical paths và 5 Flow events trong phạm vi được đăng ký. |
| U43 · Pagination | PARTIAL | Tổng chính xác 72 HTTP [E51], chỉ 50 bản ghi trên trang hiện tại và có next offset. |

Toàn bộ citation refs của bảy ca trỏ tới evidence trong cùng response. API chặn foreign origin và cloud approval thiếu bằng HTTP 403. Archive grant hợp lệ của U02 mở được Event qua API, token bị sửa bị chặn. Hai lượt H02 opt-in nội bộ xác nhận thêm được đoạn phân tích có citation bằng scripted provider và giữ nguyên deterministic answer khi provider giả lập trả `API_FAILURE`. Cả hai giữ coverage và citations gốc. Fingerprint snapshot và trusted context khớp trước và sau bộ API.

## Kiểm thử và phạm vi LOC

Backend đạt **91 test** gồm scripted Workspace, provider mock, Graph Explorer và Neo4j security trên fixture cô lập. Frontend typecheck, ESLint và build đạt. Build cảnh báo một chunk ứng dụng lớn. Chưa đo ảnh hưởng lên hiệu năng render. Không gọi DeepSeek và không đổi runtime trong QUALITY.04.

| Thành phần | Physical LOC |
| --- | ---: |
| Query Understanding | 313 |
| Graph Retrieval, gồm lớp truy cập evidence dùng chung trong package | 1.904 |
| Response Generation | 421 |
| Coordinator | 106 |
| Workspace serialization | 136 |
| Context, models, runtime bootstrap, archive và package exports | 458 |
| Public GraphRAG API | 199 |
| Provider adapter và configuration | 200 |
| Workspace frontend, gồm CSS | 687 |
| **Tổng phạm vi đo** | **4.424** |

Trong tổng đó có 3.338 LOC thuộc package GraphRAG, 399 LOC tích hợp API/provider/config và 687 LOC frontend. Không tính KG, shared graph/inspector UI ngoài feature folder, tests, harness hay artifacts.

## Chất lượng live và latency

Kết quả scripted xác nhận dữ liệu đi đúng các lớp khi QU nhận chuỗi operation hợp lệ. Không đo khả năng chọn operation của model trên instruction đang dùng cùng Response Generation mới. QUALITY.02D có 3/3 targeted retrieval cases trên candidate trước khi bật mặc định. QUALITY.03D có 1/4 lượt công bố synthesis, còn lại fallback. Đây là các lần kiểm tra thành phần riêng. Chưa có panel live end-to-end cho cấu hình cuối.

Bảy lượt trong artifact API cuối mất khoảng 46–2.818 ms trong Workspace mà không tính provider thật. Synthesis live ở panel mục tiêu cuối mất khoảng 15–25 giây mỗi lượt provider, có chi phí thêm và thường fallback. Các số này giải thích lý do giữ synthesis tắt cho pilot. Chưa đủ dữ liệu để đặt SLO.

## Browser acceptance và giới hạn sử dụng

| Kiểm tra trên Chromium với bản build | Kết quả quan sát |
| --- | --- |
| Nhập và gửi U43 | UI hiển thị nhãn Truy xuất một phần, total 72 và trang 50. Mở citation từ câu trả lời, Evidence Inspector phản hồi và archive GetEvent trả 200 |
| Nhập và gửi H02 | UI hiển thị physical paths, mở edge citation và chuyển sang Đồ thị. Canvas có 12 node và 3 cạnh, gồm Event và scoped IP Entity |
| Nhập và gửi U26 | UI hiển thị canonical pairs và lưu ý ứng viên quan sát. Citation cặp mở danh sách evidence với EC.03-O. Nút đi thẳng tới graph endpoint chưa xuất hiện |
| Dev so với bản build | Dev trả `ARCHIVE_UNAVAILABLE` 403 khi mở chi tiết U43. Một lượt dev trước đó cũng trả `SyncBlocked` ở H02. Bản build và API tuần tự mở U43 được. H02 hoàn thành ở lần dev sau và bản build. Chưa xác minh nguyên nhân gây lỗi gián đoạn |

Frontend hiện gửi môi trường cùng `source_ids=[]`, chưa có scope và time selector trên màn hình GraphRAG. H02 qua UI hiển thị 8 flow với trusted context rộng hơn, trong khi API với request bounds đã đăng ký trả 5. U26 qua UI thấy 6 cặp trong cả môi trường, trong khi request API có host scope trả 3. Đây là khác biệt request có thể kiểm chứng. Đối với ca hỏi riêng một host hoặc ca trực, người dùng chưa có cách đặt ranh giới trusted tương ứng trong Workspace.

| Nhóm | Vấn đề và ảnh hưởng |
| --- | --- |
| Tích hợp evidence | Dev có lỗi archive và `SyncBlocked` khác với bản build và API tuần tự. Cần xác minh khả năng mở evidence ổn định trong môi trường triển khai trước khi dùng cho điều tra thực tế. Canonical citation mở được danh sách. Điều hướng trực tiếp từ cặp tới graph chưa hoạt động trong thử nghiệm |
| Retrieval | Giới hạn trang, fan-out và read budget vẫn tồn tại. U43 công bố rõ partial, giữ exact total độc lập và next offset. Workspace chưa có thao tác lấy trang tiếp từ câu trả lời. Scoped identity và Event occurrence giữ ranh giới riêng |
| Synthesis | Opt-in và fallback chạy được với scripted provider. Chất lượng live chưa ổn định và nhiều lượt quay về deterministic. Chưa phải blocker cho pilot deterministic |
| Triển khai và độ trễ | Latency scripted không dự báo được live. Thiếu kết quả vận hành của đường live cuối về accuracy, latency và độ ổn định khi nhiều người dùng |
| Giao diện | Đã thấy câu trả lời, citation và partial badge. Thông tin trusted scope/time cần được chọn hoặc hiển thị đủ trước khi dùng câu hỏi buộc kiểm tra theo host hoặc ca trực. Một số thông báo cấu hình và rate limit trong source frontend vẫn gọi Gemini dù adapter hiện là DeepSeek |

**Phạm vi sử dụng thử nghiệm.** Dùng Query deterministic trên một môi trường đã xác minh, cho tra cứu log, exact aggregate, scoped identity và đối chiếu graph có người kiểm chứng citation. Với công việc cần ràng buộc host/time, dùng request API với trusted selector tường minh và kiểm tra context trong response. Giữ synthesis opt-in nội bộ. Chưa dùng kết quả làm căn cứ duy nhất cho kết luận sự cố hoặc dùng Workspace hiện tại cho các yêu cầu bắt buộc giới hạn theo ca trực. Giữ checkpoint QUALITY.03D và chưa merge production.

[Public API responses và internal synthesis](../data/quality04-workspace-acceptance.json) · [Browser bản build](../data/quality04-browser-acceptance.json) · [Browser dev](../data/quality04-browser-dev.json).
