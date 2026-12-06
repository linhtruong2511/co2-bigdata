# legacy/ – prototype cũ, chỉ để tham chiếu

Hai thư mục này là bản thử nghiệm ban đầu của M1 và M4. Phần OCO-2 đã được **viết lại** thành `src/co2/ingestion/` và `src/co2/processing/`; **không phát triển thêm ở đây**.

| Thư mục | Còn dùng để làm gì |
| --- | --- |
| `m1-thu-nhận/` | Tham chiếu khi port: connector ERA5 (`connectors/cds_era5.py`), connector/normalizer trạm (`connectors/station_local.py`, `normalizers/station.py`), GOSAT-2 (hoãn) |
| `m4-xu-ly-song-song/` | Tham chiếu khi port: `aux_regrid.py` (ERA5 → lưới), `collocation.py` (ghép sounding ↔ trạm) |
| `*/data/` (bị `.gitignore`, ~7 GB) | RAW OCO-2 cũ và đầu ra prototype, dùng làm chuẩn so sánh của `tests/processing/test_golden_*.py` và `scripts/migrate_legacy_oco2.py` |

Xóa `legacy/` được khi đã port xong ERA5/trạm/ghép (hoặc quyết định bỏ), và dữ liệu `data/` không còn cần cho golden test. Khi đó xóa luôn hai test golden và `scripts/migrate_legacy_oco2.py`, `scripts/verify_legacy_oco2.py`.

README trong từng thư mục mô tả cách chạy prototype (cần `pip install -r requirements.txt` riêng; đường dẫn `..\..\.venv` đã chỉnh theo vị trí mới).
