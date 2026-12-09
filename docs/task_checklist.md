# Checklist công việc

> Dọn lại 2026-12-10: tệp này **chỉ giữ việc còn mở**, sắp theo thứ tự ưu tiên. Việc đã xong (kèm ghi chú triển khai, số đo, ảnh nghiệm thu) nằm nguyên văn ở [task_checklist_archive.md](task_checklist_archive.md). Quyết định: [session.md](session.md); phạm vi: [scope-mvp.md](scope-mvp.md); kiến trúc và hiện trạng repo: [architecture.md](architecture.md); cách cài/chạy: [../README.md](../README.md).
>
> Mã việc (U4.2, A, B, C, D, E, G…) **giữ nguyên** để mã và tài liệu khác còn trỏ được (ví dụ `web/src/features.ts` trỏ tới mục U-4). `[ ]` = chưa xong; *(chặn: …)* = đang chờ một điều kiện bên ngoài.

## Hiện trạng (2026-12-10)

- **Xong:** M1, M3, M4 (OCO-2, GOSAT-2, ACOS GOSAT, OCO-3 và ERA5; nạp cục bộ hoặc tải từ nguồn), hai DAG (`dag_ingest_sources`, `dag_process_xco2`), API M6 + giao diện `web/` (Explorer, lưới ngày/tháng, trạm, kho dữ liệu, pipeline, sao lưu, người dùng), đăng nhập một vai trò, sao lưu/khôi phục, Desktop App (phần mã). Mốc demo 1–3 đã nghiệm thu trên dữ liệu thật.
- **Chưa có:** M5 (nội suy → COG), M7 (GeoNode), ERA5, ghép sounding ↔ trạm.
- **Thứ tự ưu tiên hiện hành:** (0) **S. Thêm nguồn dữ liệu (GOSAT-2, ACOS GOSAT, OCO-3, ERA5) theo yêu cầu 2026-12-10**; (1) U4.2 theo yêu cầu 2026-12-09; (2) đường găng MVP **A → B → C**; (3) dữ liệu và nợ kỹ thuật chạy xen kẽ, không chặn nhau.

---

## 0. S. Thêm nguồn dữ liệu: GOSAT-2, ACOS GOSAT, OCO-3, ERA5 (ưu tiên cao nhất, 2026-12-10)

Phạm vi đã chốt: **cả chuỗi tới lưới** (connector → RAW → xử lý M4 → Zarr). Hiện `run_ingest()`, `EarthdataConnector`, `registrar`, `domain.sounding_*`, `processing/reader.py` gắn cứng với `oco2`/`gosat2`. ACOS GOSAT và OCO-3 cùng định dạng Lite với OCO-2 (dùng lại `validate_lite` và reader h5py); ERA5 là dữ liệu lưới theo giờ nên cần validator, regrid và đích Zarr riêng. **GOSAT-2 (NIES, SFTP) đã có đường đọc và nạp cục bộ (`.h5`, 899 tệp đã xử lý) nhưng chưa có connector tải**; tài khoản GOSAT-2 đã được kích hoạt (2026-12-10) nên thêm connector SFTP (S2b). Nguồn `acos` (ACOS GOSAT, Earthdata) **khác** `gosat2`. Prototype tham chiếu: `legacy/m1-thu-nhận/connectors/` (`earthdata_lite.py`, `gosat2_sftp.py`, `cds_era5.py`) và `legacy/m4-xu-ly-song-song/aux_regrid.py`.

**Quyết định đã chốt:** dùng **một DAG ingest duy nhất nhận tham số `source`** (không tách DAG theo nguồn), nên đổi tên `dag_ingest_oco2` cho hết nghĩa "chỉ OCO-2" (tên mới đề xuất `dag_ingest_sources`, chốt ở S5). Đánh đổi: ít tệp, ít chỗ hỏng, nhưng các nguồn dùng chung lịch/pause/retry; đổi `dag_id` làm mất lịch sử run cũ trên Airflow UI.

### S1. Đăng ký nguồn (refactor, không đổi hành vi OCO-2)
- [x] Thêm bảng `SourceSpec` ở `co2.domain` (source, product, version, `concept_id`, regex tên tệp → ngày và phiên bản, hậu tố tệp, hàm đường dẫn RAW); khai báo `oco2`, `gosat2` vào bảng trước
- [x] Thay các nhánh `if source == ...` ở `domain.sounding_*`/`default_product_for`/`detect_sounding_source`, `ingestion/registrar.py`, `processing/reader.py`, `processing/discover.py` bằng tra bảng
- [x] Thêm hàm đường dẫn RAW cho `acos` và `oco3` ở `storage/paths.py` (theo mẫu `raw_oco2`, có test)
- [x] Toàn bộ test hiện có của OCO-2/GOSAT-2 **giữ nguyên kết quả** (lưới an toàn của refactor)

### S2. Connector ACOS GOSAT và OCO-3 (Earthdata, dùng chung tài khoản với OCO-2)
- [x] Tra `concept_id` và quy ước tên tệp thật trên GES DISC bằng `earthaccess` (ACOS: bản 11.0 theo prototype; OCO-3 Lite): **cần mạng và tài khoản**, ghi kết quả vào `SourceSpec`
- [x] Tổng quát hóa `EarthdataConnector` theo `SourceSpec` (thay regex `oco2_LtCO2_` cứng); `run_ingest(source=...)` và CLI `python -m co2.ingestion --source acos|oco3`
- [x] `get_watermark` và thu nhận tăng dần tách riêng theo `(source, product, version)`
- [x] Test với `client` giả (cùng kiểu test OCO-2); thử `--dry-run` rồi tải thật 1–3 ngày mỗi nguồn
- [x] Mở rộng `co2.ingestion local` (`SOURCES`, `_SUFFIX_BY_SOURCE`) cho hai nguồn mới nếu cần nạp từ thư mục

### S2b. Connector GOSAT-2 (NIES SFTP, `prdct.gosat-2.nies.go.jp`)
- [x] Port `legacy/m1-thu-nhận/connectors/gosat2_sftp.py` sang `SourceConnector` mới (`paramiko` thành extra `ingestion`); `search` duyệt `<root>/<version>/<năm>` và lấy ngày từ tên tệp bằng `domain.gosat2_day_from_name` (không dùng regex `20\d{6}` lỏng của prototype); `download` ghi `.part` rồi đổi tên, so kích thước `sftp.stat` với kích thước tải về
- [x] Biến môi trường `GOSAT2_USER`/`GOSAT2_PASSWORD` (thêm vào `.env.example`; chuyển qua Compose cho `airflow-*` như `EARTHDATA_*`); phân loại lỗi: sai mật khẩu (`paramiko.AuthenticationException`) → `AuthenticationError`, lỗi mạng/timeout/SSH → `TransientDownloadError`, thiếu tệp → `DownloadError`
- [x] Chốt `version` của sản phẩm FTS-2 SWFP (prototype chưa chọn; liệt kê bằng `list_versions()` trên tài khoản thật, so với phiên bản 899 tệp đã nạp cục bộ để không tạo khóa `raw_files` trùng nghĩa khác `version`)
- [x] **Chặn nhẹ:** prototype **chưa từng chạy** với tài khoản thật, nên đường dẫn `root`, tên tệp và quyền truy cập phải kiểm bằng `--dry-run` trước khi tải; cần mạng tới host NIES
- [x] Test với SFTP giả (không cần mạng), rồi tải thật 1–3 ngày; xác nhận `ingest_local_file` nhận `source=gosat2` qua `run_ingest(source='gosat2')` và `validate` dùng `GOSAT2_VARS`

### S3. Xử lý xuống lưới cho ACOS và OCO-3 (GOSAT-2 đã có M4, chỉ cần chạy cho tệp mới tải)
- [x] `processing/reader.py` nhận hai nguồn mới (cùng biến Lite nên dùng lại đường đọc OCO-2)
- [x] Chạy M4 ra `processed/grid/<source>/xco2_daily_0p1deg.zarr` và Parquet `processed/soundings/source=<source>/...` (đường dẫn đã hỗ trợ `source`)
- [x] `orchestration.process_step` đang **gắn cứng** `("oco2", "gosat2")` khi `source="all"` (và `monthly_step`): đổi sang lấy danh sách nguồn từ `SourceSpec`; `dag_process_xco2` thêm tham số `source` (`all` hoặc một nguồn) để chạy riêng từng nguồn
- [x] `run_monthly()` cho nguồn mới; `api/grid.py` (`Source = Literal["oco2", "gosat2"]`, docstring và mọi endpoint `/grid/*`), `api/repo.py` (lọc trạng thái xử lý chỉ cho `oco2|gosat2`: dòng 64–66, nên tệp ACOS/OCO-3 sẽ không có trạng thái OK/ERROR/PENDING), `api/analytics.py` (tên vệ tinh chữ hoa ↔ `source=`), `analysis/datasources.py` nhận `source` mới; `metadata.satellites` hiện đúng danh sách
- [x] Test golden/nhỏ cho từng nguồn; kiểm tệp có 0 sounding trong AOI vẫn `REGISTERED` (footprint `NULL`)

### S4. ERA5 (CDS): RAW → lưới phụ trợ
- [x] Port `cds_era5.py` sang `SourceConnector` mới: `search` mỗi ngày một `RemoteFile` (cắt theo `ERA5_LATENCY_DAYS`), `download` gom theo tháng, tách theo ngày UTC; phân loại lỗi (401/403/license → `AuthenticationError`, không retry)
- [x] Validator ERA5 (biến `u10, v10, t2m, blh, sp, tp`, trục `valid_time`, đủ 24 giờ) và đăng ký `raw_files` (`source='era5'`, `product='single-levels'`) với đường dẫn `paths.raw_era5`; thêm extra `cdsapi` vào `pyproject.toml`, `CDSAPI_KEY`/`CDSAPI_URL` vào `.env.example`
- [x] Port `aux_regrid.py` thành bước M4.6: ERA5 → lưới 0,1° ngày ghi `processed/grid/aux_daily_0p1deg.zarr` (`paths.grid_aux_zarr`); khóa idempotent theo `processing_runs` (`stage='aux'`)
- [x] **Chặn:** cần token CDS và đã chấp nhận license dataset; CDS xếp hàng chậm (prototype mới tải thật tháng 01/2026)
- [x] Test connector với client CDS giả
- [ ] Kiểm **một tháng thật** (mới tải thật 2 ngày 2026-11-01/02, ~vài MB/ngày; chưa thử yêu cầu gom cả tháng 30 ngày và hàng đợi CDS lúc đông)

### S5. DAG, giao diện, tài liệu
- [x] Đổi tên `dags/dag_ingest_oco2.py` → `dag_ingest_sources.py` (tên chốt ở đây), thêm tham số `source` (`oco2|gosat2|acos|oco3|era5`); `orchestration.ingest_step` nhận `source`; Asset `raw_xco2` chỉ phát cho nguồn sounding, ERA5 phát `raw_aux` (xem `co2_assets.py`)
- [x] **API chạy pipeline:** `co2/api/pipelines.py` (`PIPELINE_DAGS`, `RUN_PARAMS`, `RunRequest` thêm trường `source` kiểu enum, `build_conf` kiểm `source` hợp lệ và nhánh `if dag_id == "dag_ingest_oco2"` đổi theo `dag_id` mới), `co2/run_params.py` (thêm `check_source`; docstring nói "hai DAG"), `tests/api/test_pipelines.py` (12 chỗ), `tests/api/test_airflow.py`. Tham số `source` là **bắt buộc** hay mặc định `oco2`? Chọn mặc định `oco2` để lịch chạy hằng ngày cũ không đổi hành vi
- [x] **Màn Pipeline** (`web/src/views/admin/PipelinesView.tsx`, `web/src/utils/pipelineForm.ts`, `web/src/types/pipeline.ts`): đổi hằng `INGEST_DAG`; tiêu đề `DAG_TITLE` hiện "Thu nhận OCO-2 (M1)" thành tên chung; thêm **ô chọn nguồn** (`oco2|gosat2|acos|oco3|era5`) vào form chạy thủ công của cả DAG ingest và DAG xử lý (thêm `source` vào `IRunForm`, `buildRequest`, `formErrors`); cảnh báo theo nguồn (ví dụ ERA5: bị cắt theo độ trễ ~5 ngày, GOSAT-2: cần tài khoản NIES; `lookback_days`/`retry_rejected` chỉ áp cho nguồn có watermark); nhãn lịch sử run hiện `source` của run (đọc từ `conf`); thêm test cho `pipelineForm.ts` *(chưa làm: `web/` chưa có test runner (vitest); kiểm bằng `tsc -b` + `oxlint`, chưa chạy thử trên trình duyệt)*
- [x] **Màn Kho dữ liệu và Tổng quan** (`DataLakeView.tsx`, `AdminOverviewView.tsx`): bộ lọc nguồn của danh sách tệp RAW và cây phân vùng Parquet hiện nguồn mới; số liệu `by_source` đã sinh động theo dữ liệu nên chỉ cần kiểm lại; tệp ERA5 không có sounding nên phải hiển thị khác (không có cột trạng thái lưới/sounding)
- [x] **Giao diện Explorer và lưới** đang có **hai vệ tinh cứng**: `FilterPanel.tsx` (bảng nhãn nguồn, dòng 35, mặc định `['OCO2']`), `TimeSeriesChart.tsx` (chỉ vẽ hai chuỗi `OCO2`/`GOSAT2`, `satKey` cứng), `GridPanel.tsx` (`SOURCE_LABELS` chỉ hai nguồn), `types/grid.ts`, `useGridStore.ts`, `SoundingTooltip.tsx`, `PublishModal.tsx`, và các chuỗi chữ "NASA OCO-2 & JAXA GOSAT-2" ở `Header.tsx`, `ColorLegend.tsx`, `AnalyticsPanel.tsx`, `FilterPanel.tsx`. Cần một bảng nguồn dùng chung (nhãn, cơ quan, màu) thay vì cứng từng nơi, và biểu đồ chuỗi thời gian vẽ động theo số nguồn
- [x] **Desktop App** Tab 6 "Nạp dữ liệu vệ tinh" (`desktop/ui/app.py`, `desktop/core/init_flow.py`): ô chọn nguồn nạp cục bộ thêm `acos`/`oco3` nếu S2 mở rộng `co2.ingestion local`; thêm `GOSAT2_USER`/`GOSAT2_PASSWORD` và `CDSAPI_KEY` vào bước cấu hình `.env` (Tab 2, `desktop/core/env_config.py`)
- [x] Đổi tên trong tài liệu: `README.md`, `AGENTS.MD`, `architecture.md`, `huong_dan_van_hanh_pipeline.md`, `scope-mvp.md`, `thiet_ke_chi_tiet_...md`; cập nhật `architecture.md` (mục M1, M2, M4, trạng thái GOSAT/ERA5 hết **[HOÃN]**) và `scope-mvp.md` dòng GOSAT
- [x] Pool `nasa_earthdata` dùng chung cho `oco2|acos|oco3`; `gosat2` (NIES) và ERA5 (CDS) mỗi nguồn một pool riêng vì máy chủ và hạn mức khác nhau, tạo trong `deploy/airflow/init.sh`
- [x] Build lại image `co2-airflow` (đổi code `co2`), khởi động lại `dask-worker`; DAG mới tạo ở trạng thái paused *(2026-12-10: đã build, `docker compose up -d`, pool mới có, `dag_ingest_sources` nạp không lỗi, đang paused; DAG cũ `dag_ingest_oco2` đang **bỏ pause** nên cần bỏ pause DAG mới để giữ lịch hằng ngày)*
- [ ] Build lại image `co2-api` và `co2-web` (đổi code `co2.api` và `web/`) rồi kiểm giao diện trên trình duyệt: nguồn mới ở Explorer/lưới, form Pipeline (ô `source`), Kho dữ liệu (lọc nguồn, ERA5), Tổng quan (`processing_aux`)

---

## 1. Làm ngay

### 1.1 U4.2 Xử lý/nội suy (cờ `processing` đã bật; lát 1 hạ tầng xong 2026-12-09, lát 2 code xong 2026-12-10)
Backend `co2.analysis` + `/admin/processing/*`, tác vụ chạy tiến trình con cục bộ, file/mô hình ở volume `analysis_data` (người dùng chọn, không qua Airflow/S3). Ba loại tác vụ chạy được (`imputation_benchmark`, `imputation_run`, `co2_map`); bốn loại còn lại trả **501**.
- [x] **Lát 2 – khôi phục dữ liệu thiếu (`imputation_*`) và nội suy bản đồ `co2_map`** (`co2.analysis.imputation`, `mapping`, `util`); extra `analysis` thêm `lightgbm`, `scipy`, ghim phiên bản; `analysis-dl` = `torch>=2.2` + `pypots>=0.8`. Test: `tests/analysis/test_imputation.py` (gồm SAITS/BRITS), `test_mapping.py`
- [x] `deploy/api/Dockerfile` cài `.[api,analysis,analysis-dl]` (torch bản CPU, `libgomp1` cho LightGBM/XGBoost); tắt học sâu bằng `--build-arg INSTALL_DL=false`
- [ ] Build lại image `co2-api` trên stack đang chạy (`docker compose up -d --build api`) rồi kiểm giao diện `/processing` trên trình duyệt và với S3/Postgres thật: chạy thử `imputation_run` với kho trạm Parquet và `co2_map` với ranh giới Quảng Ninh (mới kiểm bằng dữ liệu giả lập)
- [ ] Đối chiếu kết quả với số liệu báo cáo (legacy đã đối chiếu: LOSO RMSE 65,5 / 65,3 / 60,5 ppm) khi có dữ liệu CO2 trạm + XCO2; `dl_models.py` (ResMLP, FT-Transformer) chưa port vì chỉ `xco2_*` dùng
- [ ] *(chặn: cần dữ liệu CO2 máy cầm tay hoặc mô hình đã huấn luyện)* `co_model_train`, `co_to_co2`, `xco2_model_train`, `xco2_to_co2`
- [ ] Sao lưu volume `analysis_data` (nằm ngoài S3/Postgres nên `co2.backup` chưa bao gồm)
- [ ] Về sau: chuyển tác vụ sang Airflow/S3 nếu cần (hiện tranh tài nguyên với API)

### 1.2 D. Nạp nốt kho cục bộ `D:\data\carbon\Co2Data`
Tình trạng (cuối 2026-12-09): GOSAT-2 899/899 đã xong M1 + M4. OCO-2 v11.2r: đã nạp 794/973 tệp, **573** xong M4, **221** xong M1 chưa M4, **179** chưa nạp. Ổ `D:` đầy (còn 0,04 GB) làm Postgres lỗi `could not fdatasync` và Docker Desktop dừng.
- [ ] Giải phóng ~15–20 GB trên ổ `D:` (hoặc chuyển Docker disk image sang ổ còn > 70 GB trống), rồi `docker compose up -d`
- [ ] Chạy lại `python -m co2.ingestion local --src "D:\data\carbon\Co2Data" --source oco2 --process --workers 4` (idempotent): nạp 179 tệp còn thiếu và chạy M4 cho ~400 tệp chưa xử lý
- [ ] Chạy `monthly.run_monthly()` trên S3 thật cho các tháng mới và thêm test trong `tests/processing/`
- [ ] Kiểm tra `processed/soundings/.../month=01/` còn `part-0.parquet` cũ không; nếu còn thì xóa rồi chạy lại `--force` cho tháng 1 (không thì đọc cả thư mục tháng bị trùng dòng)
- [ ] **Quyết định:** backfill từ NASA (~1 năm, ~24 giờ vì ~0,2 MB/s) còn cần không, khi đã có kho cục bộ? `dag_ingest_sources` (mặc định `source=oco2`) vẫn thu tăng dần phần mới

### 1.3 Dọn sau khi gộp `.env` (2026-12-10)
- [x] Kiểm `.env` đúng rồi xóa `.env.root-old` và `.env.deploy-old` (chứa secret, đã bị `.gitignore` chặn)
- [ ] `docker compose up -d` lần đầu từ **gốc repo** để tạo lại scheduler theo cấu hình mới; xác nhận `dag_ingest_sources` vẫn thấy `EARTHDATA_*`
- [ ] Máy khác đang có `deploy/.env` riêng: gộp tay vào `.env` gốc; `BACKUP_HOST_DIR` tương đối giờ tính từ gốc repo (`../x` cũ → `./x`)

### 1.4 Desktop App (phần mã xong; còn đóng gói và kiểm thật)
- [ ] Cài `pyinstaller`, dựng lại `CO2Launcher.exe` (`desktop/build_exe.ps1`; layout compose/`.env` đổi 2026-12-10), kiểm trên máy Windows sạch + stack Docker thật
- [ ] Thử Tab 6 (nạp dữ liệu vệ tinh cục bộ) trên stack Docker thật với thư mục dữ liệu thật (mới có test với Runner giả)

---

## 2. Đường găng MVP: bản đồ tháng XCO2 + độ bất định trên GeoNode, sinh tự động

Thứ tự đã chốt: **A → B → C** (D, E chạy nền/xen kẽ).

### A. Airflow: xác nhận chuỗi tự động (phần còn lại)
- [ ] Xác nhận trên stack thật chuỗi `dag_ingest_sources` → Asset → `dag_process_xco2`: run theo lịch đầu tiên ở chế độ tăng dần phải tải ~22 tệp NASA ≈ 80 phút (~3,8 phút/tệp)
- [ ] Run ingest "không có tệp mới" kết thúc thành công; cách ly một tệp hỏng qua Airflow (đã có test ở mức package)
- [ ] Ảnh chụp UI để trình diễn và đo thời gian một run đầy đủ

### B. M5 baseline: nội suy → độ bất định → COG → `products`
Baseline IDW trên lưới tháng **xong 2026-12-10** (nhánh `m5-baseline`, chi tiết ở `session.md`). Phụ thuộc quyết định ở mục 3.
- [ ] Chốt tên mô hình trong COG (`m<model>`: có kèm phiên bản không) và `model_name/model_version` ở `products` (đang tạm `idw` / `v1`; `xco2_monthly` + `xco2_unc_monthly`)
- [x] `src/co2/ml/`: IDW baseline trên lưới tháng, đầu ra bản đồ liên tục + độ bất định (`idw`, `evaluate`, `product`)
- [x] Ghi COG (`storage.cog_io.write_cog`) + `catalog.upsert_product`; CLI `python -m co2.ml idw|evaluate`
- [x] Đánh giá baseline theo khối không gian (RMSE/MAE/bias/R², coverage): RMSE 1,03 ppm, mốc trung bình 1,30
- [x] Chạy `python -m co2.ml idw` cho mọi tháng OCO-2 đủ ngưỡng (14 tháng, 28 dòng `products`); tháng < 100 ô tự bị bỏ qua
- [x] API `/products*` + chế độ "Bản đồ nội suy" trong Explorer (2026-12-10, nhánh `m5-baseline`); còn kiểm build image `api`/`web`
- [ ] IDW cho lưới ngày (hiện chỉ tháng); Kriging so với IDW
- [ ] `dags/dag_extract_co2.py` (Asset `processed_grid` → `product_xco2`): **làm sau S5** (S5 sửa `dags/` và `co2_assets.py`)

### C. M7 publish sang GeoNode
Người dùng đã có project chạy trên nền GeoNode; nếu bản đồ do hệ thống đó tạo và hiển thị thì C có thể giảm hoặc bỏ (xem mục 3).
- [ ] Xác nhận phiên bản GeoNode, địa chỉ, tài khoản dịch vụ quyền tối thiểu; thử tay upload một COG (UI và `POST /api/v2/uploads/upload`) để kiểm tra đường dẫn API trong `architecture.md` mục M7
- [ ] `src/co2/publisher/`: chính sách chọn (bản đồ tháng + ngày gần nhất) → upload → chờ import → metadata → quyền → ghi `geonode_id`, `publish_status`; GeoNode lỗi thì giữ `PENDING`, upload lỗi thì `FAILED` và xóa tài nguyên dở dang
- [ ] `dags/dag_publish_geonode.py` (Asset `product_xco2`)
- [ ] Kiểm tra đầu-cuối: một chu kỳ từ RAW đến bản đồ tháng trên GeoNode, không can thiệp tay

---

## 3. Cần quyết định / xác nhận (không tự quyết)

- [ ] **Ai làm nội suy XCO2 → CO2:** ta (M5, mục B) hay phía quản lý/giao diện (ta chỉ cấp lưới)? Đầu ra bản đồ là COG trong `products`, GeoNode, hay chỉ qua API. Quyết định này quyết định B, C và U4.3
- [ ] **Cấu hình tham số (U4.4):** lưu ở đâu (DB hay `params` của DAG) và cảnh báo xử lý lại khi đổi `params_hash` (QC/AOI/độ phân giải đổi băm nên các tệp bị xử lý lại)
- [ ] **Dữ liệu trạm:** nhà cung cấp xác nhận đơn vị và múi giờ (hiện suy từ dữ liệu: bức xạ cho thấy `getTime` là UTC+7); nếu khác thì đổi `StationParams` rồi `process --force`
- [ ] **Thầy hướng dẫn:** CO2 App, nhiều nguồn vệ tinh, deep learning có bắt buộc không (xem `scope-mvp.md` mục 7)
- [ ] Dữ liệu CO2 máy cầm tay / mô hình huấn luyện sẵn để mở khóa phần bị chặn của U4.2 (mục 1.1)

---

## U-4. Giao diện đã có mã nhưng **ẩn** (cờ ở `web/src/features.ts`, mã vẫn nằm trong `web/`)

`legacy/co2_app` và `legacy/co2_frontend` giữ làm tham chiếu đến khi xong U-4. Mỗi mục phụ thuộc quyết định ở mục 3 nên chưa chia nhỏ; chia khi đến lượt.

- [ ] **U4.2 Xử lý/nội suy** (cờ `processing` **đã bật**): xem mục 1.1
- [ ] **U4.3 Publish** (cờ `publish`). FE: `PublishModal`, `ExportMapPreview`, danh sách lớp raster nền. Legacy tạo GeoTIFF IDW tại chỗ rồi upload GeoNode bằng cookie người dùng; sẽ thay bằng luồng M5 → `products` → M7 với tài khoản dịch vụ. Phụ thuộc **B** và **C**
- [ ] **U4.4 Cấu hình tham số** (cờ `settings`). FE: `SettingsView`, `AdminSettingsView`. Phụ thuộc quyết định "cấu hình tham số" ở mục 3
- [ ] **U4.5 Bộ lọc đã gỡ khỏi Explorer:** `observation_modes` (cần M4 giữ chế độ quan sát) và `quality_flag` (cần bỏ QC cứng flag 0 ở M4). *Chọn GOSAT-2 đã có từ 2026-12-09* (danh sách nguồn lấy từ `metadata.satellites`, hiện khi có dữ liệu); connector tự động GOSAT-2 từ nguồn vẫn hoãn

---

## 4. Dữ liệu trạm, nợ kỹ thuật và kiểm chứng còn nợ (xen kẽ, không chặn MVP)

### Dữ liệu trạm (G, phần còn lại)
- [ ] **Luật QC chặt hơn ở `co2.stations.params`:** nhiệt độ của `QN_TNMT_KHICLN` rơi về ~0 °C suốt nhiều tuần cuối 2025 mà vẫn qua QC (`temperature` hợp lệ −5…45 °C) → cảm biến tắt
- [ ] Ghép sounding ↔ trạm (`collocation`, M4.7, port từ `legacy/`) nếu còn cần cho ablation
- [ ] DAG trạm (`dag_ingest_station`, `dag_process_station`, Asset `raw_station`): chỉ làm nếu về sau có nguồn cập nhật định kỳ
- [ ] Nới ràng buộc "champion không phụ thuộc đặc trưng trạm": chỉ khi có dữ liệu trạm cho ngày mới

### E. Nợ kỹ thuật nhỏ
- [ ] Ghim tag `SEAWEEDFS_TAG` và `amazon/aws-cli` trong Compose (đang `latest`)
- [ ] Hàm mở rộng trục thời gian Zarr (hiện cố định đến 2030-12-31; chưa cấp bách)
- [ ] Lưới ngày: `find` chunk tốn ~15 ms/ngày (đo 168 ngày: 2,3–2,6 s lần đầu mỗi 60 s). OCO-2 đã có ≥ 284 ngày (session 2026-12-09), nên xét đọc `n_obs` đã consolidate hoặc nâng TTL cache trước khi lưới lớn hơn
- [ ] Airflow chưa có đăng nhập (dev: `SIMPLE_AUTH_MANAGER_ALL_ADMINS`; cổng chỉ bind `127.0.0.1`); đổi sang auth manager thật thì đặt `API_AIRFLOW_USERNAME/PASSWORD`
- [ ] FE chưa có test tự động (chưa có vitest); form kích hoạt DAG và các màn mới chỉ kiểm bằng Playwright tay

### Kiểm chứng còn nợ (ghi nhận từ các mục đã xong; chi tiết ở archive)
- [ ] Gọi từ **container `api`** tới `airflow-apiserver` trong Compose (đã kiểm với API chạy cục bộ → Airflow trong Docker, U2.20)
- [ ] Tạo/sửa trạm qua form trong trình duyệt (U4.1: chỉ có test API, chưa ghi vào danh mục thật)
- [ ] Quan sát số liệu kho **thay đổi** sau một run có tệp mới hoặc `force` (U2.20: kho không còn tệp chờ nên chỉ thấy run idempotent)
- [ ] So lại U1.32 (KPI Explorer) với geopandas trên dữ liệu mới (đã so ở 1 052 dòng lúc trước)
- [ ] `/admin/partitions` trên kho lớn (nay hàng trăm tệp/nguồn × footer GET; mới đo trên kho nhỏ)

---

## 5. Sau MVP

### AI + MLOps (T11–T15)
- [x] ~~ERA5: connector + regrid~~ đã xong trong mục S4 (một DAG `dag_ingest_sources`, `GOSAT2_*`/`CDSAPI_*` đã truyền vào scheduler)
- [ ] XGBoost/RF + độ bất định (quantile/ensemble), chia theo khối không gian–thời gian; champion phải thắng baseline nội suy theo RMSE trên tập kiểm tra cố định
- [ ] MLflow (CSDL `mlflow`, artifact bucket `models`), `dag_train_model`
- [ ] Thí nghiệm ablation đặc trưng trạm (phụ thuộc dữ liệu trạm, mục 4)

### Hoàn thiện
- [ ] **Cảnh báo lỗi DAG qua email** (hoãn từ bước A): `on_failure_callback`/SMTP cho các DAG; chọn máy chủ SMTP (hoặc Telegram thay thế), đặt thông tin xác thực qua env. Cần thiết để đạt chỉ tiêu vận hành, không chặn MVP
- [ ] M6 phần còn lại: `/products`, `/products/{id}/point`, `/products/timeseries`, tile qua TiTiler; p95 ≤ 500 ms (danh mục), ≤ 2 s (chuỗi thời gian 1 năm tại một điểm)
- [ ] (Tùy chọn) trang HTML MapLibre + TiTiler có slider ngày
- [ ] Xử lý RAW trực tiếp trên S3 (không tải tạm) nếu muốn bớt I/O
- [ ] Đo lại benchmark scaling ở chế độ stress sau khi đổi cách ghi Parquet; cân nhắc chuyển việc ghi sounding sang worker
- [ ] Khóa chống hai `run()` đồng thời ở tầng ứng dụng (ngoài `max_active_runs=1`)
- [ ] Rủi ro đã biết: nếu NASA phát hành lại cùng ngày với tên tệp mới thì `raw_files` có hai tệp một ngày (`discover` đã chọn một tệp/ngày, nhưng tệp cũ vẫn nằm trong danh mục)

---

## 6. Nghiệm thu, báo cáo và tài liệu (T18–T21)

- [ ] Thu số liệu: độ trễ thu nhận (định nghĩa lại vì NASA trễ ~2 tháng), tỷ lệ DAG thành công ≥ 95%/tháng, idempotent, scaling (nêu rõ giới hạn I/O), champion vs baseline, hiệu năng API
- [ ] Kiểm thử cô lập lỗi giữa hai stack (nền tảng ↔ GeoNode)
- [ ] Sao lưu (phần còn lại): volume `analysis_data`; chép `BACKUP_DIR` ra ổ khác; chạy thử bucket `raw` (14,6 GB) khi có ổ đủ chỗ
- [ ] Thêm mô tả bảng `processing_runs` vào `thiet_ke_chi_tiet_nen_tang_giam_sat_CO2.md` (hiện chỉ có trong `architecture.md`); xuất lại bản Word nếu cần nộp (tệp `.docx` đã bị xóa)
- [ ] Khi port xong ERA5/trạm/ghép (hoặc quyết định bỏ): xóa `legacy/`, hai test `tests/processing/test_golden_*.py` và hai script `scripts/*_legacy_oco2.py`

---

## Đã xong (chi tiết nguyên văn ở [task_checklist_archive.md](task_checklist_archive.md))

| Nhóm | Nội dung | Mốc |
| --- | --- | --- |
| Bước 0–4 | Compose Postgres/PostGIS + SeaweedFS, `co2.storage`, M1 (OCO-2), M4 (lưới ngày/tháng, Dask), golden test, đo scaling, di chuyển 121 tệp cũ | 2026-12-06 |
| U-0, U-0.x | Phân tích legacy so với pipeline mới; chốt vị trí mã (`src/co2/api/`, `web/`), tiền tố `/api/v1`, xác thực riêng, không có người xem ngoài | 2026-12-06 |
| U-1 (U1.1–U1.32) | Khung API, đọc sounding từ S3 bằng DuckDB, 5 endpoint dữ liệu, đưa FE vào `web/`, Docker `api` + `web`; **nghiệm thu mốc demo 1** | 2026-12-06/08 |
| U-2a (U2a.1–15) | Đăng nhập một vai trò: argon2id + JWT, `/auth/*`, `/users`, giới hạn đăng nhập sai, màn `/login` và quản lý người dùng | 2026-12-07 |
| U-2 (U2.1–U2.20) | `/admin/{overview,raw-files,processing-runs,partitions,export,services}`, client Airflow REST, `/admin/pipelines`, các màn Tổng quan/Kho dữ liệu/Pipeline; **nghiệm thu mốc demo 2** | 2026-12-07/08 |
| U-3 (U3.1–U3.11) | `/grid/*` (lưới ngày/tháng, dạng cột thưa), lớp deck.gl, tooltip, chuỗi thời gian theo ô; **nghiệm thu mốc demo 3** | 2026-12-07/08 |
| U4.1, U4.6 | Trạm quan trắc (`/stations*`, `/admin/stations`, màn Trạm) và xuất sounding/trạm CSV/GeoJSON | 2026-12-08 |
| A (phần xong) | Image Airflow 3.3.2, Compose (Airflow + Dask dịch vụ), `dag_ingest_oco2`, `dag_process_xco2`, kiểm trên stack thật | 2026-12-06 |
| G (phần chính) | Nhập một lần dữ liệu trạm: `co2.stations` (`ingest`, `process`), bảng `stations`, Parquet số đo, 817 673 dòng, 10 trạm | 2026-12-07 |
| Sao lưu | `co2.backup` (DB + gương S3), nút `/backups`, diễn tập khôi phục thật | 2026-12-09 |
| Desktop App (phần mã) | Kiểm điều kiện, cấu hình `.env`, chạy Compose, nạp từ backup, khởi tạo trắng, tạo user, nạp vệ tinh cục bộ, spec PyInstaller | 2026-12-09 |
| Nạp cục bộ GOSAT-2 + OCO-2, giao diện theo nguồn, lọc tỉnh (Quảng Ninh) | `co2.ingestion local`, lưới theo nguồn, `/boundaries/provinces`, `AppShell` thống nhất | 2026-12-09 |
| Gộp `.env` | Một `.env` duy nhất + `docker-compose.yml` ở gốc repo | 2026-12-10 |
