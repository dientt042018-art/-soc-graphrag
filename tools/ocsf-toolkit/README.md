# OCSF Toolkit v0.9.0

Runtime tìm binary Windows AMD64 tại `tools/ocsf-toolkit/bin/ocsf-toolkit.exe` trong source checkout. Cài từ ZIP phát hành chính thức và truyền đường dẫn tường minh. [Release v0.9.0](https://github.com/ocsf/ocsf-toolkit/releases/tag/v0.9.0) · [Release assets và SHA-256](https://github.com/ocsf/ocsf-toolkit/releases/expanded_assets/v0.9.0)

| Artifact | SHA-256 |
| --- | --- |
| `ocsf-toolkit_v0.9.0_windows_amd64.zip` | `57e2dbd412f61bfc8b5940655b8d16f605bb6ee488a502f3dd5a379ac2267cae` |
| `ocsf-toolkit.exe` | `0b3e76b00797728baed9a6a351f271b942e1701f59d6442611a8caec4142cd22` |

```powershell
uv run --project backend --locked python tools/ocsf-toolkit/install.py --archive D:\artifacts\ocsf-toolkit_v0.9.0_windows_amd64.zip
```

Installer xác minh SHA-256 của ZIP và executable cùng output `ocsf-toolkit v0.9.0`. Bản cài đi kèm `LICENSE` Apache-2.0, `NOTICE` và `THIRD_PARTY_LICENSES.md` nguyên bản từ release. Thư mục `bin/` nằm ngoài Git. Khi dùng wheel, caller có thể truyền đường dẫn tuyệt đối của binary đã xác minh vào `ToolkitAdapter(executable=...)`.

Windows AMD64 là nền tảng Toolkit đã được pin và kiểm chứng. API, worker hiện có và các bước normalization tới Candidate Event không cần cài executable. Toolkit suite dùng binary khi đã provision. Adapter, Evidence Quality và Processing Decision chạy được trực tiếp trong core nội bộ khi caller cung cấp đầu vào tương ứng.
