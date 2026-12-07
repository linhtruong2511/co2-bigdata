"""U2.9: `GET /admin/pipelines` – danh sách pipeline kèm run gần nhất.

Airflow giả bằng `httpx.MockTransport`; dạng JSON của DAG/run lấy từ Airflow 3.3.2 thật
(đã kiểm, xem `docs/session.md`), chỉ giữ các trường API dùng.
"""

from __future__ import annotations

import httpx
import pytest

from co2.api.airflow import AirflowClient
from co2.api.pipelines import PIPELINE_DAGS

pytestmark = pytest.mark.anyio


def dag(dag_id: str, **kw) -> dict:
    base = {
        "dag_id": dag_id,
        "description": f"mô tả {dag_id}",
        "is_paused": True,
        "timetable_summary": "0 0 * * *",
        "timetable_description": "At 00:00",
        "next_dagrun_run_after": "2026-12-08T00:00:00Z",
        "has_import_errors": False,
        "tags": [{"name": "co2", "dag_id": dag_id}, {"name": "m4", "dag_id": dag_id}],
    }
    return base | kw


def run(run_id: str, state: str = "success", **kw) -> dict:
    base = {
        "dag_run_id": run_id,
        "state": state,
        "run_type": "manual",
        "logical_date": None,
        "queued_at": "2026-12-07T10:00:00Z",
        "start_date": "2026-12-07T10:00:05Z",
        "end_date": "2026-12-07T10:05:00Z",
        "triggering_user_name": "Anonymous",
        "conf": {"start": "2026-09-01"},
        "dag_versions": [{"id": "ignored"}],
    }
    return base | kw


class FakeAirflow:
    """`dags`: {dag_id: dict}; `runs`: {dag_id: [run, ...]} (mới nhất trước)."""

    def __init__(self, dags: dict, runs: dict | None = None, *, fail_runs_for: str | None = None):
        self.dags, self.runs, self.fail_runs_for = dags, runs or {}, fail_runs_for
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/token":
            return httpx.Response(201, json={"access_token": "t"})
        self.calls.append(request)
        parts = request.url.path.removeprefix("/api/v2/").split("/")
        dag_id = parts[1]
        if dag_id not in self.dags:
            return httpx.Response(404, json={"detail": "DAG not found"})
        if parts[2:] == ["dagRuns"]:
            if dag_id == self.fail_runs_for:
                return httpx.Response(503)
            limit = int(request.url.params["limit"])
            rs = self.runs.get(dag_id, [])
            return httpx.Response(200, json={"dag_runs": rs[:limit], "total_entries": len(rs)})
        return httpx.Response(200, json=self.dags[dag_id])

    def client(self) -> AirflowClient:
        return AirflowClient("http://af", "u", "p", transport=httpx.MockTransport(self))


async def get_pipelines(make_client, dead_engine, fake: FakeAirflow) -> httpx.Response:
    airflow = fake.client()
    try:
        async with make_client(engine=dead_engine, airflow=airflow) as client:
            return await client.get("/api/v1/admin/pipelines")
    finally:
        await airflow.aclose()


async def test_lists_both_dags_in_fixed_order_with_latest_run(make_client, dead_engine):
    fake = FakeAirflow(
        {
            "dag_ingest_oco2": dag("dag_ingest_oco2"),
            "dag_process_xco2": dag(
                "dag_process_xco2",
                is_paused=False,
                timetable_summary="Asset",
                timetable_description="Triggered by assets",
                next_dagrun_run_after=None,
            ),
        },
        {
            "dag_process_xco2": [
                run("manual__b", "running", end_date=None),
                run("manual__a", "failed"),
            ],
        },
    )
    r = await get_pipelines(make_client, dead_engine, fake)
    assert r.status_code == 200
    body = r.json()
    assert [p["dag_id"] for p in body] == list(PIPELINE_DAGS)

    ingest, process = body
    assert ingest["found"] is True
    assert ingest["is_paused"] is True
    assert ingest["schedule"] == "0 0 * * *"
    assert ingest["schedule_description"] == "At 00:00"
    assert ingest["next_run_after"] == "2026-12-08T00:00:00Z"
    assert ingest["tags"] == ["co2", "m4"]
    assert ingest["latest_run"] is None  # chưa chạy lần nào

    assert process["is_paused"] is False
    assert process["schedule"] == "Asset"
    assert process["next_run_after"] is None
    # chỉ run MỚI NHẤT, theo tên trường của ta
    assert process["latest_run"] == {
        "run_id": "manual__b",
        "state": "running",
        "run_type": "manual",
        "logical_date": None,
        "queued_at": "2026-12-07T10:00:00Z",
        "start_date": "2026-12-07T10:00:05Z",
        "end_date": None,
        "triggered_by": "Anonymous",
        "conf": {"start": "2026-09-01"},
    }


async def test_asks_airflow_for_exactly_one_run_per_dag(make_client, dead_engine):
    fake = FakeAirflow({d: dag(d) for d in PIPELINE_DAGS})
    await get_pipelines(make_client, dead_engine, fake)
    run_calls = [c for c in fake.calls if c.url.path.endswith("/dagRuns")]
    assert len(run_calls) == len(PIPELINE_DAGS)
    assert all(c.url.params["limit"] == "1" for c in run_calls)
    assert all(c.url.params["order_by"] == "-run_after" for c in run_calls)


async def test_dag_not_yet_loaded_by_airflow_is_reported_not_dropped(make_client, dead_engine):
    fake = FakeAirflow({"dag_ingest_oco2": dag("dag_ingest_oco2")})  # dag_process_xco2 chưa nạp
    r = await get_pipelines(make_client, dead_engine, fake)
    assert r.status_code == 200
    process = r.json()[1]
    assert process["dag_id"] == "dag_process_xco2"
    assert process["found"] is False
    assert process["is_paused"] is None
    assert process["latest_run"] is None
    assert process["tags"] == []


async def test_other_dags_in_airflow_are_never_touched(make_client, dead_engine):
    fake = FakeAirflow({**{d: dag(d) for d in PIPELINE_DAGS}, "dag_cua_nguoi_khac": dag("x")})
    r = await get_pipelines(make_client, dead_engine, fake)
    assert [p["dag_id"] for p in r.json()] == list(PIPELINE_DAGS)
    assert all("dag_cua_nguoi_khac" not in str(c.url) for c in fake.calls)


async def test_import_errors_are_surfaced(make_client, dead_engine):
    fake = FakeAirflow(
        {d: dag(d, has_import_errors=(d == "dag_process_xco2")) for d in PIPELINE_DAGS}
    )
    r = await get_pipelines(make_client, dead_engine, fake)
    assert [p["has_import_errors"] for p in r.json()] == [False, True]


async def test_airflow_error_on_one_dag_fails_the_whole_list_with_503(make_client, dead_engine):
    fake = FakeAirflow({d: dag(d) for d in PIPELINE_DAGS}, fail_runs_for="dag_process_xco2")
    r = await get_pipelines(make_client, dead_engine, fake)
    assert r.status_code == 503
    assert "Airflow" in r.json()["detail"]


async def test_unconfigured_airflow_is_503_with_hint(make_client, dead_engine):
    async with make_client(engine=dead_engine) as client:
        r = await client.get("/api/v1/admin/pipelines")
    assert r.status_code == 503
    assert "API_AIRFLOW_URL" in r.json()["detail"]


async def test_requires_login(make_client, dead_engine):
    async with make_client(engine=dead_engine, authenticated=False) as client:
        r = await client.get("/api/v1/admin/pipelines")
    assert r.status_code == 401
