"""Connector Earthdata với ``earthaccess`` giả (không cần mạng, không cần tài khoản)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("earthaccess")
from earthaccess import exceptions as ex

from co2.ingestion.connectors.earthdata import EarthdataConnector
from co2.ingestion.errors import (
    AuthenticationError,
    DownloadError,
    TransientDownloadError,
)

BASE = "https://data.gesdisc.earthdata.nasa.gov/data/OCO2_DATA/OCO2_L2_Lite_FP.11.3r"


class FakeGranule(dict):
    def __init__(self, name, links=None, archive=None):
        super().__init__(
            umm={"DataGranule": {"ArchiveAndDistributionInformation": archive}}
            if archive is not None
            else {}
        )
        self._links = links if links is not None else [f"{BASE}/2026/{name}"]

    def data_links(self):
        return self._links


def lite(day: str, proc="260529211516s"):
    return f"oco2_LtCO2_{day}_B11300Ar_{proc}.nc4"


class FakeEA:
    """Thay module earthaccess: ghi lại lời gọi, kịch bản hóa kết quả."""

    def __init__(self, granules=(), login_result=True, login_exc=None, download=None):
        self.granules = list(granules)
        self.login_result = login_result
        self.login_exc = login_exc
        self.download_impl = download
        self.search_kwargs = None
        self.login_calls = 0

    def login(self, strategy="all"):
        self.login_calls += 1
        if self.login_exc:
            raise self.login_exc
        return type("Auth", (), {"authenticated": self.login_result})()

    def search_data(self, **kw):
        self.search_kwargs = kw
        return self.granules

    def download(self, granules, local_path):
        return self.download_impl(granules, local_path)


@pytest.fixture(autouse=True)
def creds(monkeypatch):
    monkeypatch.setenv("EARTHDATA_USERNAME", "u")
    monkeypatch.setenv("EARTHDATA_PASSWORD", "p")
    monkeypatch.delenv("EARTHDATA_TOKEN", raising=False)


# -- đăng nhập -------------------------------------------------------------------------


def test_missing_credentials_is_auth_error_without_calling_earthaccess(monkeypatch):
    monkeypatch.delenv("EARTHDATA_USERNAME")
    monkeypatch.delenv("EARTHDATA_PASSWORD")
    ea = FakeEA()
    with pytest.raises(AuthenticationError, match="thiếu"):
        EarthdataConnector(client=ea).search(date(2026, 1, 1), date(2026, 1, 2))
    assert ea.login_calls == 0


def test_token_alone_is_enough(monkeypatch):
    monkeypatch.delenv("EARTHDATA_USERNAME")
    monkeypatch.delenv("EARTHDATA_PASSWORD")
    monkeypatch.setenv("EARTHDATA_TOKEN", "t")
    EarthdataConnector(client=FakeEA()).search(date(2026, 1, 1), date(2026, 1, 2))


def test_unauthenticated_result_is_auth_error():
    with pytest.raises(AuthenticationError):
        EarthdataConnector(client=FakeEA(login_result=False)).search(
            date(2026, 1, 1), date(2026, 1, 2)
        )


def test_login_failure_exception_is_auth_error():
    ea = FakeEA(login_exc=ex.LoginAttemptFailure("bad password"))
    with pytest.raises(AuthenticationError, match="bad password"):
        EarthdataConnector(client=ea).search(date(2026, 1, 1), date(2026, 1, 2))


def test_login_network_error_is_transient():
    import requests

    ea = FakeEA(login_exc=requests.ConnectionError("down"))
    with pytest.raises(TransientDownloadError):
        EarthdataConnector(client=ea).search(date(2026, 1, 1), date(2026, 1, 2))


def test_logs_in_only_once():
    ea = FakeEA()
    c = EarthdataConnector(client=ea)
    c.search(date(2026, 1, 1), date(2026, 1, 2))
    c.search(date(2026, 1, 1), date(2026, 1, 2))
    assert ea.login_calls == 1


# -- search ----------------------------------------------------------------------------


def test_search_passes_aoi_and_extends_temporal_end_by_one_day():
    ea = FakeEA()
    EarthdataConnector(client=ea, concept_id="C123").search(date(2026, 9, 1), date(2026, 9, 3))
    kw = ea.search_kwargs
    assert kw["concept_id"] == "C123"
    assert kw["temporal"] == ("2026-09-01", "2026-09-04")  # không bỏ sót ngày 09-03
    assert kw["bounding_box"] == (100.0, 5.0, 118.0, 25.0)


def test_search_filters_by_day_sorts_and_derives_day_from_name():
    gs = [
        FakeGranule(lite("260903")),
        FakeGranule(lite("260901")),
        FakeGranule(lite("260904")),  # ngoài khoảng (do temporal rộng thêm 1 ngày)
        FakeGranule(lite("260831")),
    ]
    out = EarthdataConnector(client=FakeEA(gs)).search(date(2026, 9, 1), date(2026, 9, 3))
    assert [(f.day, f.name) for f in out] == [
        (date(2026, 9, 1), lite("260901")),
        (date(2026, 9, 3), lite("260903")),
    ]
    assert out[0].ref is gs[1]


def test_search_skips_granules_without_data_link_or_bad_name():
    gs = [
        FakeGranule("x", links=[f"{BASE}/readme.pdf"]),
        FakeGranule("x", links=[]),
        FakeGranule("foo.nc4", links=[f"{BASE}/foo.nc4"]),
        FakeGranule(lite("260902")),
    ]
    out = EarthdataConnector(client=FakeEA(gs)).search(date(2026, 9, 1), date(2026, 9, 3))
    assert [f.name for f in out] == [lite("260902")]


def test_search_strips_query_string_from_link():
    g = FakeGranule("x", links=[f"{BASE}/{lite('260902')}?token=abc"])
    out = EarthdataConnector(client=FakeEA([g])).search(date(2026, 9, 1), date(2026, 9, 3))
    assert out[0].name == lite("260902")


def test_search_deduplicates_same_name():
    gs = [FakeGranule(lite("260902")), FakeGranule(lite("260902"))]
    out = EarthdataConnector(client=FakeEA(gs)).search(date(2026, 9, 1), date(2026, 9, 3))
    assert len(out) == 1


def test_search_reads_published_size_and_only_sha256():
    name = lite("260902")
    archive = [
        {"Name": name, "SizeInBytes": 1234, "Checksum": {"Algorithm": "SHA-256", "Value": "AB12"}}
    ]
    f = EarthdataConnector(client=FakeEA([FakeGranule(name, archive=archive)])).search(
        date(2026, 9, 1), date(2026, 9, 3)
    )[0]
    assert (f.size_bytes, f.checksum) == (1234, "ab12")

    archive = [{"Name": name, "Checksum": {"Algorithm": "MD5", "Value": "AB12"}}]
    f = EarthdataConnector(client=FakeEA([FakeGranule(name, archive=archive)])).search(
        date(2026, 9, 1), date(2026, 9, 3)
    )[0]
    assert (f.size_bytes, f.checksum) == (None, None)  # MD5: bỏ, không đối chiếu SHA-256


def test_search_reads_size_from_real_umm_shape():
    # Dạng thật của GES DISC: Name "Not provided", Size tính MiB, không có checksum
    name = lite("260911")
    archive = [{"Name": "Not provided", "Size": 57.903281211853, "SizeUnit": "MB"}]
    f = EarthdataConnector(client=FakeEA([FakeGranule(name, archive=archive)])).search(
        date(2026, 9, 11), date(2026, 9, 11)
    )[0]
    assert (f.size_bytes, f.checksum) == (60715991, None)  # khớp tệp thật đã tải


def test_search_ignores_ambiguous_umm_entries():
    name = lite("260911")
    archive = [{"Name": "a", "SizeInBytes": 1}, {"Name": "b", "SizeInBytes": 2}]
    f = EarthdataConnector(client=FakeEA([FakeGranule(name, archive=archive)])).search(
        date(2026, 9, 11), date(2026, 9, 11)
    )[0]
    assert f.size_bytes is None


def test_search_without_umm_info_is_fine():
    f = EarthdataConnector(client=FakeEA([FakeGranule(lite("260902"))])).search(
        date(2026, 9, 1), date(2026, 9, 3)
    )[0]
    assert (f.size_bytes, f.checksum) == (None, None)


def _http_error(code):
    import requests

    r = requests.Response()
    r.status_code = code
    return requests.HTTPError(f"HTTP {code}", response=r)


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        # Thực tế quan sát: token sai → login "thành công", search_data ném RuntimeError(thân CMR)
        (RuntimeError('{"errors":["Token does not exist"]}'), AuthenticationError),
        (RuntimeError('{"errors":["Token has expired"]}'), AuthenticationError),
        (RuntimeError("401 Unauthorized"), AuthenticationError),
        (_http_error(401), AuthenticationError),
        (_http_error(403), AuthenticationError),
        (_http_error(503), TransientDownloadError),
        (_http_error(429), TransientDownloadError),
        (_http_error(400), DownloadError),
        (ex.ServiceOutage("bảo trì"), TransientDownloadError),
        (RuntimeError("lỗi lạ không liên quan"), DownloadError),
    ],
)
def test_search_errors_are_classified_by_kind(exc, expected):
    class Boom(FakeEA):
        def search_data(self, **kw):
            raise exc

    with pytest.raises(expected):
        EarthdataConnector(client=Boom()).search(date(2026, 9, 1), date(2026, 9, 3))


def test_search_errors_are_classified():
    class Boom(FakeEA):
        def search_data(self, **kw):
            raise ex.ServiceOutage("maintenance")

    with pytest.raises(TransientDownloadError):
        EarthdataConnector(client=Boom()).search(date(2026, 9, 1), date(2026, 9, 3))


# -- download --------------------------------------------------------------------------


def _remote(c):
    return c.search(date(2026, 9, 1), date(2026, 9, 3))[0]


def _conn(download):
    return EarthdataConnector(client=FakeEA([FakeGranule(lite("260902"))], download=download))


def test_download_returns_path(tmp_path):
    def dl(gs, d):
        p = Path(d) / lite("260902")
        p.write_bytes(b"data")
        return [p]

    c = _conn(dl)
    p = c.download(_remote(c), tmp_path / "sub")
    assert p.read_bytes() == b"data" and p.parent == tmp_path / "sub"


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (ex.EulaNotAccepted("Eula Acceptance Failure for x"), AuthenticationError),
        (ex.DownloadFailure("Download failed for x. Status code: 401"), AuthenticationError),
        (ex.DownloadFailure("Download failed for x. Status code: 403"), AuthenticationError),
        (ex.DownloadFailure("Download failed for x. Status code: 404"), DownloadError),
        (ex.DownloadFailure("Download failed for x. Status code: 429"), TransientDownloadError),
        (ex.DownloadFailure("Download failed for x. Status code: 503"), TransientDownloadError),
        (ex.DownloadFailure("không rõ mã"), TransientDownloadError),
        (ex.ServiceOutage("bảo trì"), TransientDownloadError),
        (ConnectionResetError("reset"), TransientDownloadError),
        (ValueError("lạ"), DownloadError),
    ],
)
def test_download_errors_are_classified(tmp_path, exc, expected):
    def dl(gs, d):
        raise exc

    c = _conn(dl)
    with pytest.raises(expected):
        c.download(_remote(c), tmp_path)


def test_requests_timeout_is_transient(tmp_path):
    import requests

    def dl(gs, d):
        raise requests.Timeout("slow")

    c = _conn(dl)
    with pytest.raises(TransientDownloadError):
        c.download(_remote(c), tmp_path)


@pytest.mark.parametrize("result", [[], None])
def test_download_empty_result_is_transient(tmp_path, result):
    c = _conn(lambda gs, d: result)
    with pytest.raises(TransientDownloadError):
        c.download(_remote(c), tmp_path)


def test_download_zero_byte_file_is_transient(tmp_path):
    def dl(gs, d):
        p = Path(d) / "x.nc4"
        p.write_bytes(b"")
        return [p]

    c = _conn(dl)
    with pytest.raises(TransientDownloadError):
        c.download(_remote(c), tmp_path)


def test_validate_delegates_to_validate_lite(tmp_path, make_lite_file):
    p = make_lite_file(tmp_path / lite("260101"), day=date(2026, 1, 1))
    c = EarthdataConnector(client=FakeEA([FakeGranule(lite("260101"))]))
    f = c.search(date(2026, 1, 1), date(2026, 1, 1))[0]
    v = c.validate(p, f)
    assert v.ok and v.info.n_aoi == 4
    wrong_day = type(f)(f.name, date(2026, 2, 2))
    assert not c.validate(p, wrong_day).ok  # dữ liệu không thuộc ngày khai báo


# -- đơn vị Size theo nguồn (đối chiếu tệp thật, 2026-12-10) ---------------------------------


def test_acos_umm_size_is_decimal_mb_with_tolerance():
    """ACOS công bố ``Size`` theo MB thập phân (1,245184 MB ↔ tệp 1 245 184 byte), khác OCO-2 (MiB)."""
    from datetime import date

    name = "acos_LtCO2_261030_v300301_B11.0_261106175421c.nc4"
    g = FakeGranule(
        name,
        links=[f"https://data.gesdisc.earthdata.nasa.gov/data/ACOS_L2_Lite_FP.11.0/2026/10/{name}"],
        archive=[{"Name": "Not provided", "Size": 1.245184, "SizeUnit": "MB"}],
    )
    [f] = EarthdataConnector(source="acos", client=FakeEA([g])).search(
        date(2026, 10, 30), date(2026, 10, 30)
    )
    assert (f.size_bytes, f.size_tolerance) == (1245184, 16)
    # cùng giá trị mà đọc theo MiB (OCO-2) sẽ ra 1 305 670 byte: sai 5% so với tệp thật
    from co2.ingestion.connectors.earthdata import _umm_file_info

    assert _umm_file_info(g, name)[0] == 1305670


def test_oco3_umm_size_is_mib_exact():
    from datetime import date

    name = "oco3_LtCO2_261031_B11080Ar_261203184149s.nc4"
    g = FakeGranule(
        name,
        links=[f"https://data.gesdisc.earthdata.nasa.gov/data/OCO3_L2_Lite_FP.11r/2026/{name}"],
        archive=[{"Name": "Not provided", "Size": 58.2315301895142, "SizeUnit": "MB"}],
    )
    [f] = EarthdataConnector(source="oco3", client=FakeEA([g])).search(
        date(2026, 10, 31), date(2026, 10, 31)
    )
    assert (f.size_bytes, f.size_tolerance) == (round(58.2315301895142 * 2**20), 0)
