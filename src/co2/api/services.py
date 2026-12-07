"""`GET /admin/services`: trạng thái các dịch vụ nền tảng (U2.13), thay cho số đo `psutil` của `co2_app` cũ
(số đo trong container API không nói gì về cả hệ thống).

Bốn dịch vụ, hỏi **song song**, mỗi phép có timeout riêng (`API_HEALTH_TIMEOUT_S`), không bao giờ ném lỗi ra ngoài:

- ``postgres`` / ``s3``  dùng lại phép kiểm của `/health` (công khai) nhưng ở đây kèm độ trễ;
- ``airflow``  `GET /api/v2/monitor/health`: metadatabase, scheduler, dag-processor phải khỏe (triggerer chỉ
  hiển thị vì không DAG nào dùng toán tử deferrable);
- ``dask``     dashboard của scheduler `GET /json/counts.json` (đã kiểm trên Dask 2026.11.0): cần ít nhất một worker.

Trạng thái: ``ok`` | ``degraded`` (chạy nhưng thiếu thành phần cần) | ``down`` | ``unconfigured``. Khác `/health`,
endpoint này cần đăng nhập nên được phép nêu thêm chi tiết (số worker, nhịp scheduler), nhưng vẫn không lộ địa chỉ nội bộ.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal

import anyio
import httpx
from fastapi import APIRouter, Request
from pydantic import BaseModel

from co2.api import health as health_mod
from co2.api.airflow import AirflowError
from co2.api.deps import get_airflow

log = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])

Status = Literal["ok", "degraded", "down", "unconfigured"]


class ServiceOut(BaseModel):
    name: str
    status: Status
    detail: str = ""
    latency_ms: int | None = None
    info: dict[str, Any] = {}


Probe = Callable[[], Awaitable[tuple[Status, str, dict[str, Any]]]]


async def _timed(name: str, timeout_s: float, probe: Probe) -> ServiceOut:
    """Chạy `probe` với timeout; mọi lỗi thành `down` (chỉ nêu tên loại lỗi, chi tiết ở log)."""
    t0 = time.perf_counter()
    try:
        with anyio.fail_after(timeout_s):
            status, detail, info = await probe()
    except TimeoutError:
        log.warning("services: %s quá %.1fs", name, timeout_s)
        return ServiceOut(name=name, status="down", detail="timeout")
    except AirflowError as exc:
        return ServiceOut(
            name=name, status="down", detail=str(exc)
        )  # thông báo đã được làm sạch ở airflow.py
    except Exception as exc:
        log.warning("services: %s lỗi", name, exc_info=True)
        return ServiceOut(name=name, status="down", detail=type(exc).__name__)
    return ServiceOut(
        name=name,
        status=status,
        detail=detail,
        latency_ms=round((time.perf_counter() - t0) * 1000),
        info=info,
    )


def airflow_status(health: dict[str, Any]) -> tuple[Status, str, dict[str, Any]]:
    """Từ phản hồi `monitor/health`: cần metadatabase, scheduler và dag-processor `healthy`."""

    def st(key: str) -> str | None:
        return (health.get(key) or {}).get("status")

    required = {k: st(k) for k in ("metadatabase", "scheduler", "dag_processor")}
    bad = sorted(k for k, v in required.items() if v != "healthy")
    info = {
        **{k: v for k, v in required.items()},
        "triggerer": st("triggerer"),  # null = không chạy; không bắt buộc
        "scheduler_heartbeat": (health.get("scheduler") or {}).get("latest_scheduler_heartbeat"),
    }
    if bad:
        return "degraded", f"không khỏe: {', '.join(bad)}", info
    return "ok", "scheduler, dag-processor, metadatabase khỏe", info


async def check_dask(
    url: str, *, timeout_s: float, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[Status, str, dict[str, Any]]:
    """Hỏi dashboard của Dask scheduler. Scheduler sống nhưng không có worker → `degraded`."""
    async with httpx.AsyncClient(base_url=url, timeout=timeout_s, transport=transport) as http:
        try:
            response = await http.get("/json/counts.json")
        except httpx.HTTPError as exc:
            log.warning("services: dask không truy cập được: %s", type(exc).__name__)
            return "down", "Không kết nối được dashboard của Dask scheduler", {}
    if response.status_code != 200:
        return "down", f"Dask dashboard trả HTTP {response.status_code}", {}
    counts = response.json()
    info = {
        k: counts.get(k)
        for k in ("workers", "cores", "processing", "waiting", "erred", "memory", "clients")
    }
    if not counts.get("workers"):
        return (
            "degraded",
            "scheduler sống nhưng chưa có worker (run xử lý sẽ không tiến triển)",
            info,
        )
    return "ok", f"{counts['workers']} worker, {counts.get('cores', '?')} lõi", info


@router.get("/services", response_model=list[ServiceOut], summary="Trạng thái các dịch vụ nền tảng")
async def get_services(request: Request) -> list[ServiceOut]:
    app = request.app
    settings = app.state.settings
    t = settings.health_timeout_s

    async def postgres() -> tuple[Status, str, dict[str, Any]]:
        return "ok", await health_mod._postgres_probe(request), {}

    async def s3() -> tuple[Status, str, dict[str, Any]]:
        return "ok", await health_mod._s3_probe(), {}

    async def airflow() -> tuple[Status, str, dict[str, Any]]:
        return airflow_status(await (await get_airflow(request)).health())

    async def dask() -> tuple[Status, str, dict[str, Any]]:
        return await check_dask(settings.dask_dashboard_url, timeout_s=t)

    results: dict[str, ServiceOut] = {}

    async def run(name: str, probe: Probe, configured: bool = True) -> None:
        results[name] = (
            await _timed(name, t, probe)
            if configured
            else ServiceOut(name=name, status="unconfigured", detail="chưa cấu hình")
        )

    async with anyio.create_task_group() as tg:
        tg.start_soon(run, "postgres", postgres)
        tg.start_soon(run, "s3", s3)
        tg.start_soon(run, "airflow", airflow, bool(settings.airflow_url or app.state.airflow))
        tg.start_soon(run, "dask", dask, bool(settings.dask_dashboard_url))
    return [results[n] for n in ("postgres", "s3", "airflow", "dask")]
