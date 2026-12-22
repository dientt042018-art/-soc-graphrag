# INT.10E-FIX.B.1 — Backend Result Formatting

## Contract

`ResponseResult` bổ sung hai trường. `objective_results` có một dòng cho mỗi Objective đã được xác minh, theo thứ tự Retrieval Stage và Objective. `hypotheses` tái sử dụng contract `Hypothesis` của INT.10D. Trong Investigation, `hypotheses` và `assessments` giữ nguyên nội dung và liên kết qua `hypothesis_id`. Query trả hai danh sách này rỗng.

| Trường | Ý nghĩa |
| --- | --- |
| `objective_results[].stage, objective_id` | Khóa đối chiếu với `coverage`. Cùng Objective ID ở hai stage vẫn có hai dòng độc lập. |
| `objective_results[].retrieved_count` | Số bằng chứng phân biệt phù hợp với loại kết quả của Objective. Với COUNT hoặc GROUPED_COUNTS, đây là số bằng chứng tổng hợp được chọn, còn số bản ghi chính thức nằm trong `coverage.exact_count`. |
| `objective_results[].citations` | Tối đa 20 mã trên mỗi Objective. Khi số mã ít hơn `retrieved_count`, danh sách hiển thị đã được rút gọn. |
| `citations[].reference` | Định danh theo `stage, kind, key`. Workspace ưu tiên các ref đã cấp mã trước khi giới hạn bằng chứng tùy chọn. |

Formatter chọn refs theo `Output` của từng Objective. COUNT và GROUPED_COUNTS chỉ có citation tổng hợp khi `coverage` đã công bố số đếm chính xác. EXISTS dùng Event làm bằng chứng khi kết quả là TRUE. EVENTS, ENTITIES, CORRELATIONS và OBSERVATIONS dùng refs đúng loại. EVIDENCE_DETAILS dùng refs chi tiết được truy xuất, gồm cả normalized và provenance khi có. `coverage` tiếp tục cung cấp status, count, exists, groups và mức bao phủ seed.

Response thường và fallback cùng sử dụng cấu trúc trên sau khi kiểm tra context. Mã đã có trong context Gemini được tái sử dụng. Các mã bổ sung dành cho nội dung trình bày được cấp chung cho Objective và danh sách HTTP, chỉ được công bố ở Backend và Workspace. Nội dung fallback và dữ liệu gửi provider giữ hành vi trước đó.

## Ví dụ JSON

Các ví dụ dưới đây trích những trường liên quan từ response, dùng ID minh họa.

### Query

```json
{
  "mode": "QUERY",
  "coverage": [
    {"stage": 1, "objective_id": "o1", "output": "COUNT", "status": "COMPLETE", "exact_count": 7, "exists": null, "uncovered_seeds": 0, "groups": []}
  ],
  "objective_results": [
    {"stage": 1, "objective_id": "o1", "retrieved_count": 1, "citations": ["E1"]}
  ],
  "citations": [
    {"code": "E1", "reference": {"stage": 1, "kind": "aggregations", "key": "count-step"}}
  ],
  "hypotheses": [],
  "assessments": []
}
```

### Investigation

```json
{
  "mode": "INVESTIGATION",
  "objective_results": [
    {"stage": 1, "objective_id": "first", "retrieved_count": 1, "citations": ["E1"]},
    {"stage": 2, "objective_id": "first", "retrieved_count": 1, "citations": ["E2"]}
  ],
  "citations": [
    {"code": "E1", "reference": {"stage": 1, "kind": "events", "key": "anchor-event"}},
    {"code": "E2", "reference": {"stage": 2, "kind": "events", "key": "later-event"}}
  ],
  "hypotheses": [
    {
      "hypothesis_id": "hypothesis-4",
      "statement": "Không quan sát thấy cảnh báo có signature thuộc danh sách đã phê duyệt.",
      "anchor_objective_id": "first",
      "activation_reason": "OBSERVED",
      "basis_evidence": [{"stage": 1, "kind": "events", "key": "anchor-event"}],
      "facts": [{"predicate": "APPROVED_ALERT_SIGNATURE", "expected": false}]
    }
  ],
  "assessments": [
    {
      "hypothesis_id": "hypothesis-4",
      "activation_reason": "OBSERVED",
      "status": "CONTRADICTED",
      "retrieval_coverage": "LIMITED",
      "conditions": [{"requirement": "APPROVED_ALERT_SIGNATURE", "expected": false, "observed": true, "met": false}],
      "supporting_evidence": [{"stage": 1, "kind": "events", "key": "anchor-event"}],
      "contradicting_evidence": [{"stage": 2, "kind": "events", "key": "later-event"}],
      "missing_evidence": [],
      "limitations": []
    }
  ]
}
```

## File thay đổi

Số dòng Python tính từ nội dung working tree trước khi bắt đầu FIX.B.1. Báo cáo nằm trong `docs/` và không tính vào dòng Python.

| File | Thay đổi | Thêm | Xóa | Ròng |
| --- | --- | ---: | ---: | ---: |
| `backend/src/soc_graphrag/modules/response_generation/models.py` | Thêm cấu trúc trình bày và xuất Hypothesis từ contract hiện có. | 14 | 1 | +13 |
| `backend/src/soc_graphrag/modules/response_generation/result_formatter.py` | File mới. Chọn evidence, loại ref trùng và cấp citation dùng chung. | 96 | 0 | +96 |
| `backend/src/soc_graphrag/modules/response_generation/service.py` | Gắn formatter sau khi Context Builder xác minh kết quả. | 10 | 5 | +5 |
| `backend/src/soc_graphrag/modules/response_generation/http_activity.py` | Dùng bộ cấp mã chung cho HTTP. | 9 | 19 | −10 |
| `backend/src/soc_graphrag/api/graphrag.py` | Bảo đảm citation xuất ra có evidence tương ứng dù chạm giới hạn danh sách. | 11 | 2 | +9 |
| `backend/tests/test_int10e_response_generation.py` | Kiểm tra tám loại đầu ra, hai stage, phạm vi evidence, coverage, giới hạn trình bày và payload provider mock. | 125 | 1 | +124 |
| `backend/tests/test_int11g_graphrag_workspace.py` | Kiểm tra mọi mã citation vẫn truy vết được khi chạm giới hạn. | 28 | 1 | +27 |
| **Mã Backend** | | **140** | **27** | **+113** |
| **Tổng Python gồm test** | | **293** | **29** | **+264** |

Hai trường mới là phần bổ sung của contract Backend. Danh sách `ResponseResult.citations` có thể dài hơn trước vì bao gồm citation trình bày cục bộ. Schema sinh câu trả lời của Gemini giữ giới hạn cũ. Với evidence đã phát mã, Workspace có thể vượt giới hạn dành cho evidence tùy chọn để tránh citation mất đích. Khi một Hypothesis có basis ref không tồn tại, ResponseService trả `BLOCKED` với `UNRESOLVED_EVIDENCE` trước khi gọi provider.

## Kiểm chứng

- **113 PASS** qua năm suite `test_int10e_response_generation.py`, `test_int10f_fix01.py`, `test_int10f_fix02.py`, `test_int10f_graphrag_integration.py` và `test_int11g_graphrag_workspace.py`.
- Ruff check và Ruff format check đạt trên bảy file Python liên quan.
- Kiểm tra khoảng trắng đạt trên các file bàn giao.
- Provider mock ghi đúng system prompt, JSON payload và schema đã tạo từ context hiện hành. Fixture có tối đa một lần gọi provider.
- Kiểm chứng sử dụng fixture và mock. Gemini live, truy vấn lại dữ liệu SQLite/Neo4j vận hành và hiển thị Frontend chưa được kiểm chứng trong B.1.
