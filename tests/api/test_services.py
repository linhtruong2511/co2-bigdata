"""U2.13: `GET /admin/services` – Postgres, S3, Airflow, Dask. Không cần dịch vụ thật (probe được thay bằng giả)."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import httpx
import pytest

from co2.api import health as health_mod
from co2.api import services
from co2.api.airflow import AirflowClient
from co2.api.config import ApiSettings

pytestmark = pytest.mark.anyio

HEALTHY = {
    "metadatabase": {"status": "healthy"},
    "scheduler": {"status": "healthy", "latest_scheduler_heartbeat": "2026-12-07T11:06:44+00:00"},
    "triggerer": {"status": None, "latest_triggerer_heartbeat": None},
    "dag_processor": {
        "status": "healthy",
        "latest_dag_processor_heartbeat": "2026-12-07T11:06:48+00:00",
    },
}
COUNTS = {
    "workers": 2,
    "cores": 8,
    "processing": 1,
    "waiting": 0,
    "erred": 0,
    "memory": 123,
    "clients": 1,
    "bytes": 9,
}


# ---------------------------------------------------------------- hàm thuần / đơn vị
def test_airflow_status_ok_ignores_a_missing_triggerer():
    status, _, info = services.airflow_status(HEALTHY)
    assert status == "ok"
    assert info["triggerer"] is None and info["scheduler"] == "healthy"
    assert info["scheduler_heartbeat"] == "2026-12-07T11:06:44+00:00"


@pytest.mark.parametrize("broken", ["metadatabase", "scheduler", "dag_processor"])
def test_airflow_status_degraded_when_a_required_part_is_unhealthy(broken):
    h = {**HEALTHY, broken: {"status": "unhealthy"}}
    status, detail, _ = services.airflow_status(h)
    assert status == "degraded" and broken in detail


def test_airflow_status_missing_part_counts_as_unhealthy():
    status, detail, _ = services.airflow_status({"metadatabase": {"status": "healthy"}})
    assert status == "degraded" and "scheduler" in detail and "dag_processor" in detail


def dask_transport(handler):
    return httpx.MockTransport(handler)


async def test_dask_ok_reports_workers():
    t = dask_transport(lambda r: httpx.Response(200, json=COUNTS))
    status, detail, info = await services.check_dask("http://dask:8787", timeout_s=1, transport=t)
    assert status == "ok" and "2 worker" in detail and "8 lõi" in detail
    assert info == {
        "workers": 2,
        "cores": 8,
        "processing": 1,
        "waiting": 0,
        "erred": 0,
        "memory": 123,
        "clients": 1,
    }


async def test_dask_without_workers_is_degraded():
    t = dask_transport(lambda r: httpx.Response(200, json={**COUNTS, "workers": 0, "cores": 0}))
    status, detail, _ = await services.check_dask("http://dask:8787", timeout_s=1, transport=t)
    assert status == "degraded" and "worker" in detail


async def test_dask_unreachable_or_bad_status_is_down_without_leaking_address():
    def boom(request):
        raise httpx.ConnectError("refused http://dask-scheduler.internal:8787")

    status, detail, _ = await services.check_dask(
        "http://dask:8787", timeout_s=1, transport=dask_transport(boom)
    )
    assert status == "down" and "internal" not in detail
    status, detail, _ = await services.check_dask(
        "http://dask:8787", timeout_s=1, transport=dask_transport(lambda r: httpx.Response(503))
    )
    assert status == "down" and "503" in detail


# ---------------------------------------------------------------- endpoint
def airflow_client(handler=None) -> AirflowClient:
    def default(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v2/monitor/health"
        assert "authorization" not in request.headers  # công khai: không cần token
        return httpx.Response(200, json=HEALTHY)

    return AirflowClient("http://af", "u", "p", transport=httpx.MockTransport(handler or default))


@pytest.fixture
def probes(monkeypatch):
    """Postgres và S3 giả: `probes.pg`, `probes.s3` là hàm async trả chuỗi hoặc ném lỗi."""

    class Box:
        async def pg(self, request):
            return "PostGIS 3.4"

        async def s3(self):
            return "đủ bucket"

    box = Box()
    monkeypatch.setattr(health_mod, "_postgres_probe", lambda request: box.pg(request))
    monkeypatch.setattr(health_mod, "_s3_probe", lambda: box.s3())
    monkeypatch.setattr(
        services, "check_dask", lambda url, *, timeout_s, transport=None: _dask_ok(url)
    )
    return box


async def _dask_ok(url):
    return "ok", "2 worker, 8 lõi", {"workers": 2}


async def fetch(make_client, dead_engine, *, settings=None, airflow=None):
    async with make_client(settings=settings, engine=dead_engine, airflow=airflow) as client:
        return await client.get("/api/v1/admin/services")


CONFIGURED = replace(ApiSettings(), airflow_url="http://af", dask_dashboard_url="http://dask:8787")


async def test_all_services_ok_in_fixed_order_with_latency(make_client, dead_engine, probes):
    af = airflow_client()
    r = await fetch(make_client, dead_engine, settings=CONFIGURED, airflow=af)
    assert r.status_code == 200
    body = r.json()
    assert [s["name"] for s in body] == ["postgres", "s3", "airflow", "dask"]
    assert [s["status"] for s in body] == ["ok"] * 4
    assert body[0]["detail"] == "PostGIS 3.4" and body[1]["detail"] == "đủ bucket"
    assert body[2]["info"]["scheduler"] == "healthy"
    assert body[3]["info"] == {"workers": 2}
    assert all(isinstance(s["latency_ms"], int) and s["latency_ms"] >= 0 for s in body)
    await af.aclose()


async def test_one_failing_service_does_not_hide_the_others(make_client, dead_engine, probes):
    async def broken_pg(request):
        raise ConnectionRefusedError("postgres://user:secret@10.0.0.5/co2")

    probes.pg = broken_pg
    af = airflow_client()
    r = await fetch(make_client, dead_engine, settings=CONFIGURED, airflow=af)
    by = {s["name"]: s for s in r.json()}
    assert by["postgres"]["status"] == "down"
    assert by["postgres"]["detail"] == "ConnectionRefusedError"  # chỉ tên loại lỗi
    assert "secret" not in r.text and "10.0.0.5" not in r.text
    assert by["s3"]["status"] == by["airflow"]["status"] == by["dask"]["status"] == "ok"
    await af.aclose()


async def test_s3_missing_buckets_is_down_with_reason_type_only(make_client, dead_engine, probes):
    async def broken_s3():
        raise RuntimeError("thiếu bucket: raw")

    probes.s3 = broken_s3
    r = await fetch(make_client, dead_engine, settings=CONFIGURED, airflow=airflow_client())
    s3 = next(s for s in r.json() if s["name"] == "s3")
    assert s3["status"] == "down" and s3["detail"] == "RuntimeError"


async def test_slow_dependency_times_out_instead_of_hanging(make_client, dead_engine, probes):
    async def slow(request):
        await asyncio.sleep(5)
        return "không bao giờ tới"

    probes.pg = slow
    settings = replace(CONFIGURED, health_timeout_s=0.1)
    r = await fetch(make_client, dead_engine, settings=settings, airflow=airflow_client())
    pg = r.json()[0]
    assert pg["status"] == "down" and pg["detail"] == "timeout" and pg["latency_ms"] is None


async def test_airflow_down_and_degraded(make_client, dead_engine, probes):
    def boom(request):
        raise httpx.ConnectError("refused")

    r = await fetch(make_client, dead_engine, settings=CONFIGURED, airflow=airflow_client(boom))
    af = next(s for s in r.json() if s["name"] == "airflow")
    assert af["status"] == "down" and af["detail"] == "Không kết nối được Airflow"

    sick = airflow_client(
        lambda req: httpx.Response(200, json={**HEALTHY, "scheduler": {"status": "unhealthy"}})
    )
    r = await fetch(make_client, dead_engine, settings=CONFIGURED, airflow=sick)
    af = next(s for s in r.json() if s["name"] == "airflow")
    assert af["status"] == "degraded" and "scheduler" in af["detail"]


async def test_unconfigured_airflow_and_dask(make_client, dead_engine, probes):
    r = await fetch(make_client, dead_engine, settings=ApiSettings())
    by = {s["name"]: s for s in r.json()}
    assert by["airflow"]["status"] == by["dask"]["status"] == "unconfigured"
    assert by["postgres"]["status"] == "ok"  # phần còn lại vẫn trả lời


async def test_requires_login(make_client, dead_engine):
    async with make_client(engine=dead_engine, authenticated=False) as client:
        assert (await client.get("/api/v1/admin/services")).status_code == 401
