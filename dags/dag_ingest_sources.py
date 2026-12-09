"""dag_ingest_sources - thu nhận một nguồn dữ liệu vào RAW (M1): OCO-2, GOSAT-2, ACOS, OCO-3 hoặc ERA5.

DAG mỏng: toàn bộ logic nằm ở `co2.orchestration.ingest_step` -> `co2.ingestion.run_ingest`.
Tham số `source` chọn nguồn (mặc định `oco2`, nên lịch hằng ngày cũ giữ nguyên hành vi);
nguồn khác chạy tay (hoặc đổi `schedule` sau).

- Chạy theo lịch: **tăng dần** từ watermark của nguồn (`max(time_end)` của `raw_files`) lùi `lookback_days`.
- Chạy tay có `start`: **backfill** `[start, end]` (cùng đường code, bỏ qua tệp đã có).
- Không có tệp mới (NASA đăng trễ ~2 tháng, ERA5 trễ ~6 ngày): run **thành công**, không phát Asset.
- Có tệp mới: nguồn vệ tinh phát Asset `raw_xco2`, ERA5 phát `raw_aux` -> kích hoạt `dag_process_xco2`.
- Sai xác thực / thiếu watermark: fail ngay, không retry. Lỗi mạng: retry 3 lần, giãn cách tăng dần.

Mỗi nhà cung cấp một **pool 1 slot** (tạo trong deploy/airflow/init.sh) để không bao giờ có hai tác vụ cùng
mở kết nối tới một máy chủ: `nasa_earthdata` (oco2/acos/oco3), `nies_gosat2`, `cds_era5`. Pool là thuộc tính
tĩnh của task nên có ba task `ingest_*` song song, mỗi task chỉ chạy khi `source` thuộc nhóm của nó (còn lại skip).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from airflow.sdk import DAG, Param, get_current_context, task
from airflow.sdk.exceptions import AirflowFailException, AirflowSkipException
from co2_assets import RAW_AUX, RAW_XCO2

from co2 import domain, orchestration

#: Nhà cung cấp -> (pool, các nguồn của nhà cung cấp đó). Khóa là hậu tố của `task_id` (`ingest_<khóa>`).
PROVIDERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "nasa": ("nasa_earthdata", ("oco2", "acos", "oco3")),
    "gosat2": ("nies_gosat2", ("gosat2",)),
    "era5": ("cds_era5", ("era5",)),
}
# Mọi nguồn đã đăng ký phải có một nhà cung cấp (thêm nguồn mới mà quên DAG sẽ lộ ngay lúc nạp DAG)
assert {s for _, srcs in PROVIDERS.values() for s in srcs} == set(domain.SOURCES), PROVIDERS

with DAG(
    dag_id="dag_ingest_sources",
    description="Thu nhận một nguồn (OCO-2/GOSAT-2/ACOS/OCO-3/ERA5) vào RAW + danh mục raw_files",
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
        "source": Param(
            "oco2",
            type="string",
            enum=list(domain.SOURCES),
            description="nguồn cần thu nhận (lịch tự động luôn dùng oco2)",
        ),
        "start": Param(
            None,
            type=["null", "string"],
            description="YYYY-MM-DD. Để trống = tăng dần từ watermark; có giá trị = backfill",
        ),
        "end": Param(
            None, type=["null", "string"], description="YYYY-MM-DD. Để trống = hôm nay (UTC)"
        ),
        "lookback_days": Param(
            7,
            type="integer",
            minimum=0,
            description="(tăng dần) lùi bao nhiêu ngày so với watermark",
        ),
        "retry_rejected": Param(False, type="boolean", description="tải lại cả tệp từng REJECTED"),
    },
    tags=["co2", "m1", "ingest"],
) as dag:

    def _make_ingest(key: str, pool: str, sources: tuple[str, ...]):
        @task(task_id=f"ingest_{key}", pool=pool, execution_timeout=timedelta(hours=12))
        def ingest() -> dict:
            p = get_current_context()["params"]
            source = p["source"] or domain.OCO2_SOURCE
            if source not in sources:
                raise AirflowSkipException(f"source={source}: không thuộc nhóm {key}")
            try:
                return orchestration.ingest_step(
                    source=source,
                    start=p["start"],
                    end=p["end"],
                    lookback_days=p["lookback_days"],
                    retry_rejected=p["retry_rejected"],
                )
            except orchestration.FatalError as e:
                raise AirflowFailException(str(e)) from e

        return ingest()

    ingests = [_make_ingest(k, pool, srcs) for k, (pool, srcs) in PROVIDERS.items()]

    def _registered(kind: str) -> int:
        """Số tệp mới đăng ký của nguồn loại `kind` (sounding|aux) trong run này (task skip -> None)."""
        ti = get_current_context()["ti"]
        total = 0
        for key in PROVIDERS:
            summary = ti.xcom_pull(task_ids=f"ingest_{key}")
            if summary and domain.SOURCES[summary["source"]].kind == kind:
                total += summary["registered"]
        return total

    # Hai task phát Asset riêng (outlets là thuộc tính tĩnh): vệ tinh -> raw_xco2, ERA5 -> raw_aux.
    # `none_failed_min_one_success`: hai trong ba task ingest luôn bị skip, nhưng không được chặn task này.
    @task(outlets=[RAW_XCO2], trigger_rule="none_failed_min_one_success")
    def announce_new_raw() -> None:
        """Phát Asset `raw_xco2` chỉ khi thật sự có tệp vệ tinh mới (task bị skip thì không phát)."""
        if not _registered("sounding"):
            raise AirflowSkipException("không có tệp vệ tinh mới: không phát Asset raw_xco2")

    @task(outlets=[RAW_AUX], trigger_rule="none_failed_min_one_success")
    def announce_new_aux() -> None:
        """Phát Asset `raw_aux` chỉ khi thật sự có tệp ERA5 mới."""
        if not _registered("aux"):
            raise AirflowSkipException("không có tệp ERA5 mới: không phát Asset raw_aux")

    ingests >> announce_new_raw()
    ingests >> announce_new_aux()
