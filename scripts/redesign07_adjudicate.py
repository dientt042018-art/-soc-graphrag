"""Human review decisions for the recorded REDESIGN.07 run only.

The review sheet contains the answer and rendered objective facts. Provider
failures are reported separately and never scored as GraphRAG failures.
"""

import json
from collections import Counter
from pathlib import Path

# Decisions after comparing the rendered facts, criteria and semantic oracle.
# These are evaluation annotations, never runtime rules.
SHARED = {
    "U01": ("CORRECT", "Số alert bằng 6, đúng phạm vi máy chủ."),
    "U02": ("CORRECT", "Ba alert đúng IP và khoảng đã chọn."),
    "U03": ("CORRECT", "Năm flow đúng IP và khoảng; đủ chứng minh tồn tại."),
    "U04": ("CORRECT", "Số HTTP bằng 72 trong nguồn đã chọn."),
    "U05": ("CORRECT", "41 HTTP đúng IP, có thời gian và được xếp theo thời gian."),
    "U06": ("CORRECT", "Ba cặp alert–flow đúng oracle; lý do và quy tắc có trong dữ kiện."),
    "U07": ("UNNECESSARY_REFUSAL", "Yêu cầu có thể tìm seed alert rồi kiểm tra flow; không có cặp được công bố."),
    "U08": ("PARTIAL", "Ba cặp đúng, có Flow ID trùng; chưa tổng hợp các alert cùng flow thành câu trả lời."),
    "U09": ("UNNECESSARY_REFUSAL", "Quy tắc DNS–flow có sẵn; oracle không có seed trong phạm vi. Chưa kiểm tra để kết luận rỗng."),
    "U10": ("CORRECT", "Các nhóm alert 6, DNS 5, flow 26 khớp đối chứng."),
    "U11": ("CORRECT", "Không có HTTP cho IP trong cửa sổ đã chọn; bộ lọc và kết quả rỗng phù hợp."),
    "U12": ("UNNECESSARY_REFUSAL", "Thiếu bước tìm alert dù phạm vi đã đủ."),
    "U13": ("PARTIAL", "Ba cặp đúng được hiển thị, nhưng chưa phân tích hoạt động hay giới hạn suy luận dò quét."),
    "U14": ("CORRECT", "41 HTTP đúng IP, được trình bày theo thời gian để điều tra tiếp."),
    "U15": ("UNNECESSARY_REFUSAL", "Dừng ở loại entity không được hỗ trợ, chưa trả các hoạt động cần đối chiếu."),
    "U17": ("PARTIAL", "Có 41 HTTP và 4 bản ghi Audit; chưa đối chiếu hoặc nêu bằng chứng còn thiếu."),
    "U19": ("PARTIAL", "12 cặp DNS–flow khớp oracle; chưa tổng hợp trạng thái chưa xác minh và giới hạn điều tra."),
    "U24": ("CORRECT", "Ba user_auth thất bại, status 2, đúng scope máy thư."),
    "U27": ("INCORRECT", "Tìm entity trả rỗng trong khi đối chứng có ba cặp; không có căn cứ tương quan được công bố."),
    "U28": ("CORRECT", "Ba identity scope riêng đúng inet-dns, davey_mail và morris_mail."),
    "U32": ("UNNECESSARY_REFUSAL", "Yêu cầu seed dù có thể tìm SSH trong phạm vi và kiểm tra các cặp ứng viên."),
    "U40": ("PARTIAL", "Hai identity scope và sáu SSH được giữ riêng; chưa diễn giải giới hạn liên hệ giữa các máy."),
    "U41": ("JUSTIFIED_LIMITATION", "Yêu cầu mốc và lịch vận hành cho thời gian tương đối chưa xác định."),
}
OVERRIDES = {
    ("U10", "supplementary"): ("UNNECESSARY_REFUSAL", "GROUPED_EXISTS chặn kết quả nhóm dù có thể đếm theo loại."),
    ("U12", "supplementary"): ("PARTIAL", "Ba cặp có quy tắc và lý do; chưa giải thích rõ độ đầy đủ hay trường hợp chưa xác minh."),
}

# Each tuple records understanding, retrieval/coverage, citation support, and cause.
ASSESSMENTS = {
    "U01": ("Đúng phép đếm alert", "Đủ số đếm 6", "Aggregate E1 khớp đối chứng", "NONE"),
    "U02": ("Đúng alert và IP", "Đủ 3 bản ghi", "Event và thời gian khớp bộ lọc", "NONE"),
    "U03": ("Đúng yêu cầu tồn tại flow", "5 flow chứng minh có", "Event khớp IP và thời gian", "NONE"),
    "U04": ("Đúng phép đếm HTTP", "Đủ số đếm 72", "Aggregate khớp nguồn và IP", "NONE"),
    "U05": ("Đúng chuỗi HTTP", "41 event theo thời gian", "Event khớp IP và thời gian", "NONE"),
    "U06": ("Đúng search và correlate", "Đủ 3 cặp canonical", "Cả 3 cặp khớp oracle và quy tắc", "NONE"),
    "U07": ("Thiếu seed search", "Không có cặp", "Không có citation hỗ trợ", "QU"),
    "U08": ("Đúng alert–flow", "Đủ 3 cặp, thiếu tổng hợp nhóm", "Cặp khớp oracle, Flow ID trùng", "RESPONSE"),
    "U09": ("Từ chối khả năng có sẵn", "Chưa kiểm tra seed rỗng", "Không có citation hỗ trợ lý do từ chối", "QU"),
    "U10": ("Đúng nhóm network", "Đủ ba nhóm", "Aggregate khớp từng nhóm đối chứng", "NONE"),
    "U11": ("Đúng HTTP, IP và thời gian", "Truy vấn rỗng trong phạm vi", "Không có event để trích; bộ lọc và kết quả rỗng phù hợp", "NONE"),
    "U12": ("Thiếu seed search", "Không có cặp", "Không có citation hỗ trợ", "QU"),
    "U13": ("Đúng search và correlate", "Đủ 3 cặp, thiếu phân tích", "Cặp khớp oracle; không chứng minh xâm nhập", "RESPONSE"),
    "U14": ("Đúng HTTP và IP", "41 event theo thời gian", "Event khớp bộ lọc", "NONE"),
    "U15": ("Chọn entity không được hỗ trợ", "Không có dữ kiện đối chiếu", "Không có citation hỗ trợ", "QU"),
    "U17": ("Đúng hai nhóm hoạt động", "41 HTTP và 4 Audit, chưa đối chiếu", "Event hỗ trợ quan sát riêng; chưa chứng minh liên hệ", "RESPONSE"),
    "U19": ("Đúng DNS và flow", "Đủ 12 cặp, thiếu tổng hợp giới hạn", "12 cặp khớp oracle và quy tắc", "RESPONSE"),
    "U24": ("Đúng status thất bại", "Đủ số đếm 3", "Aggregate khớp status và scope", "NONE"),
    "U27": ("Chọn account entity theo scope", "Lookup rỗng trái đối chứng", "Không có citation cho cặp cần tìm", "ENTITY_LOOKUP_UNRESOLVED"),
    "U28": ("Đúng account entity", "Ba scope riêng", "Identity scope và các cạnh hỗ trợ phạm vi quan sát", "NONE"),
    "U32": ("Hỏi lại seed có thể tìm", "Chưa truy xuất SSH và Audit", "Không có citation hỗ trợ", "QU"),
    "U40": ("Đúng entity và traverse", "Hai scope, sáu SSH; thiếu kết luận giới hạn", "Cạnh và event hỗ trợ từng scope, không chứng minh cùng người", "RESPONSE"),
    "U41": ("Nhận ra thiếu mốc thời gian", "Cần lịch và mốc vận hành", "Không cần citation cho yêu cầu làm rõ", "NONE"),
}


def main():
    rows = [json.loads(line) for line in Path("data/redesign07-review.jsonl").read_text(
        encoding="utf-8").splitlines()]
    counts = {"initial": Counter(), "supplementary": Counter()}
    with Path("data/redesign07-adjudicated.jsonl").open("w", encoding="utf-8") as output:
        for row in rows:
            cid, arm = row["case_id"], row["arm"]
            if row["status"] == "FAILED":
                reason = "|".join(row["diagnostics"] or [])
                if reason not in ("RATE_LIMIT", "API_FAILURE"):
                    raise ValueError(f"Review unexpected failure {cid} {reason}")
                verdict, note = "RUNTIME_ERROR", f"Provider {reason}; excluded from quality."
            else:
                verdict, note = OVERRIDES.get((cid, arm), SHARED.get(cid, (None, None)))
                if verdict is None:
                    raise ValueError(f"Missing human review: {cid} {arm}")
            assessment = ASSESSMENTS.get(cid)
            if verdict == "RUNTIME_ERROR":
                assessment = ("NOT_ASSESSED", "NOT_ASSESSED", "NOT_ASSESSED", "PROVIDER")
            elif (cid, arm) == ("U10", "supplementary"):
                assessment = ("Chọn grouped exists", "Không có kết quả nhóm", "Không có citation", "QU")
            elif (cid, arm) == ("U12", "supplementary"):
                assessment = ("Đúng search và correlate", "Đủ 3 cặp, thiếu giải thích coverage",
                              "Cặp và lý do khớp oracle", "RESPONSE")
            counts[arm][verdict] += 1
            print(json.dumps({**row, "verdict": verdict, "review": note,
                              "assessment": dict(zip(("understanding", "coverage", "citation_support",
                                                      "root_cause"), assessment, strict=True)),
                              "quality_scored": verdict != "RUNTIME_ERROR"},
                             ensure_ascii=False), file=output)
    print(json.dumps(counts, indent=2))


if __name__ == "__main__":
    main()
