# INT.10B — Báo cáo kiểm chứng Retrieval Planning

## Trạng thái khôi phục

Planner, models, exports, unit test, verifier, báo cáo JSON và tài liệu thiết kế đã có trong working tree. Git index trống và lịch sử chưa có commit INT.10B. Lượt tiếp tục rà soát contract, chạy lại các phép kiểm chứng bằng môi trường Python hiện có và hoàn thiện báo cáo bàn giao.

Rà soát phát hiện CorrelateEvent chỉ nhận seed ID và rule. Planner nay trả BLOCKED nếu objective correlation yêu cầu lọc relationship role, thay vì để mất điều kiện đó. Unit test kiểm riêng đường này với một QueryResult mà INT.10A đã chấp nhận.

## Kết quả

| Hạng mục | Kết quả thực tế |
|---|---|
| Oracle INT.10A qua production service và review ledger | 50/50 PASS |
| Planner theo contract có kiểu | 40 READY, 10 BLOCKED, 0 INVALID_PLAN |
| Bao phủ nghiệp vụ | 39 READY, 10 ca ranh giới BLOCKED đúng kỳ vọng, 1 gap U36 |
| Kế hoạch READY qua JSON round-trip và xác thực lại | 40/40 PASS |
| Unit test INT.10B và hồi quy INT.10A | 265 pytest PASS, gồm 77 INT.10B và 188 INT.10A |
| Hồi quy INT.09A–E | 105 pytest PASS, 5 Node test PASS |
| Ruff check/format, uv lock check và Git whitespace | PASS |
| Thực thi Retrieval Plan và gọi Gemini | NOT_RUN |

Các kiểm thử âm bao gồm contract giả mạo, scope sai environment, nguồn ngoài quyền, ID trực tiếp không áp được quyền trước khi đọc, binding sai kiểu/thứ tự, correlation thiếu chứng cứ về kiểu seed hoặc scope phía candidate và exact count trên tập seed có thể chồng lấn.

U36 có kế hoạch hợp lệ cho phần typed của EC.03-O, trả các ứng viên SSH–Audit. Điều kiện phía ứng viên USER_ACCT hiện chỉ có trong goal. JSON ghi riêng ca này là BLOCKED ở mức bao phủ nghiệp vụ. Các ca U41–U50 giữ nguyên trạng thái BLOCKED và mã lý do từ INT.10A.

Regression INT.09 dùng fixture SQLite tạm trong vùng cache của project và graph driver giả lập của test hiện có. Dữ liệu vận hành và các dịch vụ hiện tại được giữ nguyên. Full backend suite ngoài phạm vi INT.09–INT.10B chưa chạy. Kiểm chứng runtime của plan thuộc INT.10C.

## File bàn giao

- Module tại backend/src/soc_graphrag/modules/retrieval_planning gồm __init__.py, models.py và planner.py.
- Test tại backend/tests/test_int10b_retrieval_planning.py.
- Verifier tại scripts/verify-int10b-retrieval-planning.py.
- Thiết kế và interface INT.10C tại docs/int10b_retrieval_planning.md.
- Báo cáo Markdown và JSON tại docs/int10b_retrieval_planning_report.md và docs/int10b_retrieval_planning_verification.json.

Lượt kiểm thử dùng baseline đang có trong workspace. Các module INT.09/INT.10A và phần Knowledge Graph liên quan có file chưa được theo dõi tại HEAD ban đầu. Một checkout chỉ nhận riêng thay đổi INT.10B cần baseline các milestone đó để chạy lại đầy đủ.

## Chạy lại trên Windows PowerShell

Từ thư mục gốc project, dùng virtual environment hiện có.

    $py = ".\backend\.venv\Scripts\python.exe"
    $tmp = 'backend/.pytest_cache/int10b-' + [Guid]::NewGuid().ToString('N')
    $tests = Get-ChildItem -Path .\backend\tests -File |
        Where-Object { $_.Name -match '^test_int(09|10a|10b)' } |
        ForEach-Object FullName
    & $py -B -m pytest -q -p no:cacheprovider --basetemp $tmp $tests
    node --test .\frontend\tests\graph-explorer.test.mjs
    & $py -B .\scripts\verify-int10b-retrieval-planning.py --json .\docs\int10b_retrieval_planning_verification.json

Nghiệm thu offline phần lập kế hoạch đạt. Giới hạn bao phủ U36 và kiểm chứng runtime được ghi riêng.
