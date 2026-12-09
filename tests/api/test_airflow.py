"""U2.8: `AirflowClient` – xác thực bằng token, phân loại lỗi, mã hóa đường dẫn.

Dùng `httpx.MockTransport`, không cần Airflow. Hợp đồng REST (đường dẫn token, mã trả về, tên
trường) lấy từ spike U2.7 trên Airflow 3.3.2 thật (ghi ở `docs/session.md`).
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi import Depends

from co2.api import deps
from co2.api.airflow import (
    AirflowClient,
    AirflowNotFound,
    AirflowRejected,
    AirflowUnavailable,
)
from co2.api.config import ApiSettings

pytestmark = pytest.mark.anyio


class FakeAirflow:
    """Airflow giả: ghi lại mọi yêu cầu, xử lý `/auth/token` và gọi `handler` cho phần còn lại."""

    def __init__(self, handler=None, *, token_status: int = 201):
        self.requests: list[httpx.Request] = []
        self.handler = handler or (lambda req: httpx.Response(200, json={"ok": True}))
        self.token_status = token_status
        self.issued = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/auth/token":
            if self.token_status not in (200, 201):
                return httpx.Response(self.token_status, json={"detail": "no"})
            self.issued += 1
            return httpx.Response(201, json={"access_token": f"tok{self.issued}"})
        return self.handler(request)

    @property
    def api_calls(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path != "/auth/token"]

    def client(self, **kwargs) -> AirflowClient:
        return AirflowClient(
            "http://airflow.test:8080/", "svc", "pw", transport=httpx.MockTransport(self), **kwargs
        )


async def test_token_is_requested_with_json_credentials_and_reused():
    fake = FakeAirflow()
    client = fake.client()
    await client.list_dags()
    await client.list_dags()
    token_calls = [r for r in fake.requests if r.url.path == "/auth/token"]
    assert len(token_calls) == 1  # token được giữ lại
    assert json.loads(token_calls[0].content) == {"username": "svc", "password": "pw"}
    assert all(r.headers["authorization"] == "Bearer tok1" for r in fake.api_calls)
    await client.aclose()


async def test_base_url_trailing_slash_and_api_prefix():
    fake = FakeAirflow()
    client = fake.client()
    await client.list_dags()
    assert str(fake.api_calls[0].url).startswith("http://airflow.test:8080/api/v2/dags?")
    await client.aclose()


async def test_expired_token_is_refreshed_once_then_call_retried():
    def handler(req):
        if req.headers["authorization"] == "Bearer tok1":
            return httpx.Response(403, json={"detail": "Invalid JWT token"})
        return httpx.Response(200, json={"dags": [], "total_entries": 0})

    fake = FakeAirflow(handler)
    client = fake.client()
    assert await client.list_dags() == {"dags": [], "total_entries": 0}
    assert fake.issued == 2
    assert [r.headers["authorization"] for r in fake.api_calls] == ["Bearer tok1", "Bearer tok2"]
    await client.aclose()


async def test_token_refresh_does_not_loop_when_airflow_keeps_rejecting():
    fake = FakeAirflow(lambda req: httpx.Response(401, json={"detail": "nope"}))
    client = fake.client()
    with pytest.raises(AirflowUnavailable, match="tài khoản dịch vụ"):
        await client.list_dags()
    assert fake.issued == 2  # một lần đầu + một lần xin lại, rồi dừng
    await client.aclose()


async def test_service_account_rejected_is_unavailable_without_leaking_credentials():
    fake = FakeAirflow(token_status=401)
    client = fake.client()
    with pytest.raises(AirflowUnavailable) as err:
        await client.list_dags()
    assert "pw" not in str(err.value) and "svc" not in str(err.value)
    await client.aclose()


async def test_token_endpoint_5xx_is_unavailable():
    fake = FakeAirflow(token_status=500)
    client = fake.client()
    with pytest.raises(AirflowUnavailable):
        await client.list_dags()
    await client.aclose()


@pytest.mark.parametrize(
    "exc", [httpx.ConnectError("boom http://10.0.0.5:8080"), httpx.ReadTimeout("slow")]
)
async def test_network_errors_become_unavailable_without_leaking_address(exc):
    def transport(request):
        raise exc

    client = AirflowClient(
        "http://10.0.0.5:8080", "svc", "pw", transport=httpx.MockTransport(transport)
    )
    with pytest.raises(AirflowUnavailable) as err:
        await client.list_dags()
    assert "10.0.0.5" not in str(err.value)
    await client.aclose()


async def test_timeout_message_distinguishes_slow_from_down():
    def transport(request):
        raise httpx.ReadTimeout("slow")

    client = AirflowClient("http://a", "u", "p", transport=httpx.MockTransport(transport))
    with pytest.raises(AirflowUnavailable, match="hết giờ"):
        await client.list_dags()
    await client.aclose()


async def test_5xx_is_unavailable():
    fake = FakeAirflow(lambda req: httpx.Response(502, text="bad gateway"))
    client = fake.client()
    with pytest.raises(AirflowUnavailable, match="502"):
        await client.get_dag("dag_process_xco2")
    await client.aclose()


async def test_404_is_not_found_and_other_4xx_is_rejected_with_detail():
    def handler(req):
        if req.method == "GET":
            return httpx.Response(404, json={"detail": "The Dag with dag_id: `x` was not found"})
        return httpx.Response(400, json={"detail": "Invalid input for param force: 'abc'"})

    fake = FakeAirflow(handler)
    client = fake.client()
    with pytest.raises(AirflowNotFound, match="not found"):
        await client.get_dag("x")
    with pytest.raises(AirflowRejected) as err:
        await client.trigger_run("dag_process_xco2", {"force": "abc"})
    assert err.value.status_code == 400
    assert "param force" in err.value.detail
    await client.aclose()


async def test_rejected_with_non_json_body_has_empty_detail():
    fake = FakeAirflow(lambda req: httpx.Response(409, text="conflict"))
    client = fake.client()
    with pytest.raises(AirflowRejected) as err:
        await client.set_paused("d", False)
    assert err.value.detail == ""
    await client.aclose()


async def test_path_segments_are_percent_encoded():
    """`dag_run_id` thật có `+` và `:`; id do người dùng gửi không được chen `/`, `?`, `..`."""
    fake = FakeAirflow()
    client = fake.client()
    run_id = "manual__2026-12-07T08:55:53.368124+00:00"
    await client.get_run("dag_process_xco2", run_id)
    await client.list_task_instances("dag_process_xco2", run_id)
    await client.get_dag("a/b?x=1")
    paths = [r.url.raw_path.decode() for r in fake.api_calls]
    assert (
        paths[0]
        == "/api/v2/dags/dag_process_xco2/dagRuns/manual__2026-12-07T08%3A55%3A53.368124%2B00%3A00"
    )
    assert paths[1].endswith("%2B00%3A00/taskInstances")
    assert paths[2] == "/api/v2/dags/a%2Fb%3Fx%3D1"
    await client.aclose()


async def test_trigger_run_body_and_set_paused_body():
    fake = FakeAirflow()
    client = fake.client()
    await client.trigger_run("dag_process_xco2", {"start": "2026-09-01", "force": True})
    await client.trigger_run("dag_ingest_sources")
    await client.set_paused("dag_process_xco2", False)
    trigger, trigger_empty, pause = fake.api_calls
    assert (trigger.method, trigger.url.path) == ("POST", "/api/v2/dags/dag_process_xco2/dagRuns")
    assert json.loads(trigger.content) == {
        "logical_date": None,
        "conf": {"start": "2026-09-01", "force": True},
    }
    assert json.loads(trigger_empty.content) == {"logical_date": None, "conf": {}}
    assert (pause.method, json.loads(pause.content)) == ("PATCH", {"is_paused": False})
    await client.aclose()


async def test_list_runs_orders_newest_first_with_paging():
    fake = FakeAirflow()
    client = fake.client()
    await client.list_runs("dag_process_xco2", limit=5, offset=10)
    q = dict(fake.api_calls[0].url.params)
    assert q == {"order_by": "-run_after", "limit": "5", "offset": "10"}
    await client.aclose()


async def test_list_dags_filters_by_pattern():
    fake = FakeAirflow()
    client = fake.client()
    await client.list_dags(dag_id_pattern="dag_", limit=20)
    assert dict(fake.api_calls[0].url.params) == {"limit": "20", "dag_id_pattern": "dag_"}
    await client.aclose()


# ---------------------------------------------------------------- tích hợp với app
def test_from_settings_without_url_is_unavailable():
    with pytest.raises(AirflowUnavailable, match="API_AIRFLOW_URL"):
        AirflowClient.from_settings(ApiSettings())


async def test_unconfigured_airflow_gives_503_not_a_crash(make_client, dead_engine):
    async with make_client(engine=dead_engine) as client:

        @client.app.get("/api/v1/_probe_airflow")
        async def probe(airflow=Depends(deps.get_airflow)):  # type: ignore[attr-defined]
            return await airflow.list_dags()

        r = await client.get("/api/v1/_probe_airflow")
    assert r.status_code == 503
    assert "API_AIRFLOW_URL" in r.json()["detail"]


async def test_airflow_down_gives_503_through_the_app(make_client, dead_engine):
    def transport(request):
        raise httpx.ConnectError("refused")

    airflow = AirflowClient("http://a", "u", "p", transport=httpx.MockTransport(transport))
    async with make_client(engine=dead_engine, airflow=airflow) as client:

        @client.app.get("/api/v1/_probe_airflow")
        async def probe(a=Depends(deps.get_airflow)):  # type: ignore[attr-defined]
            return await a.list_dags()

        r = await client.get("/api/v1/_probe_airflow")
    assert r.status_code == 503
    assert r.json() == {"detail": "Không kết nối được Airflow"}
    await airflow.aclose()
