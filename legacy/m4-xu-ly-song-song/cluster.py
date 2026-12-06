"""M4.1 Dask cluster (cục bộ): mỗi worker là một tiến trình, một luồng."""
from __future__ import annotations

from dask.distributed import Client, LocalCluster


def make_client(n_workers: int, memory_limit: str = "auto", dashboard: str | None = ":8787") -> Client:
    """Gọi bên trong khối `if __name__ == "__main__"` (Windows dùng spawn)."""
    cluster = LocalCluster(
        n_workers=n_workers,
        threads_per_worker=1,
        processes=True,
        memory_limit=memory_limit,
        dashboard_address=dashboard,
    )
    return Client(cluster)
