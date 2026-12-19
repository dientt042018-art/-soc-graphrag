# FIX.06B — Nghiệm thu Event-to-Graph Mapping

**PASS trên 266 bản ghi DS.02 thật.** Có 266 mapping preview và 3.294/3.294 kết quả cặp sự kiện giống nhau giữa normalized payload gốc và view dựng từ preview. Full pytest khớp 122 lỗi baseline.

## Source audit

Đã đọc tài liệu và đối chiếu chín file trong ZIP. Tám file giữ nguyên từng byte. File `scripts/fix06b_mapping_verification.py` được mở rộng để kiểm từng candidate, giá trị và occurrence, đồng thời lưu chênh lệch từng cặp nếu có. Harness `scripts/verify-fix05e.py` bổ sung `--graph-mapping-output` vào chế độ `--scope-plan`, giữ tùy chọn `--correlation-output`. Nó gọi verifier trên cùng `ReplayScopeReader` sau khi lưu normalized event và trước khi đóng SQLite tạm.

Năm config graph mapping version 1.0.0, compiled OCSF 1.7.0, và 22 rule dùng native allow key đều qua preflight. Bảng ghi reference từ Mapping Registry sau khi đối chiếu version, SHA-256, class, activity, type UID và định dạng config với pin. Không bổ sung digest. Schema v2.1 khớp hash FIX.06A. Schema v1, Data Pipeline, projection và synchronization giữ nguyên.

| Normalized mapping | Version | Class UID | Activity ID | SHA-256 |
|---|---|---:|---|---|
| `suricata.alert` | 0.1.0 | 2004 | 1 | `c5987dae72346ef11e533ad57bdddec8052f05a99fdc9730ac2cdbeee0c3ae4d` |
| `linux_audit.user_auth` | 0.1.0 | 3002 | 99 | `007435d1d5f096d432f94c36ae8876d07e596a22532ec231bd8d91bb33f7a7a6` |
| `linux_audit.user_start` | 0.1.0 | 3002 | 1 | `7b400207adce403ea1f41b6e6b607589fdd696888a67678bb0924577a4a6756b` |
| `linux_audit.user_acct` | 0.1.0 | 3002 | 99 | `7fccda07058ca12cc428fc810a2688d1f0797082c45c76a5c12218521ea8d45c` |
| `linux_auth.ssh_login_accepted` | 0.1.3 | 3002 | 1 | `665c38b790317d0a35dab9df69f0d4e2c20d2729f6b6d1177ec31b62aff70780` |
| `suricata.flow` | 0.2.0 | 4001 | 6 | `302ccf1bcb6234d5ed05a8ae22aebdacccbdd5188d6e8a3dfa3ba08c53a773c7` |
| `apache_access.http_request` | 0.1.0 | 4002 | 1, 2, 3, 4, 5, 6, 7, 8, 9 | `3d7e8903160660b5eae80864db590dfd9125e2e2ffad7b046cba97cb77f831f9` |
| `suricata.dns` | 0.1.0 | 4003 | 1, 2 | `ed25ca2b393da1f5c37dad3970f5d62cbc5be907f508436f9016fcb6227eaa12` |

## Mapping preview trên dữ liệu thật

Pipeline dùng 17 source DS.02 đã đăng ký, SQLite tạm và OCSF Toolkit v0.9.0. Có 266/266 `READY`, `STORED`, `HANDOFF` và `VERIFIED_REPLAY_SCOPE`. PID và hostname OpenSSH được đối chiếu với raw bytes. Replay trả 266 `ALREADY_STORED`; integrity và foreign-key checks PASS. 10 cảnh báo DNS trùng baseline theo record ID và finding. Kết quả không dùng synthetic normalized event.

| Event class | Preview | Trường đối chiếu với normalized payload |
|---|---:|---|
| Authentication | 87 | OpenSSH PID 29/29, hostname 29/29, Audit PID 58/58 |
| NetworkActivity | 52 | Flow interval 52/52 |
| HTTPActivity | 96 | Apache request target 96/96 |
| DNSActivity | 22 | DNS query name 22/22 |
| DetectionFinding | 9 | 9 evidence occurrences |

Native Flow ID khớp 83/83 ở ba class Suricata. Tập 266 Event ID khớp chính xác với lượt KG.08R.4.

Verifier kiểm **461 candidate occurrence** theo role, JSON Pointer, observed value, canonical value, identity kind, qualifier và trạng thái fallback. Trong đó có **437 PENDING_RESOLUTION** và **24 FALLBACK_ONLY**. Fallback gồm 17 IP cần scope mạnh hơn và 7 DNS name không hợp lệ cho candidate. 11 DNS answer occurrence và 9 Alert evidence occurrence giữ nguyên dữ liệu và vị trí. Các count là kết quả quan sát của tập dữ liệu, không dùng làm ngưỡng chấp nhận candidate.

| Relationship role đề xuất | Candidate |
|---|---:|
| SOURCE_IP / DESTINATION_IP | 220 / 83 |
| HAS_ACCOUNT / OBSERVED_ON | 87 / 29 |
| TARGET_DOMAIN / QUERIES_DOMAIN | 9 / 22 |
| DNS_ANSWER_IP / DNS_ANSWER_DOMAIN | 9 / 2 |

## Correlation parity và hồi quy

Ground Truth được đọc sau khi tạo cả hai tập prediction. Kết quả từng cặp và tập record ID khớp KG.08R.4. Quy tắc tương quan được giữ nguyên.

| Quy tắc | Cặp so sánh | Recovered | Additional / missed / unverifiable |
|---|---:|---:|---|
| EC.01 Alert–Flow | 468 | 9/9 | 0 / 0 / 0 |
| EC.02 DNS–Flow | 1.144 | 22/22 | 0 / 0 / 0 |
| EC.03-O OpenSSH–Audit | 1.682 | 6/6 ứng viên quan sát | 0 / 0 / 0 |

EC.03, EC.04 và EC.05 vẫn BLOCKED vì thiếu namespace tài khoản có thẩm quyền hoặc network scope và endpoint máy chủ phù hợp. EC.03-O phản ánh ứng viên dựa trên quan sát.

- **59/59 FIX.06B** và **70/70 FIX.06A** PASS. Ruff PASS trên ba file Python mới.
- Toàn bộ pytest đạt **1.426 PASS, 61 FAIL, 61 ERROR, 13 SKIP và 803 subtest PASS**. 122 ca FAIL/ERROR khớp baseline theo node ID và trạng thái, với 0 lỗi mới.

Preview không cấp Entity ID hoặc Relationship ID và không kích hoạt `OBSERVED_LABEL`. Không ghi Neo4j hoặc database chính.

[JSON kiểm chứng và pin](fix06b_event_to_graph_mapping_verification.json) · [Audit chi tiết từng preview](fix06b_mapping_preview_audit.json)
