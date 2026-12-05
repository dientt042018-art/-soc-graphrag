# INT.02C – Source Registry Service

Workspace `D:\soc-graphrag`, nhánh `main`, HEAD `7829eb26db8e51deb0c77de24aa99f5a3ff74858`. Trước và sau lượt làm việc, Git index trống. Các thay đổi INT.02B và file untracked `.gitignore copy` được giữ nguyên. INT.02C bổ sung service và kiểm thử, chưa stage hoặc tạo commit.

## Credential và ranh giới tin cậy

API key có dạng `soc_v1.<credential_id>.<random_secret>`, đúng 87 ký tự ASCII. Parser kiểm phiên bản, UUIDv4 đúng variant và dạng chuẩn viết thường, cùng secret 43 ký tự URL-safe. Service tự sinh UUIDv4 và secret qua `secrets.token_urlsafe(32)`. Caller chỉ truyền client và hạn dùng. SQLite chỉ nhận SHA-256 hex của secret có 256 bit entropy từ bộ sinh ngẫu nhiên. Khi xác thực, `hmac.compare_digest` so sánh hai digest có cùng độ dài. SHA-256 ở đây dựa trên secret do service sinh, không dùng cho mật khẩu người dùng tự chọn.

Key đầy đủ nằm trong `IssuedCredential.api_key` dạng `SecretStr` và chỉ được trả sau khi transaction ghi đã commit. `repr`, JSON mặc định, thông báo lỗi và context authorization không chứa key hoặc digest. Caller phát hành chịu trách nhiệm bàn giao key an toàn và không log giá trị sau khi mở bằng `get_secret_value()`. Source metadata là cấu hình thông thường, không dùng để chuyển credential.

Expiration nullable và phải là UTC, lớn hơn thời điểm phát hành ở độ phân giải mili giây của schema. Quá hoặc đúng mốc `now >= expires_at` đều bị từ chối. Revoke dùng repository hiện có. Primary key và việc giữ record đã revoke ngăn reuse credential ID.

## Interfaces, flow và ownership

| Interface | Hành vi và kết quả |
|---|---|
| `issue_credential(client_id, expires_at=None)` | Kiểm tra client tồn tại, client và environment ACTIVE. Ghi digest bằng write transaction, trả `IssuedCredential` sau commit. |
| `authenticate_client(api_key)` | Parse key, đọc credential, client và environment hiện hành, kiểm status, expiry và digest. Trả `AuthenticatedClient` với các ID và bằng chứng nội bộ gắn với service instance. |
| `authorize_source(authenticated_client, external_source_id)` | Chỉ dùng handle có bằng chứng hợp lệ do cùng service instance tạo. Trong read transaction mới, đọc lại credential, digest, client và environment, đối chiếu bằng chứng và resolve binding. DTO được dựng hoặc sửa ngoài service bị từ chối. |
| `authorize_ingestion(api_key, external_source_id)` | Luồng chính dự kiến cho Gateway. Xác thực credential và resolve binding trong một SQLite read transaction, dùng cùng snapshot. Yêu cầu cả environment, client, source và binding ACTIVE, đồng thời kiểm client/environment/external ID khớp. Binding thiếu bị từ chối. |
| `revoke_credential(credential_id)` | Revoke bằng write transaction hiện có và trả metadata sau commit. Lần authorize tiếp theo đọc trạng thái đã revoke. |

Service mở transaction qua `SourceRepository.transaction`. Không cache quyết định, tự provision source hay gọi mạng trong transaction. Bằng chứng của `AuthenticatedClient` là HMAC nội bộ theo instance, gắn với ba ID và digest hiện hành. Nó không xuất hiện trong DTO serialize và không dùng làm token giữa các tiến trình. Quyết định authorization chỉ phản ánh snapshot tại thời điểm kiểm tra. Trường hợp revoke commit trên connection khác trong lúc authorize đang đọc đã được kiểm chứng trong test.

Lỗi được phân thành `AuthenticationRejected`, `AuthorizationRejected`, `InvalidServiceInput` và `StorageUnavailable`. Vấn đề SQLite và dữ liệu persistence bất hợp lệ trả lỗi storage riêng. Các lỗi nêu ngữ nghĩa dịch vụ mà không kèm key, digest hay nội dung lỗi cơ sở dữ liệu. Mapping sang HTTP thuộc INT.03.

## Authorized Source Context

`AuthorizedSourceContext` là DTO frozen có `environment_id`, `client_id`, `source_id`, `binding_id`, `credential_id`, `external_source_id`, `producer_hint`, `source_type_hint`, `source_config` và `authorized_at` UTC. Cấu hình được lưu dưới dạng snapshot JSON nội bộ. Mỗi lần lấy `source_config` trả một bản copy mới, kể cả object lồng nhau. DTO giữ nguyên nội dung khi metadata trong SQLite đổi hoặc caller sửa bản copy. `producer_hint` chỉ là dữ liệu provisioning, chưa xác minh producer.

## Kết quả SRV

Các ca dưới đây dùng repository thật trên SQLite file tạm. Unit test credential utility kiểm cỡ đầu vào bộ sinh ngẫu nhiên và xác nhận gọi `compare_digest`. Ca lỗi tại commit dùng FK deferred thật. Không dùng credential thử nghiệm trên DB SOC.

| ID | Kết quả | Điều đã xác minh |
|---|---|---|
| SRV-01 | PASS | Đúng format, UUIDv4, ACTIVE và chỉ lưu SHA-256 trong SQLite. |
| SRV-02 | PASS | Hai lần phát hành cùng client có ID và secret độc lập. |
| SRV-03 | PASS | Key hợp lệ trả đúng credential, client và environment. |
| SRV-04 | PASS | Từ chối version sai, UUID/variant sai, ký tự sai, input sai kiểu hoặc độ dài. |
| SRV-05 | PASS | Secret khác với digest đã lưu bị từ chối. |
| SRV-06 | PASS | ID không tồn tại bị từ chối. |
| SRV-07 | PASS | Credential đã revoke không xác thực được. |
| SRV-08 | PASS | Đồng hồ inject kiểm trước mốc, đúng mốc và sau mốc expiry. |
| SRV-09 | PASS | Client disabled bị từ chối khi authenticate, authorize lại và phát hành. |
| SRV-10 | PASS | Environment disabled bị từ chối khi authorize/issue. |
| SRV-11 | PASS | Binding hợp lệ trả đủ IDs, hints, config và UTC timestamp. |
| SRV-12 | PASS | Một client authorize hai source được provision riêng. |
| SRV-13 | PASS | Source không có binding bị từ chối. |
| SRV-14 | PASS | Client khác trong cùng environment không dùng được binding. |
| SRV-15 | PASS | Source disabled bị từ chối. |
| SRV-16 | PASS | Binding disabled bị từ chối cả sau khi đã có handle xác thực. |
| SRV-17 | PASS | Authorization thất bại không tăng số source hoặc binding. |
| SRV-18 | PASS | Kiểm `repr`, JSON, exception và output/log đã capture, không có key, secret hoặc digest. |
| SRV-19 | PASS | FK deferred làm commit thất bại. Không trả key và không để lại credential hay dữ liệu ghi một phần. |
| SRV-20 | PASS | Snapshot JSON cũ giữ nguyên sau cập nhật DB và sửa bản copy bên caller. |
| SRV-21 | PASS | Revoke chặn cả authorize trực tiếp và authorize với handle đã cấp. |
| SRV-22 | PASS | File SQLite hỏng trả `StorageUnavailable`, tách khỏi lỗi xác thực. |

Các kiểm tra bổ sung xác minh handle giả, handle đổi claim và handle từ instance khác bị từ chối, credential ID đã revoke không được ghi đè, expiry không hợp lệ không tạo credential và authorization đọc cùng snapshot khi có concurrent revoke.

## Regression và trạng thái database SOC

- **PASS** 84/84 pytest, gồm 49 ca có sẵn và 35 ca INT.02C. Ruff, `uv lock --check` và `git diff --check` đều đạt. Không có package mới.
- **PASS** Kiểm tra DB SOC qua kết nối chỉ đọc. Migration vẫn là version `1`, `source_registry` với SHA-256 `d5be1fd0af7562f794b14c338725670edc0796e196c1cfe9a8c9ddcc45a764d9`. SQL 0001 và fingerprint của schema không đổi. Năm bảng nghiệp vụ đều có 0 dòng. `foreign_key_check` trống, `integrity_check=ok`.

## File bàn giao và điều kiện chuyển tiếp

- [credentials.py](../backend/src/soc_graphrag/modules/source_registry/credentials.py), [service.py](../backend/src/soc_graphrag/modules/source_registry/service.py) và [service_models.py](../backend/src/soc_graphrag/modules/source_registry/service_models.py) được tạo.
- [errors.py](../backend/src/soc_graphrag/modules/source_registry/errors.py) bổ sung lỗi service, giữ các lỗi persistence.
- [test_source_registry_service.py](../backend/tests/test_source_registry_service.py) và báo cáo này được tạo. Migration 0001, persistence models, repository và lockfile giữ theo INT.02B.

Chạy lại trên Windows PowerShell từ root repo với venv đã đồng bộ.

```powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_source_registry_service.py -q
backend/.venv/Scripts/python.exe -m pytest backend -q
backend/.venv/Scripts/ruff.exe check backend scripts
uv --no-config lock --check --project backend --managed-python --no-python-downloads
git diff --check
```

Không còn blocker trong phạm vi INT.02C. Provisioning và Read API thuộc INT.02D, chưa thực hiện. Khi INT.02D được giao, dùng service đã kiểm chứng để phát hành credential và bàn giao key một lần qua kênh phù hợp. HTTP Gateway vẫn thuộc INT.03.
