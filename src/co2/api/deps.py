"""Dependency dùng chung của các router."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Request

from co2.api.airflow import AirflowClient
from co2.api.lake import Lake

if TYPE_CHECKING:
    from co2.api.grid import GridStore
    from co2.api.partitions import PartitionStore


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


async def get_airflow(request: Request) -> AirflowClient:
    """Client Airflow của ứng dụng, dựng ở lần dùng đầu từ biến môi trường. Chưa cấu hình
    `API_AIRFLOW_URL` thì ném `AirflowUnavailable` (503) chứ không làm API không khởi động.

    Hàm bất đồng bộ và không có `await` giữa lúc kiểm tra và gán, nên không cần khóa."""
    app = request.app
    if app.state.airflow is None:
        app.state.airflow = AirflowClient.from_settings(app.state.settings)
    return app.state.airflow


def get_partitions(request: Request) -> PartitionStore:
    """Kho phân vùng của ứng dụng; dựng từ biến môi trường ở lần dùng đầu (như :func:`get_grid`)."""
    from co2.api.partitions import PartitionStore

    app = request.app
    if app.state.partitions is None:
        with app.state.partitions_lock:
            if app.state.partitions is None:
                app.state.partitions = PartitionStore.from_env()
    return app.state.partitions
