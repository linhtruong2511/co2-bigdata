"""Connector ERA5 (CDS) với ``cdsapi.Client`` giả: không cần mạng, không cần token."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
import requests
from tests.helpers_era5 import FakeCdsClient

from co2 import domain
from co2.ingestion.base import RemoteFile
from co2.ingestion.connectors import CdsEra5Connector, make_connector
from co2.ingestion.connectors.cds_era5 import STAGE_DIR, file_name_for
from co2.ingestion.errors import AuthenticationError, DownloadError, TransientDownloadError

TODAY = date(2026, 2, 20)


def conn(client=None, **kw):
    kw.setdefault("today", lambda: TODAY)
    kw.setdefault("sleep", lambda s: None)
    return CdsEra5Connector(client=client or FakeCdsClient(), **kw)


def files(*days):
    return [RemoteFile(file_name_for(d), d) for d in days]


# -- search -----------------------------------------------------------------------------


def test_search_one_file_per_day_without_network():
    c = CdsEra5Connector(client=object(), today=lambda: TODAY)  # client không được dùng
    out = c.search(date(2026, 1, 30), date(2026, 2, 2))
    assert [(f.name, f.day) for f in out] == [
        ("era5_sl_20260130.nc", date(2026, 1, 30)),
        ("era5_sl_20260131.nc", date(2026, 1, 31)),
        ("era5_sl_20260201.nc", date(2026, 2, 1)),
        ("era5_sl_20260202.nc", date(2026, 2, 2)),
    ]
    assert all(f.ref is None and f.size_bytes is None for f in out)


def test_search_is_cut_by_era5_latency():
    latest = TODAY - timedelta(days=domain.ERA5_LATENCY_DAYS)
    out = conn().search(latest - timedelta(days=1), TODAY)
    assert [f.day for f in out] == [latest - timedelta(days=1), latest]
    assert conn().search(TODAY - timedelta(days=2), TODAY) == []  # toàn bộ khoảng quá mới


def test_names_match_the_source_table():
    for f in conn().search(date(2026, 1, 1), date(2026, 1, 3)):
        assert domain.source_day_from_name("era5", f.name) == f.day


# -- prefetch + download ----------------------------------------------------------------


def test_prefetch_makes_one_request_per_month_and_splits_by_day(tmp_path):
    client = FakeCdsClient()
    c = conn(client)
    fs = files(date(2026, 1, 30), date(2026, 1, 31), date(2026, 2, 1))
    c.prefetch(fs, tmp_path)
    assert len(client.calls) == 2  # tháng 1 (2 ngày) và tháng 2 (1 ngày)
    (ds1, req1), (ds2, req2) = client.calls
    assert ds1 == ds2 == domain.ERA5_DATASET
    assert (req1["year"], req1["month"], req1["day"]) == (["2026"], ["01"], ["30", "31"])
    assert (req2["month"], req2["day"]) == (["02"], ["01"])
    assert req1["variable"] == list(domain.ERA5_VARIABLES) and len(req1["time"]) == 24
    assert req1["area"] == [25.0, 100.0, 5.0, 118.0]  # [Bắc, Tây, Nam, Đông]
    assert req1["data_format"] == "netcdf" and req1["product_type"] == ["reanalysis"]
    staged = sorted(p.name for p in (tmp_path / STAGE_DIR).iterdir())
    assert staged == ["era5_sl_20260130.nc", "era5_sl_20260131.nc", "era5_sl_20260201.nc"]


def test_download_returns_staged_file_and_validates(tmp_path):
    client = FakeCdsClient()
    c = conn(client)
    fs = files(date(2026, 1, 30), date(2026, 1, 31))
    c.prefetch(fs, tmp_path)
    for f in fs:
        p = c.download(f, tmp_path)
        assert p == tmp_path / f.name and p.exists()
        assert c.validate(p, f).ok
    assert len(client.calls) == 1  # download không gọi CDS thêm
    assert list((tmp_path / STAGE_DIR).iterdir()) == []  # tệp đã chuyển ra khỏi thư mục tạm


@pytest.mark.parametrize("mode", ["zip", "expver"])
def test_cds_result_formats_are_merged(tmp_path, mode):
    """CDS mới trả zip (instant + accum); lúc chuyển ERA5/ERA5T có thêm chiều expver."""
    c = conn(FakeCdsClient(mode=mode))
    f = files(date(2026, 1, 30))[0]
    c.prefetch([f], tmp_path)
    assert c.validate(c.download(f, tmp_path), f).ok


def test_download_without_prefetch_requests_that_single_day(tmp_path):
    client = FakeCdsClient()
    c = conn(client)
    f = files(date(2026, 1, 30))[0]
    p = c.download(f, tmp_path)
    assert c.validate(p, f).ok
    assert client.calls[0][1]["day"] == ["30"]


def test_prefetch_skips_days_already_staged(tmp_path):
    client = FakeCdsClient()
    c = conn(client)
    fs = files(date(2026, 1, 30))
    c.prefetch(fs, tmp_path)
    c.prefetch(fs, tmp_path)  # lần hai: đã có sẵn
    assert len(client.calls) == 1


def test_cds_not_returning_a_day_is_permanent_error(tmp_path):
    c = conn(FakeCdsClient(skip_days=[date(2026, 1, 31)]))
    fs = files(date(2026, 1, 30), date(2026, 1, 31))
    c.prefetch(fs, tmp_path)
    assert c.validate(c.download(fs[0], tmp_path), fs[0]).ok
    with pytest.raises(DownloadError, match="CDS không trả dữ liệu"):
        c.download(fs[1], tmp_path)


def test_failed_month_falls_back_to_single_day_requests(tmp_path):
    """Yêu cầu tháng lỗi vĩnh viễn → prefetch không ném lỗi; download tải riêng từng ngày."""
    client = FakeCdsClient(fail=[Exception("request is not valid")])
    c = conn(client)
    fs = files(date(2026, 1, 30), date(2026, 1, 31))
    c.prefetch(fs, tmp_path)  # lần gọi đầu hỏng, không ném
    assert len(client.calls) == 1
    p = c.download(fs[0], tmp_path)
    assert c.validate(p, fs[0]).ok
    assert client.calls[1][1]["day"] == ["30"]


def test_prefetch_retries_transient_month_failure_with_delays(tmp_path):
    client = FakeCdsClient(fail=[requests.ConnectionError("down"), TimeoutError("slow")])
    waits = []
    c = conn(client, sleep=waits.append, prefetch_delays=(5.0, 9.0, 13.0))
    fs = files(date(2026, 1, 30))
    c.prefetch(fs, tmp_path)
    assert len(client.calls) == 3 and waits == [5.0, 9.0]
    assert c.validate(c.download(fs[0], tmp_path), fs[0]).ok
    assert len(client.calls) == 3  # đã có sẵn nhờ lần thử thứ 3


# -- phân loại lỗi ----------------------------------------------------------------------


def _http_error(code):
    e = requests.HTTPError(f"HTTP {code}")
    e.response = type("R", (), {"status_code": code})()
    return e


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (_http_error(401), AuthenticationError),
        (_http_error(403), AuthenticationError),
        (
            Exception("Client error: 403 Forbidden - required licences not accepted"),
            AuthenticationError,
        ),
        (Exception("Invalid token"), AuthenticationError),
        (_http_error(429), TransientDownloadError),
        (_http_error(503), TransientDownloadError),
        (requests.ConnectionError("down"), TransientDownloadError),
        (TimeoutError("timed out"), TransientDownloadError),
        (Exception("503 Service Unavailable"), TransientDownloadError),
        (_http_error(404), DownloadError),
        (Exception("the request you have submitted is not valid"), DownloadError),
    ],
)
def test_error_classification_on_download(tmp_path, exc, expected):
    c = conn(FakeCdsClient(fail=[exc]))
    with pytest.raises(expected):
        c.download(files(date(2026, 1, 30))[0], tmp_path)


def test_auth_error_in_prefetch_propagates_so_the_run_stops(tmp_path):
    c = conn(FakeCdsClient(fail=[_http_error(401)]))
    with pytest.raises(AuthenticationError, match="CDSAPI_KEY"):
        c.prefetch(files(date(2026, 1, 30)), tmp_path)


def test_missing_token_is_auth_error_without_import_or_network(monkeypatch, tmp_path):
    monkeypatch.delenv("CDSAPI_KEY", raising=False)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))  # không có ~/.cdsapirc
    c = CdsEra5Connector(today=lambda: TODAY)
    with pytest.raises(AuthenticationError, match="CDSAPI_KEY"):
        c.prefetch(files(date(2026, 1, 30)), tmp_path)
    assert c.search(date(2026, 1, 1), date(2026, 1, 2))  # search không cần token


def test_make_connector_builds_cds_connector():
    assert isinstance(make_connector("era5"), CdsEra5Connector)
    assert isinstance(make_connector("era5", version="v1"), CdsEra5Connector)
    with pytest.raises(ValueError, match="không có phiên bản"):
        make_connector("era5", version="2")
