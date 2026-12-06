"""Khung ứng dụng FastAPI: `create_app()`.

Mọi route nằm dưới tiền tố `/api/v1` (`API_PREFIX`); tài liệu OpenAPI ở `/api/v1/docs`.
"""

from __future__ import annotations

import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine

from co2 import __version__
from co2.api import analytics, health
from co2.api.config import ApiSettings
from co2.api.db import make_async_engine, make_sessionmaker
from co2.api.lake import Lake, LakeError

API_PREFIX = "/api/v1"


def create_app(
    settings: ApiSettings | None = None,
    *,
    engine: AsyncEngine | None = None,
    lake: Lake | None = None,
) -> FastAPI:
    """Dựng ứng dụng. `engine` và `lake` chỉ để test/nhúng: nếu không truyền, `engine` tạo từ biến
    môi trường trong `lifespan` (chưa kết nối ngay, nên Postgres tắt không làm API không khởi động
    được) và `lake` dựng ở lần dùng đầu (`deps.get_lake`); cả hai do ứng dụng đóng khi tắt. Đối
    tượng truyền vào do bên gọi quản lý vòng đời."""
    settings = settings or ApiSettings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        eng = engine or make_async_engine()
        app.state.engine = eng
        app.state.sessionmaker = make_sessionmaker(eng)
        app.state.lake = lake
        app.state.lake_lock = threading.Lock()
        try:
            yield
        finally:
            if engine is None:
                await eng.dispose()
            if lake is None and app.state.lake is not None:
                app.state.lake.close()

    app = FastAPI(
        title="Nền tảng giám sát CO2 – API",
        version=__version__,
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=f"{API_PREFIX}/redoc",
        openapi_url=f"{API_PREFIX}/openapi.json",
        # Mặc định là /docs/oauth2-redirect (ngoài tiền tố); không dùng luồng OAuth2 của Swagger
        swagger_ui_oauth2_redirect_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST", "PATCH"],
            allow_headers=["Authorization", "Content-Type"],
        )

    @app.exception_handler(LakeError)
    async def _lake_unavailable(_: Request, exc: LakeError) -> JSONResponse:
        # Thông báo của LakeError không chứa khóa/chi tiết kết nối (xem lake.py)
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    api = APIRouter(prefix=API_PREFIX)
    api.include_router(health.router)
    api.include_router(analytics.router)
    app.include_router(api)
    return app
