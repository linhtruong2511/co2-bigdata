"""Điều khiển pipeline qua Airflow REST (`/admin/pipelines`, U2.9–U2.12).

Trình duyệt không gọi thẳng Airflow: mọi thứ đi qua đây, bằng tài khoản dịch vụ của API
(`co2.api.airflow.AirflowClient`). Chỉ các DAG trong `PIPELINE_DAGS` được liệt kê hoặc điều khiển
(whitelist): Airflow có thể chứa DAG khác (ví dụ của người dùng khác) mà trang quản trị này không
nên chạm vào.

Tên trường của Airflow đã kiểm trên Airflow 3.3.2 thật (xem `docs/session.md`); ở đây chỉ giữ phần
giao diện cần, đặt tên của ta (`run_id`, `schedule`...) để FE không phụ thuộc cách đặt tên của Airflow.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from co2.api.airflow import AirflowClient, AirflowNotFound
from co2.api.deps import get_airflow

# Hai DAG của nền tảng (thứ tự = thứ tự hiển thị: thu nhận trước, xử lý sau).
PIPELINE_DAGS: tuple[str, ...] = ("dag_ingest_oco2", "dag_process_xco2")

router = APIRouter(prefix="/admin/pipelines", tags=["admin"])

AirflowDep = Annotated[AirflowClient, Depends(get_airflow)]


class RunOut(BaseModel):
    """Một run của DAG. `state`: queued | running | success | failed."""

    run_id: str
    state: str
    run_type: str  # manual | scheduled | asset_triggered | backfill...
    logical_date: datetime | None
    queued_at: datetime | None
    start_date: datetime | None
    end_date: datetime | None
    triggered_by: str | None  # người/nguồn kích hoạt (Airflow: triggering_user_name)
    conf: dict[str, Any]  # tham số truyền lúc kích hoạt (start, end, force...)


class PipelineOut(BaseModel):
    dag_id: str
    # False: Airflow chưa nạp DAG (dag-processor chưa quét xong, hoặc tệp DAG lỗi). Các trường
    # còn lại khi đó là giá trị rỗng.
    found: bool
    description: str | None = None
    is_paused: bool | None = None
    schedule: str | None = None  # "0 0 * * *" hoặc "Asset" (chạy khi có Asset mới)
    schedule_description: str | None = None
    next_run_after: datetime | None = None
    has_import_errors: bool = False
    tags: list[str] = []
    latest_run: RunOut | None = None


def run_out(raw: dict[str, Any]) -> RunOut:
    """Đổi một `DagRunResponse` của Airflow sang `RunOut` (`.get`: Airflow có thể thêm/bớt trường)."""
    return RunOut(
        run_id=raw["dag_run_id"],
        state=raw.get("state") or "unknown",
        run_type=raw.get("run_type") or "unknown",
        logical_date=raw.get("logical_date"),
        queued_at=raw.get("queued_at"),
        start_date=raw.get("start_date"),
        end_date=raw.get("end_date"),
        triggered_by=raw.get("triggering_user_name"),
        conf=raw.get("conf") or {},
    )


def pipeline_out(dag: dict[str, Any], latest: dict[str, Any] | None) -> PipelineOut:
    return PipelineOut(
        dag_id=dag["dag_id"],
        found=True,
        description=dag.get("description"),
        is_paused=dag.get("is_paused"),
        schedule=dag.get("timetable_summary"),
        schedule_description=dag.get("timetable_description"),
        next_run_after=dag.get("next_dagrun_run_after"),
        has_import_errors=bool(dag.get("has_import_errors")),
        tags=[t["name"] for t in dag.get("tags") or []],
        latest_run=run_out(latest) if latest else None,
    )


async def _load(airflow: AirflowClient, dag_id: str) -> PipelineOut:
    try:
        dag = await airflow.get_dag(dag_id)
    except AirflowNotFound:
        return PipelineOut(dag_id=dag_id, found=False)
    runs = (await airflow.list_runs(dag_id, limit=1)).get("dag_runs") or []
    return pipeline_out(dag, runs[0] if runs else None)


@router.get("", response_model=list[PipelineOut], summary="Các pipeline và run gần nhất")
async def list_pipelines(airflow: AirflowDep) -> list[PipelineOut]:
    """Mỗi DAG trong whitelist một mục, theo thứ tự cố định. DAG Airflow chưa nạp vẫn có mặt
    (`found=false`) để giao diện báo "chưa sẵn sàng" thay vì lặng lẽ thiếu. Airflow không dùng
    được → 503 cho cả danh sách (không trả danh sách nửa vời)."""
    return list(await asyncio.gather(*(_load(airflow, d) for d in PIPELINE_DAGS)))
