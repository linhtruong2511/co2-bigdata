"""`GET /api/v1/health`: công khai (không cần đăng nhập), dùng cho healthcheck Docker.

Luôn trả 200 kể cả khi một phụ thuộc hỏng: trạng thái từng phần nằm trong thân phản hồi, để
healthcheck của container (chỉ API sống) tách khỏi giám sát phụ thuộc (đọc `status`/`checks`).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from typing import Literal

import anyio
from anyio import to_thread
from fastapi import APIRouter, Request
from pydantic import BaseModel

from co2 import __version__
from co2.api.db import check_postgres
from co2.storage.s3 import check_s3

log = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


class Check(BaseModel):
    status: Literal["ok", "error"]
    detail: str = ""


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    checks: dict[str, Check]


async def _run_check(name: str, timeout_s: float, probe: Awaitable[str]) -> Check:
    """Chạy một phép kiểm tra, không bao giờ ném lỗi ra ngoài.

    Thân phản hồi là công khai nên chỉ trả *tên* loại lỗi; chi tiết đầy đủ nằm ở log.
    """
    try:
        with anyio.fail_after(timeout_s):
            return Check(status="ok", detail=await probe)
    except TimeoutError:
        log.warning("health: %s quá %.1fs", name, timeout_s)
        return Check(status="error", detail="timeout")
    except Exception as exc:
        log.warning("health: %s lỗi", name, exc_info=True)
        return Check(status="error", detail=type(exc).__name__)


async def _s3_probe() -> str:
    # s3fs là thư viện đồng bộ: chạy trong threadpool để không chặn event loop
    missing = await to_thread.run_sync(check_s3)
    if missing:
        raise RuntimeError(f"thiếu bucket: {', '.join(missing)}")
    return "đủ bucket"


async def _postgres_probe(request: Request) -> str:
    return f"PostGIS {await check_postgres(request.app.state.engine)}"


@router.get("/health", response_model=Health, summary="Trạng thái API và phụ thuộc")
async def health(request: Request) -> Health:
    timeout_s = request.app.state.settings.health_timeout_s
    pg = await _run_check("postgres", timeout_s, _postgres_probe(request))
    s3 = await _run_check("s3", timeout_s, _s3_probe())
    checks = {"postgres": pg, "s3": s3}
    ok = all(c.status == "ok" for c in checks.values())
    return Health(status="ok" if ok else "degraded", version=__version__, checks=checks)
