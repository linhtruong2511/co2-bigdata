"""U2.9: `GET /admin/pipelines` – danh sách pipeline kèm run gần nhất.

Airflow giả bằng `httpx.MockTransport`; dạng JSON của DAG/run lấy từ Airflow 3.3.2 thật
(đã kiểm, xem `docs/session.md`), chỉ giữ các trường API dùng.
"""

from __future__ import annotations

import json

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
            "dag_ingest_sources": dag("dag_ingest_sources"),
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
    fake = FakeAirflow(
        {"dag_ingest_sources": dag("dag_ingest_sources")}
    )  # dag_process_xco2 chưa nạp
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


# ---------------------------------------------------------------- U2.10: runs và chi tiết run
def task(task_id: str, state: str | None = "success", **kw) -> dict:
    base = {
        "task_id": task_id,
        "state": state,
        "map_index": -1,
        "try_number": 1,
        "max_tries": 3,
        "start_date": "2026-12-07T10:00:05Z",
        "end_date": "2026-12-07T10:01:00Z",
        "duration": 55.0,
        "operator": "ignored",
    }
    return base | kw


class RunsAirflow(FakeAirflow):
    """Thêm `/dagRuns/{id}`, `/taskInstances`, PATCH dag và ghi lại tham số."""

    def __init__(self, *a, tasks: dict | None = None, **kw):
        super().__init__(*a, **kw)
        self.tasks = tasks or {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/token":
            return super().__call__(request)
        parts = request.url.path.removeprefix("/api/v2/").split("/")
        if len(parts) >= 4 and parts[2] == "dagRuns":
            self.calls.append(request)
            run_id = parts[3]
            found = [r for r in self.runs.get(parts[1], []) if r["dag_run_id"] == run_id]
            if not found:
                return httpx.Response(404, json={"detail": "run not found"})
            if parts[4:] == ["taskInstances"]:
                ts = self.tasks.get(run_id, [])
                return httpx.Response(200, json={"task_instances": ts, "total_entries": len(ts)})
            return httpx.Response(200, json=found[0])
        if request.method == "PATCH":
            self.calls.append(request)
            if parts[1] not in self.dags:
                return httpx.Response(404, json={"detail": "DAG not found"})
            self.dags[parts[1]] = self.dags[parts[1]] | json.loads(request.content)
            return httpx.Response(200, json=self.dags[parts[1]])
        if request.url.path.endswith("/dagRuns"):
            self.calls.append(request)
            q = request.url.params
            rs = self.runs.get(parts[1], [])
            o, n = int(q["offset"]), int(q["limit"])
            return httpx.Response(200, json={"dag_runs": rs[o : o + n], "total_entries": len(rs)})
        return super().__call__(request)


async def call(make_client, dead_engine, fake, method: str, url: str, **kw) -> httpx.Response:
    airflow = fake.client()
    try:
        async with make_client(engine=dead_engine, airflow=airflow) as client:
            return await client.request(method, url, **kw)
    finally:
        await airflow.aclose()


RUNS = [run(f"manual__{i}", "success") for i in range(5)]


async def test_runs_are_paged_and_mapped(make_client, dead_engine):
    fake = RunsAirflow({"dag_process_xco2": dag("dag_process_xco2")}, {"dag_process_xco2": RUNS})
    r = await call(
        make_client,
        dead_engine,
        fake,
        "GET",
        "/api/v1/admin/pipelines/dag_process_xco2/runs?limit=2&offset=1",
    )
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 5
    assert [x["run_id"] for x in body["runs"]] == ["manual__1", "manual__2"]
    assert body["runs"][0]["triggered_by"] == "Anonymous"
    assert "dag_versions" not in body["runs"][0]


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "offset=-1", "limit=abc"])
async def test_runs_paging_is_validated(make_client, dead_engine, query):
    fake = RunsAirflow({"dag_process_xco2": dag("dag_process_xco2")})
    r = await call(
        make_client,
        dead_engine,
        fake,
        "GET",
        f"/api/v1/admin/pipelines/dag_process_xco2/runs?{query}",
    )
    assert r.status_code == 422
    assert fake.calls == []  # không gọi Airflow khi tham số sai


async def test_run_detail_includes_tasks(make_client, dead_engine):
    run_id = "manual__2026-12-07T08:55:53+00:00"  # có '+' và ':' như id thật
    fake = RunsAirflow(
        {"dag_process_xco2": dag("dag_process_xco2")},
        {"dag_process_xco2": [run(run_id, "failed")]},
        tasks={
            run_id: [
                task("process_daily", "failed", try_number=3),
                task("check_errors", None, start_date=None, end_date=None, duration=None),
            ]
        },
    )
    url = "/api/v1/admin/pipelines/dag_process_xco2/runs/manual__2026-12-07T08%3A55%3A53%2B00%3A00"
    r = await call(make_client, dead_engine, fake, "GET", url)
    assert r.status_code == 200
    body = r.json()
    assert body["run_id"] == run_id
    assert body["state"] == "failed"
    assert body["conf"] == {"start": "2026-09-01"}
    assert [(t["task_id"], t["state"], t["try_number"]) for t in body["tasks"]] == [
        ("process_daily", "failed", 3),
        ("check_errors", None, 1),
    ]
    assert body["tasks"][0]["duration_s"] == 55.0
    assert body["tasks"][1]["start_date"] is None


async def test_unknown_run_is_404(make_client, dead_engine):
    fake = RunsAirflow({"dag_process_xco2": dag("dag_process_xco2")}, {"dag_process_xco2": RUNS})
    r = await call(
        make_client, dead_engine, fake, "GET", "/api/v1/admin/pipelines/dag_process_xco2/runs/nope"
    )
    assert r.status_code == 404


@pytest.mark.parametrize(
    ("method", "path", "kw"),
    [
        ("GET", "/runs", {}),
        ("GET", "/runs/manual__1", {}),
        ("PATCH", "", {"json": {"is_paused": False}}),
    ],
)
async def test_dag_outside_whitelist_is_404_without_calling_airflow(
    make_client, dead_engine, method, path, kw
):
    fake = RunsAirflow({"dag_cua_nguoi_khac": dag("dag_cua_nguoi_khac")})
    r = await call(
        make_client,
        dead_engine,
        fake,
        method,
        f"/api/v1/admin/pipelines/dag_cua_nguoi_khac{path}",
        **kw,
    )
    assert r.status_code == 404
    assert fake.calls == []


# ---------------------------------------------------------------- U2.12: pause / unpause
async def test_unpause_and_pause(make_client, dead_engine):
    fake = RunsAirflow({"dag_process_xco2": dag("dag_process_xco2", is_paused=True)})
    r = await call(
        make_client,
        dead_engine,
        fake,
        "PATCH",
        "/api/v1/admin/pipelines/dag_process_xco2",
        json={"is_paused": False},
    )
    assert r.status_code == 200
    assert r.json()["is_paused"] is False  # trạng thái MỚI, đọc lại từ Airflow
    assert r.json()["dag_id"] == "dag_process_xco2"
    patch = [c for c in fake.calls if c.method == "PATCH"]
    assert len(patch) == 1 and patch[0].content == b'{"is_paused":false}'


@pytest.mark.parametrize(
    "body", [{}, {"is_paused": "maybe"}, {"is_paused": None}, {"paused": True}]
)
async def test_pause_body_is_validated(make_client, dead_engine, body):
    fake = RunsAirflow({"dag_process_xco2": dag("dag_process_xco2")})
    r = await call(
        make_client,
        dead_engine,
        fake,
        "PATCH",
        "/api/v1/admin/pipelines/dag_process_xco2",
        json=body,
    )
    assert r.status_code == 422
    assert fake.calls == []


async def test_pause_when_dag_not_loaded_is_404(make_client, dead_engine):
    fake = RunsAirflow({})  # Airflow chưa nạp DAG
    r = await call(
        make_client,
        dead_engine,
        fake,
        "PATCH",
        "/api/v1/admin/pipelines/dag_process_xco2",
        json={"is_paused": False},
    )
    assert r.status_code == 404


# ---------------------------------------------------------------- U2.11: kích hoạt run
class TriggerAirflow(RunsAirflow):
    """POST /dagRuns: ghi `conf`, trả run `queued` như Airflow thật (200)."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/dagRuns"):
            self.calls.append(request)
            dag_id = request.url.path.split("/")[-2]
            if dag_id not in self.dags:
                return httpx.Response(404, json={"detail": "DAG not found"})
            body = json.loads(request.content)
            if self.reject:
                return httpx.Response(400, json={"detail": self.reject})
            return httpx.Response(
                200,
                json=run(
                    "manual__new", "queued", conf=body["conf"], start_date=None, end_date=None
                ),
            )
        return super().__call__(request)

    reject: str | None = None


def posts(fake: TriggerAirflow) -> list[dict]:
    return [json.loads(c.content) for c in fake.calls if c.method == "POST"]


async def trigger(make_client, dead_engine, dag_id: str, body: dict, fake=None):
    fake = fake or TriggerAirflow({d: dag(d) for d in PIPELINE_DAGS})
    r = await call(
        make_client, dead_engine, fake, "POST", f"/api/v1/admin/pipelines/{dag_id}/runs", json=body
    )
    return r, fake


async def test_trigger_process_run_returns_202_with_queued_run(make_client, dead_engine):
    r, fake = await trigger(
        make_client, dead_engine, "dag_process_xco2", {"start": "2026-09-01", "force": True}
    )
    assert r.status_code == 202
    assert r.json()["run_id"] == "manual__new"
    assert r.json()["state"] == "queued"
    assert posts(fake) == [{"logical_date": None, "conf": {"start": "2026-09-01", "force": True}}]


async def test_unsent_params_are_left_out_so_dag_defaults_apply(make_client, dead_engine):
    r, fake = await trigger(make_client, dead_engine, "dag_process_xco2", {})
    assert r.status_code == 202
    assert posts(fake)[0]["conf"] == {}
    r, fake = await trigger(
        make_client, dead_engine, "dag_ingest_sources", {"start": None, "lookback_days": 3}
    )
    assert posts(fake)[0]["conf"] == {"lookback_days": 3}  # null = như không gửi


async def test_trigger_ingest_run_with_all_params(make_client, dead_engine):
    body = {"start": "2026-01-01", "end": "2026-01-31", "lookback_days": 0, "retry_rejected": True}
    r, fake = await trigger(make_client, dead_engine, "dag_ingest_sources", body)
    assert r.status_code == 202
    assert posts(fake)[0]["conf"] == body


@pytest.mark.parametrize("source", ["oco2", "gosat2", "acos", "oco3", "era5"])
async def test_trigger_ingest_with_each_source(make_client, dead_engine, source):
    r, fake = await trigger(make_client, dead_engine, "dag_ingest_sources", {"source": source})
    assert r.status_code == 202
    assert posts(fake)[0]["conf"] == {"source": source}


@pytest.mark.parametrize("source", ["all", "oco2", "gosat2", "acos", "oco3", "era5"])
async def test_trigger_process_with_each_source(make_client, dead_engine, source):
    r, fake = await trigger(make_client, dead_engine, "dag_process_xco2", {"source": source})
    assert r.status_code == 202
    assert posts(fake)[0]["conf"] == {"source": source}


@pytest.mark.parametrize(
    ("dag_id", "body", "needle"),
    [
        ("dag_process_xco2", {"force": True}, "force"),  # force phải kèm start
        ("dag_process_xco2", {"force": True, "end": "2026-09-30"}, "force"),
        ("dag_process_xco2", {"start": "01/09/2026"}, "start"),
        ("dag_process_xco2", {"start": "2026-10-01", "end": "2026-09-01"}, "sau end"),
        ("dag_process_xco2", {"start": "2026-10-01", "force": "yes"}, "force"),
        ("dag_ingest_sources", {"lookback_days": -1}, "lookback_days"),
        ("dag_ingest_sources", {"lookback_days": 10_000}, "lookback_days"),
        ("dag_ingest_sources", {"lookback_days": "7"}, "lookback_days"),  # kiểu chặt
        ("dag_ingest_sources", {"lookback_days": True}, "lookback_days"),
        ("dag_ingest_sources", {"start": "2026-02-01", "end": "2026-01-01"}, "sau end"),
        ("dag_ingest_sources", {"end": "không phải ngày"}, "end"),
        ("dag_ingest_sources", {"source": "all"}, "source"),  # `all` chỉ dành cho xử lý
        ("dag_ingest_sources", {"source": "modis"}, "source"),
        ("dag_process_xco2", {"source": "modis"}, "source"),
    ],
)
async def test_invalid_params_are_422_and_never_reach_airflow(
    make_client, dead_engine, dag_id, body, needle
):
    r, fake = await trigger(make_client, dead_engine, dag_id, body)
    assert r.status_code == 422
    assert needle in str(r.json()["detail"])
    assert fake.calls == []


@pytest.mark.parametrize(
    ("dag_id", "body"),
    [
        ("dag_process_xco2", {"lookback_days": 3}),  # tham số của DAG kia
        ("dag_process_xco2", {"retry_rejected": True}),
        ("dag_ingest_sources", {"force": True, "start": "2026-01-01"}),
        ("dag_ingest_sources", {"tham_so_la": 1}),
    ],
)
async def test_params_of_another_dag_or_unknown_are_422(make_client, dead_engine, dag_id, body):
    r, fake = await trigger(make_client, dead_engine, dag_id, body)
    assert r.status_code == 422
    assert fake.calls == []


async def test_trigger_outside_whitelist_is_404(make_client, dead_engine):
    fake = TriggerAirflow({"dag_cua_nguoi_khac": dag("x")})
    r, fake = await trigger(make_client, dead_engine, "dag_cua_nguoi_khac", {}, fake)
    assert r.status_code == 404
    assert fake.calls == []


async def test_airflow_rejection_reason_is_passed_through_as_422(make_client, dead_engine):
    fake = TriggerAirflow({d: dag(d) for d in PIPELINE_DAGS})
    fake.reject = "Invalid input for param start: 5 is not of type 'string'"
    r, _ = await trigger(make_client, dead_engine, "dag_process_xco2", {}, fake)
    assert r.status_code == 422
    assert "Invalid input for param start" in r.json()["detail"]


async def test_trigger_when_airflow_down_is_503(make_client, dead_engine):
    def boom(request):
        raise httpx.ConnectError("refused")

    airflow = AirflowClient("http://a", "u", "p", transport=httpx.MockTransport(boom))
    async with make_client(engine=dead_engine, airflow=airflow) as client:
        r = await client.post("/api/v1/admin/pipelines/dag_process_xco2/runs", json={})
    assert r.status_code == 503
    await airflow.aclose()


async def test_trigger_requires_login(make_client, dead_engine):
    async with make_client(engine=dead_engine, authenticated=False) as client:
        r = await client.post("/api/v1/admin/pipelines/dag_process_xco2/runs", json={})
    assert r.status_code == 401
