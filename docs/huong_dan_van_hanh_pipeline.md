# Hướng dẫn vận hành pipeline: từ tác vụ thu nhận CO2 đến dữ liệu trong các bucket

> Dành cho người vận hành/phát triển nền tảng. Mọi lệnh dưới đây đã chạy thử trên stack Compose của repo (Airflow 3.3.2, Dask service, SeaweedFS, Postgres). Kiến trúc: [architecture.md](architecture.md); cài đặt: [../README.md](../README.md).

## 1. Bức tranh tổng thể

```
NASA Earthdata (OCO-2, ACOS, OCO-3) · NIES SFTP (GOSAT-2) · Copernicus CDS (ERA5)
     │  (1) dag_ingest_sources  — tham số `source`; hằng ngày chỉ chạy oco2, nguồn khác chạy tay
     ▼
bucket raw ─────────────  raw/oco2/v11.3r/YYYY/MM/DD/<tệp>.nc4        + bảng raw_files (danh mục)
                          (cùng kiểu cho gosat2/acos/oco3; ERA5: raw/era5/YYYY/MM/DD/era5_sl_YYYYMMDD.nc)
     │  phát Asset `raw_xco2` (nguồn vệ tinh) hoặc `raw_aux` (ERA5), chỉ khi có tệp MỚI
     ▼
     │  (2) dag_process_xco2  — tự chạy khi có Asset, hoặc chạy tay
     │      process_daily ──► aggregate_monthly ──► announce_new_grid
     │          (Dask)              (gộp tháng)         (phát Asset `processed_grid`)
     │          └──► check_errors (làm run "failed" nếu có tệp lỗi)
     ▼
bucket processed ───────  grid/xco2_daily_0p1deg.zarr                 lưới ngày (OCO-2; nguồn khác: grid/<source>/...)
                          grid/xco2_monthly_0p1deg.zarr               lưới tháng
                          grid/aux_daily_0p1deg.zarr                  lưới phụ trợ ERA5 (stage `aux`)
                          soundings/source=oco2/year=YYYY/month=MM/part-YYYYMMDD.parquet
                                                                      + bảng processing_runs (lịch sử xử lý)
```

Các bước sau (M5 nội suy → bucket `products`, publish GeoNode) **chưa làm**; `processed_grid` là điểm nối cho chúng.

Hai nguyên tắc cần nhớ:

- **Idempotent:** chạy lại cùng tham số không sinh dữ liệu trùng. Thu nhận bỏ qua tệp đã có trong `raw_files`; xử lý bỏ qua tệp đã có dòng `OK` trong `processing_runs` cùng `params_hash`.
- **Dữ liệu chảy qua S3/Postgres, DAG chỉ điều phối.** Logic nằm ở package `co2` (`co2.orchestration`, `co2.ingestion`, `co2.processing`); tệp DAG trong `dags/` chỉ gọi hàm.

## 2. Chuẩn bị (làm một lần)

1. `.env` ở **gốc repo** (tệp cấu hình duy nhất, sao từ `.env.example`): mật khẩu Postgres, khóa S3, `AIRFLOW_FERNET_KEY`, `AIRFLOW_JWT_SECRET`.
2. Cũng trong `.env` (chỉ điền nguồn bạn dùng; chỉ container `airflow-scheduler` nhận các biến này vì task chạy trong tiến trình con của nó):
   - OCO-2, ACOS, OCO-3: `EARTHDATA_USERNAME` + `EARTHDATA_PASSWORD` (hoặc `EARTHDATA_TOKEN`); tài khoản đã chấp nhận EULA "NASA GESDISC DATA ARCHIVE".
   - GOSAT-2: `GOSAT2_USER` + `GOSAT2_PASSWORD` (tài khoản GOSAT-2 Data Archive của NIES).
   - ERA5: `CDSAPI_KEY` (token trang hồ sơ CDS; `CDSAPI_URL` không bắt buộc) và đã bấm chấp nhận license dataset "ERA5 hourly data on single levels".
3. Khởi động stack và tạo schema:

   ```
   docker compose up -d                 # lần đầu build image co2-airflow ~8 phút
   .venv\Scripts\alembic upgrade head
   ```

   `airflow-init` tự tạo bốn **pool** 1 slot (`nasa_earthdata`, `nies_gosat2`, `cds_era5`, `dask_jobs`) nên không phải tạo tay. Máy đã chạy từ trước: chạy lại `docker compose up airflow-init` để thêm hai pool mới.
4. Địa chỉ: Airflow UI http://127.0.0.1:8080 (dev, không đăng nhập) · Dask dashboard http://127.0.0.1:8787 · SeaweedFS filer (duyệt bucket) http://127.0.0.1:8888.
5. **Cả hai DAG mặc định ở trạng thái paused.** Bỏ pause trong UI (công tắc cạnh tên DAG) hoặc:

   ```
   docker compose exec airflow-scheduler airflow dags unpause dag_ingest_sources
   docker compose exec airflow-scheduler airflow dags unpause dag_process_xco2
   ```

   > Bỏ pause `dag_ingest_sources` sẽ tạo **ngay** một run theo lịch (`source=oco2`) ở chế độ tăng dần, tức là tải mọi tệp NASA mới hơn watermark (có thể hàng chục tệp, ~4 phút/tệp). Nếu chưa muốn, hãy backfill có kiểm soát trước (mục 3.2) hoặc bỏ pause đúng lúc muốn chạy.

   Nên bỏ pause `dag_process_xco2` trước, rồi mới `dag_ingest_sources`, để không lỡ sự kiện `raw_xco2`/`raw_aux`. Nếu lỡ, trigger tay `dag_process_xco2` (mặc định nó xử lý mọi tệp RAW chưa xử lý nên không mất gì).

## 3. Tạo tác vụ thu nhận dữ liệu (`dag_ingest_sources`)

Một DAG cho mọi nguồn, chọn bằng tham số `source` (`oco2` mặc định | `gosat2` | `acos` | `oco3` | `era5`). Lịch hằng ngày luôn chạy `oco2`; muốn nguồn khác tự động thì thêm DAG/lịch hoặc chạy tay. Mỗi nhà cung cấp một task + pool riêng (`ingest_nasa` / `nasa_earthdata`, `ingest_gosat2` / `nies_gosat2`, `ingest_era5` / `cds_era5`); hai task không khớp `source` được skip.

### 3.1 Chạy theo lịch (tăng dần)

`schedule="@daily"` (00:00 UTC). Mỗi run tìm trong khoảng `[watermark − lookback_days, hôm nay]`, với `watermark = max(time_end)` của các tệp `REGISTERED` trong `raw_files`; tải phần thiếu, bỏ phần đã có. Lùi 7 ngày để bắt tệp NASA đăng muộn hoặc tải lỗi lần trước (phần chồng lấp không tốn băng thông).

Danh mục rỗng mà không có `start` thì DAG **fail ngay** (không tự tải từ 2014): phải backfill lần đầu.

### 3.2 Backfill / chạy tay có tham số

Trong UI: DAG → **Trigger** → điền tham số. Hoặc dòng lệnh:

```
docker compose exec airflow-scheduler airflow dags trigger dag_ingest_sources \
    --conf '{"source":"acos","start":"2026-09-01","end":"2026-09-30"}'
```

| Tham số | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `source` | `oco2` | Nguồn cần thu nhận: `oco2`, `gosat2`, `acos`, `oco3`, `era5` |
| `start` | trống | Có giá trị = **backfill** `[start, end]`; trống = tăng dần theo watermark. Định dạng `YYYY-MM-DD` |
| `end` | trống (hôm nay UTC) | Ngày cuối |
| `lookback_days` | 7 | (tăng dần) lùi bao nhiêu ngày so với watermark |
| `retry_rejected` | false | Tải lại cả tệp từng bị `REJECTED` |

Riêng GOSAT-2: phiên bản ingest mặc định `0230` (2019–2026; kho cục bộ cũ là `0220`, M4 chọn phiên bản cao nhất mỗi ngày), tệp ~2,6 MB nên nhanh. ERA5: CDS xếp hàng chậm nên connector gom **một yêu cầu mỗi tháng**; ngày mới nhất bị cắt theo độ trễ ~6 ngày. ACOS/OCO-3 tải qua Earthdata như OCO-2.

Ước lượng thời gian (OCO-2): NASA tải ~0,2 MB/s ≈ 4 phút/tệp (~60 MB). Backfill 1 năm ≈ 24 giờ, vượt `execution_timeout` 12 giờ của task, nên **chia theo quý/tháng**. Tải dở không mất: tệp đã đăng ký được giữ, run sau chỉ tải phần còn lại.

### 3.3 Ingest làm gì và để lại gì

Với mỗi tệp: tải về thư mục tạm → kiểm tra (đủ biến, kích thước, ngày khớp tên, tính SHA-256) → tải lên bucket `raw` → đăng ký `raw_files` (chỉ đăng ký **sau** khi tải lên xong). Tệp hỏng thì ghi `REJECTED` + lý do và **không** lên RAW.

| Kết quả | Ở đâu |
| --- | --- |
| Tệp gốc (bất biến) | `raw/oco2/v11.3r/YYYY/MM/DD/oco2_LtCO2_YYMMDD_….nc4` (nguồn khác: `raw/<source>/<version>/...`; ERA5: `raw/era5/YYYY/MM/DD/era5_sl_YYYYMMDD.nc`) |
| Danh mục | bảng `raw_files` (khóa duy nhất `source, product, version, file_name`; có `status`, `time_start/end`, `footprint`, `checksum`) |

### 3.4 Hành vi theo tình huống

| Tình huống | Trạng thái task `ingest_*` | Asset `raw_xco2` (vệ tinh) / `raw_aux` (ERA5) |
| --- | --- | --- |
| Không có tệp mới (NASA đăng trễ ~2 tháng) | thành công | không phát (`announce_new_raw` = skipped) |
| Có tệp mới | thành công | **phát** → `dag_process_xco2` tự chạy |
| Tệp bị `REJECTED` (hỏng ở nguồn) | thành công, có cảnh báo trong log | phát nếu có tệp mới khác |
| Tệp lỗi tạm thời (mạng, ghi S3) | **retry** (tối đa 3 lần, giãn cách khoảng 2 → 4 → 8 phút); retry chỉ tải phần chưa có | chỉ phát khi cuối cùng thành công |
| Sai/thiếu xác thực (Earthdata, GOSAT-2, CDS), chưa chấp nhận EULA/license | **fail ngay, không retry** | không phát |
| Thiếu watermark mà không có `start`; `start` sau `end`; sai định dạng ngày | **fail ngay, không retry** | không phát |

Pool `nasa_earthdata` (1 slot) bảo đảm không có hai task cùng gọi NASA; `max_active_runs=1` nên run mới chờ run cũ xong (một backfill dài sẽ làm run theo lịch xếp hàng).

## 4. Xử lý dữ liệu vào các bucket (`dag_process_xco2`)

### 4.1 Tự động

Khi `raw_xco2` **hoặc** `raw_aux` được phát, DAG tự chạy (`source=all`: mọi nguồn vệ tinh rồi ERA5) với mặc định: **mọi tệp RAW chưa xử lý** (quét toàn danh mục, chỉ xử lý tệp chưa có dòng `OK` cùng `params_hash`). Vì chọn theo trạng thái chứ không theo cửa sổ ngày của sự kiện nên nó cũng tự thử lại tệp lỗi của lần trước.

### 4.2 Chạy tay

```
docker compose exec airflow-scheduler airflow dags trigger dag_process_xco2 \
    --conf '{"start":"2026-09-01","end":"2026-09-13"}'
```

| Tham số | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `source` | `all` | `all` = mọi nguồn (vệ tinh + ERA5); hoặc một nguồn (`oco2`, `gosat2`, `acos`, `oco3`, `era5`) |
| `start`, `end` | trống | Giới hạn khoảng ngày (theo ngày trong tên tệp). Trống = mọi tệp chưa xử lý |
| `force` | false | Xử lý lại cả tệp đã xong. **Bắt buộc kèm `start`** (tránh vô ý làm lại cả kho). Dùng sau khi **đổi code** xử lý, vì `params_hash` chỉ phủ tham số, không phủ code |

### 4.3 Bốn task

| Task | Việc | Ghi chú |
| --- | --- | --- |
| `process_daily` | `processing.run()` trên Dask: tải RAW về thư mục tạm của worker → cắt AOI → QC → gộp lưới 0,1° | Chỉ **driver** (task này) ghi Zarr/Parquet/`processing_runs`; worker chỉ tính. Pool `dask_jobs` |
| `aggregate_monthly` | gộp lại lưới **tháng** cho các tháng có ngày vừa xử lý xong | Lưới tháng không tự cập nhật; DAG thay bạn làm việc đó |
| `announce_new_grid` | phát Asset `processed_grid` | Skipped nếu không có lưới mới → không kích hoạt DAG sau |
| `check_errors` | làm run **failed** nếu có tệp lỗi | Không retry (lỗi tệp đã nằm trong `processing_runs`) |

Lỗi của **một tệp** (hỏng, thiếu biến, worker chết, lỗi ghi) không chặn tệp khác và không làm `process_daily` fail: tệp đó ghi dòng `ERROR`, phần còn lại vẫn được gộp tháng và phát Asset, còn `check_errors` làm run hiện **failed** để bạn thấy. Lần chạy sau tự xử lý lại đúng các tệp đó. Chỉ lỗi hạ tầng (Dask/Postgres/S3 không với tới) làm `process_daily` fail và được retry 3 lần.

### 4.4 Dữ liệu sinh ra

| Kết quả | Ở đâu | Ghi chú |
| --- | --- | --- |
| Lưới ngày | `processed/grid/xco2_daily_0p1deg.zarr` | `xco2_mean`, `xco2_std`, `n_obs`, `xco2_unc_mean`; mỗi ngày một chunk, chạy lại chỉ ghi đè đúng ngày |
| Lưới tháng | `processed/grid/xco2_monthly_0p1deg.zarr` | thêm `n_days`; tính từ lưới ngày |
| Lưới phụ trợ ERA5 | `processed/grid/aux_daily_0p1deg.zarr` | `u10/v10/t2m/blh/sp` × `_mean`, `_op` (06 UTC) và `tp_sum`; stage `aux` trong `processing_runs`; không có sounding/lưới tháng |
| Nguồn khác OCO-2 | `processed/grid/<source>/xco2_{daily,monthly}_0p1deg.zarr`, `processed/soundings/source=<source>/...` | `gosat2`, `acos`, `oco3` |
| Sounding đã lọc | `processed/soundings/source=oco2/year=YYYY/month=MM/part-YYYYMMDD.parquet` | mỗi ngày một tệp; ngày không có sounding trong AOI thì không có tệp |
| Lịch sử xử lý | bảng `processing_runs` | `raw_file_id, stage, params_hash, status (OK/ERROR), error, n_*, elapsed_s`; chỉ thêm dòng |

Lưu ý: lưới sau M4 **vẫn thưa** (quỹ đạo, mây); lấp đầy là việc của M5.

### 4.5 Đổi tham số xử lý

Tham số (AOI, độ phân giải, ngưỡng QC) nằm ở `co2.processing.params.Params`. Đổi một trường làm đổi `params_hash`, nên **mọi tệp bị coi là chưa xử lý** ở lần chạy sau (và lưới đổi độ phân giải thành store Zarr khác). DAG hiện dùng `Params()` mặc định; chưa có chỗ cấu hình trên UI (việc của mục F trong [task_checklist.md](task_checklist.md)).

## 5. Kiểm tra kết quả

**Trạng thái run:** Airflow UI → DAG → Runs / Graph (task màu hồng nhạt = skipped, đúng chủ ý khi không có dữ liệu mới), hoặc

```
docker compose exec airflow-scheduler airflow dags list-runs dag_process_xco2
docker compose exec airflow-scheduler airflow tasks states-for-dag-run dag_process_xco2 <run_id>
```

Log task nằm trong UI (tab Logs) và có cả log của `co2.*` (số tệp, `OK 2026-09-01 aoi=… qc=…`, tổng thời gian tải/đọc/tính/ghi).

**Danh mục và lịch sử xử lý (Postgres):**

```
docker compose exec postgres psql -U co2 -d co2 -c "SELECT status, count(*), min(time_start)::date, max(time_end)::date FROM raw_files GROUP BY status;"
docker compose exec postgres psql -U co2 -d co2 -c "SELECT r.file_name, p.status, p.error FROM processing_runs p JOIN raw_files r ON r.id = p.raw_file_id WHERE p.status = 'ERROR' ORDER BY p.id DESC LIMIT 10;"
# tệp RAW chưa có dòng OK (sẽ được xử lý ở lần chạy sau):
docker compose exec postgres psql -U co2 -d co2 -c "SELECT count(*) FROM raw_files r WHERE status='REGISTERED' AND NOT EXISTS (SELECT 1 FROM processing_runs p WHERE p.raw_file_id=r.id AND p.status='OK');"
```

(`-U co2` là giá trị `POSTGRES_USER` mặc định; đổi nếu bạn đặt khác.)

**Bucket và lưới (Python trên máy host, venv của repo):**

```python
from dotenv import load_dotenv; load_dotenv(".env")
from co2.storage import get_filesystem, zarr_io

fs = get_filesystem()
fs.ls("raw/oco2/v11.3r/2026/09")                 # các ngày đã có RAW
fs.ls("processed/grid")                           # hai store Zarr
ds = zarr_io.open_grid("processed/grid/xco2_monthly_0p1deg.zarr")
print(ds["n_days"].sel(time="2026-09-01").max().compute().item())   # số ngày dữ liệu lớn nhất ở một ô
ds.close()
```

**Dask:** dashboard http://127.0.0.1:8787 cho thấy worker và task đang chạy. Thêm worker: `docker compose up -d --scale dask-worker=4`. Lưu ý đã đo: pipeline bị giới hạn bởi tải RAW từ S3 chứ không phải tính toán, nên thêm worker không tăng tốc tuyến tính ([architecture.md](architecture.md) mục M4).

## 6. Kịch bản kiểm thử nhanh

1. **Chạy lại không nhân đôi:** trigger `dag_process_xco2` hai lần với cùng `start/end`. Lần 2: `process_daily` báo `bỏ qua N`, `ok 0`, `announce_new_grid` skipped.
2. **Không có tệp mới:** trigger `dag_ingest_sources` với `start/end` trên khoảng đã có đủ → `registered 0`, run thành công, `announce_new_raw` skipped.
3. **Chuỗi tự động:** backfill một ngày NASA có mà ta chưa có (vd `start=end=2026-09-30`) khi `dag_process_xco2` đã bỏ pause → sau khi `ingest` xong, `dag_process_xco2` tự xuất hiện một run.
4. **Cách ly lỗi:** làm hỏng một object RAW trong bucket (hoặc dùng test `tests/test_orchestration.py`) → run xử lý hoàn tất, tệp đó có dòng `ERROR`, `check_errors` đỏ; sửa lại và chạy lại thì chỉ tệp đó được xử lý.

## 7. Xử lý sự cố

| Triệu chứng | Nguyên nhân thường gặp | Cách xử lý |
| --- | --- | --- |
| DAG không hiện / `airflow dags list-import-errors` có lỗi | Lỗi cú pháp, hoặc `import co2` lỗi trong image | Đọc lỗi; thư mục `dags/` được mount nên sửa là có hiệu lực sau vài chục giây, không cần build lại |
| Sửa code trong `src/co2` mà không có tác dụng | Code `co2` nằm **trong image** (Airflow và Dask worker đều dùng) | `docker compose build airflow-init && docker compose up -d` (build lại và tạo lại container, gồm cả worker) |
| `ingest` fail ngay với lỗi xác thực | Thiếu/sai Earthdata trong `.env` gốc, hoặc chưa chấp nhận EULA | Sửa `.env`, `docker compose up -d airflow-scheduler` để nạp lại biến, trigger lại |
| `ingest` fail với "danh mục chưa có tệp REGISTERED" | Chưa backfill lần đầu | Trigger với `start` |
| `process_daily` fail `KeyError: DASK_SCHEDULER_ADDRESS` hoặc không nối được Dask | Biến môi trường/dịch vụ Dask không chạy | `docker compose ps`; xem log `dask-scheduler`, `dask-worker`; image Airflow và worker phải cùng bản (cùng build) |
| Run xếp hàng mãi ở `queued` | `max_active_runs=1` hoặc pool 1 slot đang bị một run dài chiếm | Chờ, hoặc đánh dấu run cũ failed/xóa trong UI; chỉ làm vậy khi chắc nó không còn chạy thật |
| Tháng có `n_days` thấp | Chưa xử lý đủ ngày, hoặc NASA chưa đăng | Kiểm tra truy vấn "tệp chưa có dòng OK" ở mục 5; lưới tháng sẽ tự cập nhật khi các ngày còn lại xử lý xong |
| Trigger với `force=true` bị fail | Thiếu `start` (cố ý) | Thêm `start` (và nên thêm `end`) |

## 8. Giới hạn hiện tại

- Chưa có cảnh báo email/Telegram khi DAG lỗi (chỉ log + UI); xem mục "Hoàn thiện" trong [task_checklist.md](task_checklist.md).
- Airflow dev **không đăng nhập** (cổng chỉ bind `127.0.0.1`); phải đổi sang tài khoản + JWT trước khi mở ra ngoài hoặc cho M6 gọi REST.
- Chưa có khóa chống hai `run()` ghi cùng lúc ở tầng ứng dụng; hiện dựa vào `max_active_runs=1` + pool `dask_jobs`.
- Nếu NASA phát hành lại cùng một ngày dưới tên tệp mới, `raw_files` có hai tệp cho ngày đó; xử lý chọn tệp có tên lớn nhất (mốc xử lý mới nhất).
- Dữ liệu trạm chưa nằm trong DAG. Lịch hằng ngày chỉ chạy `source=oco2`; nguồn khác cần chạy tay hoặc thêm lịch riêng.
- Hai task `announce_new_*` đọc XCom của ba task ingest bằng `xcom_pull`; đổi `dag_id` làm DAG cũ `dag_ingest_oco2` biến mất khỏi danh sách (mất lịch sử run cũ trên Airflow UI).
