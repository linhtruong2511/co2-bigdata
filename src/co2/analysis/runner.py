"""Tiến trình con chạy một tác vụ xử lý: python -m co2.analysis.runner <job_id>"""

import sys
import time
import traceback
from datetime import UTC, datetime

from .jobs import JobContext, read_job, update_job


def _dispatch(job_type: str):
    # Import trong hàm: mỗi tác vụ kéo thư viện nặng riêng (scikit-learn, PyTorch…).
    if job_type == "imputation_benchmark":
        from .imputation import run_benchmark

        return run_benchmark
    if job_type == "imputation_run":
        from .imputation import run_impute

        return run_impute
    if job_type == "co_model_train":
        from .conversion import train_co_model

        return train_co_model
    if job_type == "co_to_co2":
        from .conversion import co_to_co2

        return co_to_co2
    if job_type == "xco2_model_train":
        from .conversion import train_xco2_model

        return train_xco2_model
    if job_type == "xco2_to_co2":
        from .conversion import xco2_to_co2

        return xco2_to_co2
    if job_type == "co2_map":
        from .mapping import run_map

        return run_map
    raise ValueError(f"Loại tác vụ không hỗ trợ: {job_type}")


def main(job_id: str) -> int:
    job = read_job(job_id)
    if not job:
        print(f"Không tìm thấy tác vụ {job_id}")
        return 1
    ctx = JobContext(job_id)
    t0 = time.time()
    update_job(
        job_id,
        status="running",
        started_at=datetime.now(UTC).isoformat(),
        message="Đang xử lý",
        progress=1,
    )
    ctx.log(f"Bắt đầu tác vụ {job['type_label']} ({job_id})")
    ctx.log(f"Tham số: {job['params']}")
    try:
        result = _dispatch(job["type"])(ctx, job["params"] or {})
        update_job(
            job_id,
            status="completed",
            progress=100,
            message="Hoàn tất",
            result=result,
            finished_at=datetime.now(UTC).isoformat(),
            duration_s=round(time.time() - t0, 1),
        )
        ctx.log(f"Hoàn tất sau {time.time() - t0:.1f} giây")
        return 0
    except Exception as e:  # noqa: BLE001 – điểm vào của tiến trình con: mọi lỗi phải ghi vào job.json
        traceback.print_exc()
        update_job(
            job_id,
            status="failed",
            message="Lỗi",
            error=f"{type(e).__name__}: {e}",
            finished_at=datetime.now(UTC).isoformat(),
            duration_s=round(time.time() - t0, 1),
        )
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
