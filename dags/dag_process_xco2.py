"""dag_process_xco2 - xử lý RAW thành lưới ngày/tháng (M4) trên Dask, kích hoạt bởi Asset `raw_xco2` hoặc `raw_aux`.

DAG mỏng: logic nằm ở `co2.orchestration` -> `co2.processing.run()` / `run_monthly()`.

    process_daily --> aggregate_monthly --> announce_new_grid   (phát Asset `processed_grid`)
         |
         +----------> check_errors                              (fail run nếu có tệp lỗi)

- `process_daily` chỉ xử lý tệp **chưa** có dòng OK cùng `params_hash` (idempotent). Lỗi một tệp
  không chặn tệp khác và **không** làm task fail; lần chạy sau tự thử lại đúng tệp đó.
- `process_daily` xử lý lần lượt từng nguồn vệ tinh (OCO-2, GOSAT-2, ACOS, OCO-3; mỗi nguồn một lưới Zarr
  riêng) rồi ERA5 (lưới phụ trợ `grid_aux`, không có lưới tháng). Tham số `source` chọn `all` (mặc định),
  một nguồn, hoặc `era5`.
- `aggregate_monthly` gộp lại lưới tháng cho **các tháng (của từng nguồn) có ngày vừa xử lý**
  (lưới tháng không tự cập nhật theo lưới ngày).
- `check_errors` làm run **failed** (nhìn thấy trên UI) nếu có tệp lỗi (RAW đã mất khỏi S3 chỉ cảnh báo trong log, không tính là lỗi), nhưng phần đã xử lý
  được vẫn gộp tháng và phát Asset.
- Không có gì để xử lý: run thành công, không phát Asset.
- `max_active_runs=1` + pool `dask_jobs`: chưa có khóa chống hai `run()` ghi đồng thời.

Chạy tay: tham số `start`/`end` giới hạn khoảng ngày; `force=true` (bắt buộc kèm `start`) xử lý
lại cả tệp đã xong (dùng sau khi đổi code, vì `params_hash` không phủ thay đổi code).
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta

from airflow.sdk import DAG, Param, get_current_context, task
from airflow.sdk.exceptions import AirflowFailException, AirflowSkipException
from co2_assets import PROCESSED_GRID, RAW_AUX, RAW_XCO2

from co2 import domain, orchestration

log = logging.getLogger(__name__)

# Pool `dask_jobs` (1 slot): chỉ một tác vụ gửi việc sang Dask một lúc.
DASK_POOL = "dask_jobs"

with DAG(
    dag_id="dag_process_xco2",
    description="QC -> cắt AOI -> lưới ngày (Dask) -> lưới tháng, từ RAW vệ tinh (OCO-2, GOSAT-2, ACOS, OCO-3) và ERA5",
    doc_md=__doc__,
    schedule=(RAW_XCO2 | RAW_AUX),  # một trong hai Asset là đủ kích hoạt
    start_date=datetime(2026, 12, 1, tzinfo=UTC),
    catchup=False,
    max_active_runs=1,
    default_args={
        "retries": 3,
        "retry_delay": timedelta(minutes=1),
        "retry_exponential_backoff": True,
        "max_retry_delay": timedelta(minutes=15),
    },
    params={
        "source": Param(
            "all",
            type="string",
            enum=["all", *domain.SOURCES],
            description="all = mọi nguồn (vệ tinh + ERA5); hoặc một nguồn cụ thể",
        ),
        "start": Param(
            None,
            type=["null", "string"],
            description="YYYY-MM-DD. Để trống = mọi tệp RAW chưa xử lý (nên dùng khi chạy tự động)",
        ),
        "end": Param(
            None, type=["null", "string"], description="YYYY-MM-DD. Để trống = hôm nay (UTC)"
        ),
        "force": Param(False, type="boolean", description="xử lý lại cả tệp đã xong (cần start)"),
    },
    tags=["co2", "m4", "process"],
) as dag:

    @task(pool=DASK_POOL, execution_timeout=timedelta(hours=6))
    def process_daily() -> dict:
        p = get_current_context()["params"]
        try:
            return orchestration.process_step(
                source=p["source"],
                start=p["start"],
                end=p["end"],
                force=p["force"],
                # KeyError nếu thiếu biến: lỗi cấu hình phải lộ ra, không lặng lẽ chạy tuần tự
                dask_address=os.environ["DASK_SCHEDULER_ADDRESS"],
            )
        except orchestration.FatalError as e:
            raise AirflowFailException(str(e)) from e

    @task
    def aggregate_monthly(summary: dict) -> dict:
        # `ok_days_by_source` (mọi nguồn vệ tinh; ERA5 bị bỏ qua); XCom cũ chỉ có `ok_days` (chỉ OCO-2)
        return orchestration.monthly_step(summary.get("ok_days_by_source", summary["ok_days"]))

    @task(outlets=[PROCESSED_GRID])
    def announce_new_grid(monthly: dict) -> None:
        if not monthly["written"]:
            raise AirflowSkipException("không có lưới mới: không phát Asset processed_grid")

    @task(retries=0)
    def check_errors(summary: dict) -> None:
        # RAW đã mất khỏi S3: chỉ cảnh báo trong log task, không làm run failed
        missing = summary.get("missing", [])
        if missing:
            log.warning(
                "%d tệp RAW có trong danh mục nhưng không còn trên S3 (bỏ qua): %s%s",
                len(missing),
                ", ".join(missing[:5]),
                " …" if len(missing) > 5 else "",
            )
        if summary["errors"]:
            first = "; ".join(f"{n}: {why}" for n, why in summary["errors"][:3])
            raise AirflowFailException(
                f"{len(summary['errors'])}/{summary['n_files']} tệp lỗi (sẽ tự thử lại ở lần "
                f"chạy sau): {first}"
            )

    daily = process_daily()
    announce_new_grid(aggregate_monthly(daily))
    check_errors(daily)
