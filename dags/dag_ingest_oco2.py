"""dag_ingest_oco2 - thu nhận OCO-2 Lite từ NASA vào RAW (M1), hằng ngày.

DAG mỏng: toàn bộ logic nằm ở `co2.orchestration.ingest_step` -> `co2.ingestion.run_ingest`.

- Chạy theo lịch: **tăng dần** từ watermark (`max(time_end)` của `raw_files`) lùi `lookback_days`.
- Chạy tay có `start`: **backfill** `[start, end]` (cùng đường code, bỏ qua tệp đã có).
- Không có tệp mới (NASA đăng trễ ~2 tháng): run **thành công**, không phát Asset.
- Có tệp mới: phát Asset `raw_xco2` -> kích hoạt `dag_process_xco2`.
- Sai xác thực / thiếu watermark: fail ngay, không retry. Lỗi mạng: retry 3 lần, giãn cách tăng dần.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from airflow.sdk import DAG, Param, get_current_context, task
from airflow.sdk.exceptions import AirflowFailException, AirflowSkipException
from co2_assets import RAW_XCO2

from co2 import orchestration

# Pool `nasa_earthdata` (1 slot) tạo trong deploy/airflow/init.sh: không bao giờ có hai
# tác vụ cùng mở kết nối tới NASA (nguồn chậm ~0,2 MB/s, dễ bị giới hạn).
NASA_POOL = "nasa_earthdata"

with DAG(
    dag_id="dag_ingest_oco2",
    description="Thu nhận OCO-2 Lite (NASA GES DISC) vào RAW + danh mục raw_files",
    doc_md=__doc__,
    schedule="@daily",
    start_date=datetime(2026, 12, 1, tzinfo=UTC),
    catchup=False,  # chế độ tăng dần không dựa vào ngày logic nên không cần bù
    max_active_runs=1,
    default_args={
        "retries": 3,
        "retry_delay": timedelta(minutes=2),
        "retry_exponential_backoff": True,
        "max_retry_delay": timedelta(minutes=30),
    },
    params={
        "start": Param(
            None,
            type=["null", "string"],
            description="YYYY-MM-DD. Để trống = tăng dần từ watermark; có giá trị = backfill",
        ),
        "end": Param(
            None, type=["null", "string"], description="YYYY-MM-DD. Để trống = hôm nay (UTC)"
        ),
        "lookback_days": Param(
            7, type="integer", minimum=0, description="(tăng dần) lùi bao nhiêu ngày so với watermark"
        ),
        "retry_rejected": Param(False, type="boolean", description="tải lại cả tệp từng REJECTED"),
    },
    tags=["co2", "m1", "ingest"],
) as dag:

    @task(pool=NASA_POOL, execution_timeout=timedelta(hours=12))
    def ingest() -> dict:
        p = get_current_context()["params"]
        try:
            return orchestration.ingest_step(
                start=p["start"],
                end=p["end"],
                lookback_days=p["lookback_days"],
                retry_rejected=p["retry_rejected"],
            )
        except orchestration.FatalError as e:
            raise AirflowFailException(str(e)) from e

    @task(outlets=[RAW_XCO2])
    def announce_new_raw(summary: dict) -> None:
        """Phát Asset `raw_xco2` chỉ khi thật sự có tệp mới (task bị skip thì không phát)."""
        if not summary["registered"]:
            raise AirflowSkipException("không có tệp mới: không phát Asset raw_xco2")

    announce_new_raw(ingest())
