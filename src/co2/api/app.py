"""Khung ứng dụng FastAPI: `create_app()`.

Mọi route nằm dưới tiền tố `/api/v1` (`API_PREFIX`); tài liệu OpenAPI ở `/api/v1/docs`.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from co2 import __version__
from co2.api import (
    admin_data,
    analytics,
    auth,
    backups,
    boundaries,
    export,
    grid,
    health,
    partitions,
    pipelines,
    processing,
    products,
    services,
    stations,
    user_admin,
)
from co2.api.airflow import AirflowClient, AirflowNotFound, AirflowRejected, AirflowUnavailable
from co2.api.config import ApiSettings
from co2.api.db import make_async_engine, make_sessionmaker
from co2.api.grid import GridError, GridStore
from co2.api.lake import Lake, LakeError
from co2.api.partitions import PartitionError, PartitionStore
from co2.api.ratelimit import LoginLimiter

log = logging.getLogger(__name__)

API_PREFIX = "/api/v1"


def create_app(
    settings: ApiSettings | None = None,
    *,
    engine: AsyncEngine | None = None,
    lake: Lake | None = None,
    airflow: AirflowClient | None = None,
    grid_store: GridStore | None = None,
    partition_store: PartitionStore | None = None,
) -> FastAPI:
    """Dựng ứng dụng. `engine`, `lake`, `grid_store` và `partition_store` chỉ để test/nhúng: nếu không truyền, `engine` tạo từ biến
    môi trường trong `lifespan` (chưa kết nối ngay, nên Postgres tắt không làm API không khởi động
    được), `lake` dựng ở lần dùng đầu (`deps.get_lake`) và `airflow` cũng vậy (`deps.get_airflow`);
    cả ba do ứng dụng đóng khi tắt. Đối tượng truyền vào do bên gọi quản lý vòng đời."""
    settings = settings or ApiSettings.from_env()
    settings.validate()  # thiếu API_JWT_SECRET thì dừng ngay lúc khởi động, không chờ request đầu
    if not settings.auth_enabled:
        log.warning(
            "API_AUTH_ENABLED=false: MỌI request được coi là đã đăng nhập (chỉ dùng dev local)"
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        eng = engine or make_async_engine()
        app.state.engine = eng
        app.state.sessionmaker = make_sessionmaker(eng)
        app.state.lake = lake
        app.state.lake_lock = threading.Lock()
        app.state.airflow = airflow
        app.state.grid = grid_store
        app.state.grid_lock = threading.Lock()
        app.state.partitions = partition_store
        app.state.partitions_lock = threading.Lock()
        try:
            yield
        finally:
            if engine is None:
                await eng.dispose()
            if lake is None and app.state.lake is not None:
                app.state.lake.close()
            if airflow is None and app.state.airflow is not None:
                await app.state.airflow.aclose()
            if grid_store is None and app.state.grid is not None:
                app.state.grid.close()
            if partition_store is None and app.state.partitions is not None:
                app.state.partitions.close()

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
    app.state.login_limiter = LoginLimiter(
        settings.login_max_failures, settings.login_window_minutes * 60
    )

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

    @app.exception_handler(GridError)
    async def _grid_unavailable(_: Request, exc: GridError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(PartitionError)
    async def _partitions_unavailable(_: Request, exc: PartitionError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(AirflowUnavailable)
    async def _airflow_unavailable(_: Request, exc: AirflowUnavailable) -> JSONResponse:
        # Thông báo của AirflowUnavailable không chứa địa chỉ, tài khoản hay token (xem airflow.py)
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(AirflowNotFound)
    async def _airflow_not_found(_: Request, exc: AirflowNotFound) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(AirflowRejected)
    async def _airflow_rejected(_: Request, exc: AirflowRejected) -> JSONResponse:
        # Airflow từ chối yêu cầu hợp lệ về hình thức (ví dụ conf sai kiểu Param): chuyển lý do của nó
        # cho người dùng; 400/409/422 giữ nguyên mã, riêng 400 đổi thành 422 cho thống nhất với kiểm tra phía ta.
        status = 422 if exc.status_code == 400 else exc.status_code
        return JSONResponse(status_code=status, content={"detail": exc.detail or str(exc)})

    @app.exception_handler(OperationalError)
    @app.exception_handler(InterfaceError)
    @app.exception_handler(ConnectionError)
    async def _database_unavailable(_: Request, exc: Exception) -> JSONResponse:
        # Không kết nối được Postgres (asyncpg ném ConnectionError thô khi bị từ chối kết nối).
        log.warning("CSDL không truy cập được: %s", type(exc).__name__)
        return JSONResponse(
            status_code=503, content={"detail": "Cơ sở dữ liệu không truy cập được"}
        )

    # Mọi route dưới /api/v1 cần đăng nhập, TRỪ /health và /auth/login. Thêm router mới thì mặc
    # định phải nằm trong `protected` (test_auth kiểm cả bản OpenAPI lẫn phản hồi thật).
    protected = [Depends(auth.current_user)]
    api = APIRouter(prefix=API_PREFIX)
    api.include_router(health.router)
    api.include_router(auth.login_router)
    api.include_router(auth.router, dependencies=protected)
    api.include_router(user_admin.router, dependencies=protected)
    api.include_router(analytics.router, dependencies=protected)
    api.include_router(boundaries.router, dependencies=protected)
    api.include_router(grid.router, dependencies=protected)
    api.include_router(pipelines.router, dependencies=protected)
    api.include_router(admin_data.router, dependencies=protected)
    api.include_router(services.router, dependencies=protected)
    api.include_router(backups.router, dependencies=protected)
    api.include_router(partitions.router, dependencies=protected)
    api.include_router(export.router, dependencies=protected)
    api.include_router(stations.router, dependencies=protected)
    api.include_router(stations.admin_router, dependencies=protected)
    api.include_router(processing.router, dependencies=protected)
    api.include_router(products.router, dependencies=protected)
    app.include_router(api)
    return app
