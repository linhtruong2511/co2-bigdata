"""Khung ứng dụng FastAPI: `create_app()`.

Mọi route nằm dưới tiền tố `/api/v1` (`API_PREFIX`); tài liệu OpenAPI ở `/api/v1/docs`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncEngine

from co2 import __version__
from co2.api import health
from co2.api.config import ApiSettings
from co2.api.db import make_async_engine, make_sessionmaker

API_PREFIX = "/api/v1"


def create_app(
    settings: ApiSettings | None = None, *, engine: AsyncEngine | None = None
) -> FastAPI:
    """Dựng ứng dụng. `engine` chỉ để test/nhúng: nếu không truyền, tạo từ biến môi trường trong
    `lifespan` (chưa kết nối ngay, nên Postgres tắt không làm API không khởi động được) và đóng
    khi tắt. Engine truyền vào do bên gọi quản lý vòng đời."""
    settings = settings or ApiSettings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        eng = engine or make_async_engine()
        app.state.engine = eng
        app.state.sessionmaker = make_sessionmaker(eng)
        try:
            yield
        finally:
            if engine is None:
                await eng.dispose()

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

    api = APIRouter(prefix=API_PREFIX)
    api.include_router(health.router)
    app.include_router(api)
    return app
