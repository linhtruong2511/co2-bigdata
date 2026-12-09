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
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from co2 import domain, run_params
from co2.api.airflow import AirflowClient, AirflowNotFound
from co2.api.deps import get_airflow

# Hai DAG của nền tảng (thứ tự = thứ tự hiển thị: thu nhận trước, xử lý sau).
INGEST_DAG = "dag_ingest_sources"
PROCESS_DAG = "dag_process_xco2"
PIPELINE_DAGS: tuple[str, ...] = (INGEST_DAG, PROCESS_DAG)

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


class TaskOut(BaseModel):
    """Một task của run. `state` có thể là null khi task chưa được lập lịch."""

    task_id: str
    state: str | None
    map_index: int  # -1 nếu không phải task ánh xạ
    try_number: int  # lần thử hiện tại (retry làm số này tăng)
    max_tries: int
    start_date: datetime | None
    end_date: datetime | None
    duration_s: float | None


class RunDetailOut(RunOut):
    tasks: list[TaskOut]


class RunsPage(BaseModel):
    runs: list[RunOut]  # mới nhất trước
    total: int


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


def task_out(raw: dict[str, Any]) -> TaskOut:
    return TaskOut(
        task_id=raw["task_id"],
        state=raw.get("state"),
        map_index=raw.get("map_index", -1),
        try_number=raw.get("try_number") or 0,
        max_tries=raw.get("max_tries") or 0,
        start_date=raw.get("start_date"),
        end_date=raw.get("end_date"),
        duration_s=raw.get("duration"),
    )


def require_pipeline(dag_id: str) -> str:
    """Chỉ DAG trong whitelist; DAG khác (kể cả có thật trong Airflow) coi như không tồn tại."""
    if dag_id not in PIPELINE_DAGS:
        raise HTTPException(404, f"Không có pipeline {dag_id!r}")
    return dag_id


PipelineId = Annotated[str, Depends(require_pipeline)]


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


# `dag_id` là tham số đường dẫn nên `require_pipeline` nhận nó trực tiếp (FastAPI gắn theo tên).
@router.get("/{dag_id}/runs", response_model=RunsPage, summary="Lịch sử run của một pipeline")
async def list_runs(
    dag_id: PipelineId,
    airflow: AirflowDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RunsPage:
    data = await airflow.list_runs(dag_id, limit=limit, offset=offset)
    return RunsPage(
        runs=[run_out(r) for r in data.get("dag_runs") or []],
        total=data.get("total_entries") or 0,
    )


@router.get(
    "/{dag_id}/runs/{run_id}", response_model=RunDetailOut, summary="Chi tiết một run kèm task"
)
async def get_run(dag_id: PipelineId, run_id: str, airflow: AirflowDep) -> RunDetailOut:
    """Run + trạng thái từng task. Run không tồn tại → 404 (Airflow trả 404, `AirflowNotFound`)."""
    run = run_out(await airflow.get_run(dag_id, run_id))
    tasks = (await airflow.list_task_instances(dag_id, run_id)).get("task_instances") or []
    return RunDetailOut(**run.model_dump(), tasks=[task_out(t) for t in tasks])


class PausePatch(BaseModel):
    is_paused: bool


@router.patch("/{dag_id}", response_model=PipelineOut, summary="Bật/tắt (pause) một pipeline")
async def set_paused(dag_id: PipelineId, body: PausePatch, airflow: AirflowDep) -> PipelineOut:
    """Airflow mặc định tạo DAG ở trạng thái paused; `is_paused=false` để cho chạy theo
    lịch/Asset. Trả lại trạng thái mới của DAG (kèm run gần nhất)."""
    await airflow.set_paused(dag_id, body.is_paused)
    return await _load(airflow, dag_id)


class RunRequest(BaseModel):
    """Tham số kích hoạt run. Mọi trường tùy chọn: **trường không gửi thì không đưa vào `conf`**, để
    giá trị mặc định của `Param` trong DAG có hiệu lực. Mỗi DAG chỉ nhận một phần
    (`RUN_PARAMS`); gửi trường của DAG kia → 422. Kiểu chặt (`7` chứ không phải `"7"`)."""

    model_config = ConfigDict(extra="forbid")

    source: str | None = Field(
        None,
        description=(
            f"nguồn: thu nhận nhận một trong {sorted(domain.SOURCES)}; "
            f"xử lý nhận thêm {run_params.PROCESS_ALL!r} (mặc định)"
        ),
    )
    start: str | None = Field(None, description="YYYY-MM-DD")
    end: str | None = Field(None, description="YYYY-MM-DD")
    lookback_days: Annotated[int, Field(strict=True)] | None = Field(
        None, description=f"chỉ thu nhận: 0..{run_params.MAX_LOOKBACK_DAYS}"
    )
    retry_rejected: Annotated[bool, Field(strict=True)] | None = Field(
        None, description="chỉ thu nhận: tải lại cả tệp từng REJECTED"
    )
    force: Annotated[bool, Field(strict=True)] | None = Field(
        None, description="chỉ xử lý: xử lý lại cả tệp đã xong (bắt buộc kèm start)"
    )


#: Tham số mỗi DAG nhận (khớp `params` trong `dags/`).
RUN_PARAMS: dict[str, frozenset[str]] = {
    INGEST_DAG: frozenset({"source", "start", "end", "lookback_days", "retry_rejected"}),
    PROCESS_DAG: frozenset({"source", "start", "end", "force"}),
}


def build_conf(dag_id: str, body: RunRequest) -> dict[str, Any]:
    """Kiểm tham số bằng **đúng luật của DAG** (`co2.run_params`) và dựng `conf` gửi Airflow.
    Sai → `HTTPException(422)`."""
    sent = body.model_fields_set
    unknown = sorted(sent - RUN_PARAMS[dag_id])
    if unknown:
        allowed = ", ".join(sorted(RUN_PARAMS[dag_id]))
        raise HTTPException(
            422, f"{dag_id} không nhận tham số {', '.join(unknown)} (chỉ nhận: {allowed})"
        )
    try:
        if dag_id == INGEST_DAG:
            source = run_params.check_ingest_source(body.source)
            s, e = run_params.check_ingest_window(body.start, body.end)
            lookback = (
                run_params.check_lookback_days(body.lookback_days)
                if body.lookback_days is not None
                else None
            )
            values = {
                "source": source,
                "start": s,
                "end": e,
                "lookback_days": lookback,
                "retry_rejected": body.retry_rejected,
            }
        else:
            force = bool(body.force)
            source = run_params.check_process_source(body.source)
            run_params.resolve_process_window(body.start, body.end, force=force)
            values = {
                "source": source,
                "start": run_params.parse_day(body.start, "start"),
                "end": run_params.parse_day(body.end, "end"),
                "force": body.force,
            }
    except run_params.ParamError as exc:
        raise HTTPException(422, str(exc)) from None
    return {
        k: (v.isoformat() if isinstance(v, date) else v)
        for k, v in values.items()
        if k in sent and v is not None
    }


@router.post(
    "/{dag_id}/runs", response_model=RunOut, status_code=202, summary="Kích hoạt một run thủ công"
)
async def trigger_run(dag_id: PipelineId, body: RunRequest, airflow: AirflowDep) -> RunOut:
    """Xếp một run vào hàng đợi Airflow. **202**: run mới ở trạng thái `queued`, chưa chạy xong
    (Airflow tự trả 200; xem `docs/session.md`). Tham số sai → 422 và **không** gọi Airflow; DAG
    đang paused thì run vẫn xếp hàng nhưng không chạy cho đến khi bỏ pause (U2.12)."""
    conf = build_conf(dag_id, body)
    return run_out(await airflow.trigger_run(dag_id, conf))
