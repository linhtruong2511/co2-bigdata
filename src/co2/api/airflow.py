"""Client Airflow REST (`/api/v2`) cho các endpoint pipeline của API (U2.8).

Chỉ dùng `httpx.AsyncClient`, không import Airflow. Cách xác thực lấy từ spike U2.7 (Airflow
3.3.2, SimpleAuthManager; xem `docs/session.md`): xin token ở `POST {url}/auth/token` bằng JSON
`{"username", "password"}` rồi gửi `Authorization: Bearer`. Token được giữ lại dùng chung; gặp 401/403
thì xin lại đúng một lần rồi gọi lại (token hết hạn, hoặc Airflow khởi động lại với khóa mới).

Phân loại lỗi (router đổi thành mã HTTP):

- `AirflowUnavailable` – không kết nối được, hết giờ, Airflow trả 5xx, hoặc không đăng nhập được
  bằng tài khoản dịch vụ → 503. Thông báo không chứa địa chỉ nội bộ, tên tài khoản hay token.
- `AirflowNotFound` – 404 (DAG/run không tồn tại).
- `AirflowRejected` – Airflow từ chối yêu cầu (400/409/422), ví dụ `conf` sai kiểu `Param` của DAG.

Không retry: lệnh tạo run không idempotent, còn lệnh đọc thì người dùng bấm lại được.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import quote

import httpx

from co2.api.config import ApiSettings

log = logging.getLogger(__name__)

API_PATH = "/api/v2"


class AirflowError(Exception):
    """Gốc của mọi lỗi từ client này."""


class AirflowUnavailable(AirflowError):
    """Airflow không dùng được (mạng, hết giờ, 5xx, hoặc từ chối tài khoản dịch vụ)."""


class AirflowNotFound(AirflowError):
    """Airflow trả 404."""


class AirflowRejected(AirflowError):
    """Airflow từ chối yêu cầu (4xx khác). `detail` là lý do Airflow nêu (có thể trống)."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(f"Airflow từ chối yêu cầu ({status_code}): {detail}")
        self.status_code = status_code
        self.detail = detail


def _path(*parts: str) -> str:
    """Ghép đường dẫn, mã hóa từng phần: `dag_run_id` có dấu `+` và `:` (ví dụ
    `manual__2026-12-07T08:55:53+00:00`) và phần do người dùng gửi lên không được chen `/`, `?`."""
    return API_PATH + "".join("/" + quote(p, safe="") for p in parts)


def _detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail", "")
    except (ValueError, AttributeError):
        return ""
    return detail if isinstance(detail, str) else str(detail)


class AirflowClient:
    """Một client dùng chung cho cả ứng dụng (giữ kết nối và token). Đóng bằng `aclose()`."""

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        *,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._username = username
        self._password = password
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=timeout_s, transport=transport
        )
        self._token: str | None = None
        self._token_lock = asyncio.Lock()

    @classmethod
    def from_settings(cls, settings: ApiSettings) -> AirflowClient:
        if not settings.airflow_url:
            raise AirflowUnavailable("Chưa cấu hình Airflow (API_AIRFLOW_URL)")
        return cls(
            settings.airflow_url,
            settings.airflow_username,
            settings.airflow_password,
            timeout_s=settings.airflow_timeout_s,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ xác thực và gửi yêu cầu
    async def _get_token(self, *, stale: str | None = None) -> str:
        """Token hiện có; `stale` là token vừa bị từ chối (chỉ xin lại nếu chưa ai xin lại hộ)."""
        async with self._token_lock:
            if self._token is not None and self._token != stale:
                return self._token
            try:
                response = await self._http.post(
                    "/auth/token",
                    json={"username": self._username, "password": self._password},
                )
            except httpx.HTTPError as exc:
                raise self._unreachable(exc) from None
            if response.status_code >= 500:
                raise AirflowUnavailable(f"Airflow lỗi khi cấp token ({response.status_code})")
            if response.status_code not in (200, 201):
                # Tài khoản dịch vụ sai là lỗi cấu hình phía ta, không phải lỗi của người dùng
                log.error("Airflow từ chối tài khoản dịch vụ (HTTP %s)", response.status_code)
                raise AirflowUnavailable("Airflow từ chối tài khoản dịch vụ của API")
            token = response.json().get("access_token")
            if not token:
                raise AirflowUnavailable("Airflow không trả access_token")
            self._token = token
            return token

    @staticmethod
    def _unreachable(exc: httpx.HTTPError) -> AirflowUnavailable:
        # Chỉ ghi tên loại lỗi: thông điệp của httpx có thể chứa địa chỉ nội bộ
        log.warning("Airflow không truy cập được: %s", type(exc).__name__)
        if isinstance(exc, httpx.TimeoutException):
            return AirflowUnavailable("Airflow không phản hồi kịp (hết giờ)")
        return AirflowUnavailable("Không kết nối được Airflow")

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
    ) -> Any:
        token = await self._get_token()
        for attempt in (1, 2):
            try:
                response = await self._http.request(
                    method,
                    path,
                    params=params,
                    json=json,
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.HTTPError as exc:
                raise self._unreachable(exc) from None
            if response.status_code in (401, 403) and attempt == 1:
                token = await self._get_token(stale=token)
                continue
            break
        status = response.status_code
        if status in (401, 403):
            log.error("Airflow vẫn từ chối token vừa cấp (HTTP %s)", status)
            raise AirflowUnavailable("Airflow từ chối tài khoản dịch vụ của API")
        if status >= 500:
            log.warning("Airflow trả HTTP %s cho %s %s", status, method, path)
            raise AirflowUnavailable(f"Airflow lỗi ({status})")
        if status == 404:
            raise AirflowNotFound(_detail(response) or "Không tìm thấy")
        if status >= 400:
            raise AirflowRejected(status, _detail(response))
        return response.json()

    async def health(self) -> dict:
        """`GET /api/v2/monitor/health`: trạng thái metadatabase, scheduler, dag-processor, triggerer. Endpoint
        này **công khai** ở Airflow 3.3.2 (đã kiểm: không token vẫn 200), nên không xin token; vì thế một Airflow
        sống nhưng từ chối tài khoản dịch vụ vẫn báo "sống" ở đây (lệnh điều khiển mới báo 503)."""
        try:
            response = await self._http.get(_path("monitor", "health"))
        except httpx.HTTPError as exc:
            raise self._unreachable(exc) from None
        if response.status_code != 200:
            raise AirflowUnavailable(f"Airflow trả HTTP {response.status_code} cho health")
        return response.json()

    # ------------------------------------------------------------------ thao tác (U2.9–U2.13)
    async def list_dags(self, *, dag_id_pattern: str | None = None, limit: int = 100) -> dict:
        """`{"dags": [...], "total_entries": n}`. Rỗng cho đến khi dag-processor quét xong DAG."""
        params: dict[str, Any] = {"limit": limit}
        if dag_id_pattern:
            params["dag_id_pattern"] = dag_id_pattern
        return await self._request("GET", _path("dags"), params=params)

    async def get_dag(self, dag_id: str) -> dict:
        return await self._request("GET", _path("dags", dag_id))

    async def set_paused(self, dag_id: str, paused: bool) -> dict:
        return await self._request("PATCH", _path("dags", dag_id), json={"is_paused": paused})

    async def list_runs(self, dag_id: str, *, limit: int = 20, offset: int = 0) -> dict:
        """Run mới nhất trước. `{"dag_runs": [...], "total_entries": n}`."""
        params = {"order_by": "-run_after", "limit": limit, "offset": offset}
        return await self._request("GET", _path("dags", dag_id, "dagRuns"), params=params)

    async def get_run(self, dag_id: str, run_id: str) -> dict:
        return await self._request("GET", _path("dags", dag_id, "dagRuns", run_id))

    async def trigger_run(self, dag_id: str, conf: dict[str, Any] | None = None) -> dict:
        """Tạo run thủ công (`logical_date` null, `run_type` manual). Airflow trả 200 và run ở
        trạng thái `queued`; `conf` sai kiểu `Param` của DAG → `AirflowRejected` (400)."""
        body = {"logical_date": None, "conf": conf or {}}
        return await self._request("POST", _path("dags", dag_id, "dagRuns"), json=body)

    async def list_task_instances(self, dag_id: str, run_id: str) -> dict:
        return await self._request("GET", _path("dags", dag_id, "dagRuns", run_id, "taskInstances"))
