# INT.10E-R1 & R2 — Response Generation Amendment

## Vấn đề và thay đổi

- **R1, Context Assembly.** Context trước đây đưa trạng thái chạy, số stage và các trường null vào projection cho Gemini. Projection mới giữ câu hỏi gốc sau kiểm tra bảo mật, Mode, phạm vi đã giới hạn, điều kiện nghiệp vụ, kết quả chính thức và citation. Dữ liệu Event, Entity, Relationship, Observation, Correlation và Aggregate vẫn qua allowlist. Investigation giữ giả thuyết, trạng thái Assessment, điều kiện kiểm chứng và citation hỗ trợ hoặc phản bác. Bộ đếm và mô hình lưu trữ Backend dùng dữ liệu gốc.
- **Tên cảnh báo.** SQLite Development có 9 cảnh báo với hai tên signature đã đối chiếu, gồm 3 `ET SCAN Possible Nmap User-Agent Observed` và 6 `ET POLICY GNU/Linux APT User-Agent Outbound likely related to package management`. Gemini nhận tên chỉ khi Evidence chứa đúng một giá trị trong danh sách cho phép. Tiêu đề bất kỳ, chuỗi log, URL, danh tính và graph ID vẫn được lọc. Không suy ra tên từ `analytic_uid`. Tên protocol được giải nghĩa theo bảng số trong mapping Suricata.
- **Ngân sách.** Thử đo cả nhóm bằng chứng đã giới hạn trong một lượt. Nếu vượt ngân sách, dùng lại kiểm tra chính xác theo từng mục. Kiểm thử xác nhận đường thông thường đo một lần. Kích thước vẫn tính UTF-8 của System Prompt, payload và schema. Projection và cơ chế đo của INT.10D được giữ qua callback hiện có.
- **R2, Response Contract.** Query chỉ có `answer`. Investigation thêm `findings` liên kết với ID Assessment đã cung cấp. Validator kiểm tra `[E1]` trong answer và mã trong từng Finding với context thực tế. Backend vẫn cấp mã và giữ `ResponseResult.citations` làm danh mục truy vết, gồm cả mã cục bộ của B.1/B.4. `next_steps` đã bỏ khỏi schema, model, service và các bên tiêu thụ trực tiếp. Contract `ResponseResult` chuyển sang `soc.response-generation.v2`.

## Context trước và sau

Hai trích đoạn bên dưới được dựng từ cùng một fixture. Tổng request đo theo công thức hiện có là **3478 byte trước sửa** và **2166 byte sau sửa** cho fixture này.

### Trước

```json
{
  "mode": "QUERY",
  "question": "Liệt kê cảnh báo.",
  "retrieval_status": "COMPLETE",
  "objectives": [
    {
      "stage": 1,
      "output": "EVENTS",
      "status": "COMPLETE",
      "exact_count": null,
      "exists": null,
      "objective": 1,
      "citations": [
        "E1"
      ]
    }
  ],
  "evidence": {
    "E1": {
      "kind": "events",
      "stage": 1,
      "protocol_num": 6,
      "event_type": "alert",
      "analytic_uid": "2024364"
    }
  }
}
```

### Sau

```json
{
  "mode": "QUERY",
  "question": "Liệt kê cảnh báo.",
  "scope": {
    "sources": "authorized",
    "scope_selected": false
  },
  "objectives": [
    {
      "citations": [
        "E1"
      ],
      "output": "EVENTS",
      "complete": true
    }
  ],
  "evidence": {
    "E1": {
      "kind": "events",
      "protocol_num": 6,
      "event_type": "alert",
      "analytic_uid": "2024364",
      "finding_title": "ET SCAN Possible Nmap User-Agent Observed",
      "protocol_name": "TCP"
    }
  }
}
```

## Structured Output

### Query

```json
{"answer":"Quan sát thấy cảnh báo ET SCAN Possible Nmap User-Agent Observed [E1]."}
```

### Investigation

```json
{
  "answer": "Có cảnh báo và luồng mạng tương quan [E1] [E2].",
  "findings": [
    {
      "hypothesis": "H01",
      "text": "Cảnh báo và luồng đáp ứng tiêu chí kiểm chứng của giả thuyết. Mức bằng chứng này chưa xác nhận xâm phạm.",
      "citations": ["E1", "E2"]
    }
  ]
}
```

## Thay đổi theo file

Số dòng tính từ working tree trước R1/R2. Báo cáo này không tính vào thống kê.

| File | Thêm | Xóa | Ròng |
| --- | ---: | ---: | ---: |
| `backend/src/soc_graphrag/modules/response_generation/service.py` | 1 | 3 | -2 |
| `backend/src/soc_graphrag/modules/response_generation/validator.py` | 40 | 24 | +16 |
| `backend/src/soc_graphrag/modules/response_generation/context_builder.py` | 122 | 34 | +88 |
| `backend/src/soc_graphrag/modules/response_generation/prompts.py` | 57 | 67 | -10 |
| `backend/src/soc_graphrag/modules/response_generation/models.py` | 3 | 7 | -4 |
| `backend/src/soc_graphrag/api/graphrag.py` | 0 | 1 | -1 |
| `backend/tests/test_int10e_response_generation.py` | 131 | 74 | +57 |
| `backend/tests/test_int10f_fix01.py` | 16 | 33 | -17 |
| `frontend/src/features/graphrag/types/graphragTypes.ts` | 1 | 1 | 0 |
| `frontend/src/features/graphrag/components/ResponsePanel.tsx` | 0 | 2 | -2 |
| `backend/tests/test_int10f_graphrag_integration.py` | 7 | 10 | -3 |
| `scripts/verify-int10f-graphrag.py` | 7 | 11 | -4 |
| `backend/tests/test_int10f_fix02.py` | 13 | 14 | -1 |
| `backend/tests/test_int11g_graphrag_workspace.py` | 3 | 5 | -2 |
| **Tổng** | **401** | **286** | **+115** |

## Kiểm chứng và phụ thuộc R3

- **158 test PASS** trong INT.10E, INT.10F, INT.11G và hồi quy riêng Hypothesis Generation của INT.10D. Các ca bao phủ hai output schema, Markdown trong answer, citation sai hoặc chỉ cấp cục bộ, trường cũ bị từ chối, title cho phép, context bị cắt, fallback và chứng cứ qua hai stage. Ruff và Frontend typecheck đạt.
- Dùng fixture, provider mock, mock HTTP và truy vấn chỉ đọc hai giá trị signature trong Development. Gemini Live và nghiệm thu toàn hệ thống chưa chạy.
- R3 cần xử lý cách Workspace render Markdown, danh sách và bảng trong `answer` với citation tương tác. Hiện UI giữ văn bản và nút `[E#]`. R3 cũng cần đối chiếu hiển thị Objective và Hypothesis có cấu trúc, cùng tên Signature ở lớp trình bày cục bộ. Kiểm chứng chất lượng diễn giải với Gemini thực tế thuộc lượt nghiệm thu sau.
