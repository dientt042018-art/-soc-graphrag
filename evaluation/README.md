# Test artifacts RussellMitchell

Các harness dùng replay pack 135 dòng, `manifest.json` cạnh pack và archive `russellmitchell_no-pcaps.zip`. Cấp đường dẫn tới bản chỉ đọc nằm trong vùng evaluation riêng. Harness so khớp SHA-256, manifest và các vùng byte với baseline INT.07D.

| Tệp | SHA-256 |
| --- | --- |
| `records.jsonl` | `8d8f4a6d22185f09a3ea24bd019bb99256707370eeb53278fb6f29c81c0c964a` |
| `russellmitchell_no-pcaps.zip` | `51a03f51daea0fbbdcfe9b8abe0dbbe10633716f4f98074f861204a162ee1978` |

```powershell
$pack = 'D:\artifacts\russellmitchell\records.jsonl'
$archive = 'D:\artifacts\russellmitchell\russellmitchell_no-pcaps.zip'
$env:SOC_TEST_RUSSELL_SAMPLE = $pack
$env:SOC_TEST_RUSSELL_ARCHIVE = $archive
uv run --project backend --locked pytest
uv run --project backend --locked python -B scripts/verify-event-builder.py --allow-draft --sample $pack --archive $archive
uv run --project backend --locked python -B scripts/verify-event-builder.py --allow-draft --sample $pack --archive $archive --allow-archive-attribution
```

Nếu chưa cấp biến fixture, pytest bỏ qua các ca dữ liệu thật tương ứng. Runtime core test dùng fixture tổng hợp, mapping SOC và schema đi kèm. Ba ca CLI thật chạy khi Toolkit đã được cài. [Toolkit installer](../tools/ocsf-toolkit/README.md)
