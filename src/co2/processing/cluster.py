"""M4.1 Dask cluster cục bộ: mỗi worker là một tiến trình, một luồng."""

from __future__ import annotations


def make_client(n_workers: int, memory_limit: str = "auto", dashboard: str | None = ":8787"):
    """Tạo ``LocalCluster`` + ``Client``. Gọi bên trong khối ``if __name__ == "__main__"`` (Windows
    dùng spawn). Worker kế thừa biến môi trường của tiến trình gọi (cấu hình Postgres/S3)."""
    from dask.distributed import Client, LocalCluster

    cluster = LocalCluster(
        n_workers=n_workers,
        threads_per_worker=1,
        processes=True,
        memory_limit=memory_limit,
        dashboard_address=dashboard,
    )
    return Client(cluster)


def close_client(client) -> None:
    """Đóng ``Client`` **và** ``LocalCluster`` do ``make_client`` tạo (``client.close()`` một mình
    không dừng cluster, để các worker sống tới khi thoát tiến trình)."""
    cluster = getattr(client, "cluster", None)
    client.close()
    if cluster is not None:
        cluster.close()
