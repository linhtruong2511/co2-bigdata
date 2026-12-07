"""Dependency dùng chung của các router."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Request

from co2.api.lake import Lake

if TYPE_CHECKING:
    from co2.api.grid import GridStore


def get_lake(request: Request) -> Lake:
    """Kho sounding của ứng dụng. Nếu `create_app` không được truyền sẵn thì dựng từ biến môi
    trường ở lần dùng đầu (không kết nối ngay), nên thiếu cấu hình S3 chỉ làm các endpoint dữ
    liệu trả 503 chứ không làm API không khởi động.

    Hàm đồng bộ: FastAPI chạy nó trong threadpool, nên khóa `threading.Lock` không chặn event loop.
    """
    app = request.app
    if app.state.lake is None:
        with app.state.lake_lock:
            if app.state.lake is None:
                app.state.lake = Lake.from_env()
    return app.state.lake


def get_grid(request: Request) -> GridStore:
    """Kho lưới ngày/tháng của ứng dụng; dựng từ biến môi trường ở lần dùng đầu (như :func:`get_lake`)."""
    from co2.api.grid import GridStore

    app = request.app
    if app.state.grid is None:
        with app.state.grid_lock:
            if app.state.grid is None:
                app.state.grid = GridStore.from_env()
    return app.state.grid
