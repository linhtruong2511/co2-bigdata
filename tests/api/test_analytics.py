"""U1.13–U1.18 – endpoint `metadata`, `stats`, `timeseries`, `histogram`, `points`.

Mỗi kết quả được đối chiếu với tính trực tiếp bằng pandas/numpy trên cùng dữ liệu (fixture
`soundings`: 600 sounding, 6 tệp ngày; tháng tính theo `file_day`). Không cần Docker.
"""

from __future__ import annotations

import duckdb
import numpy as np
import pandas as pd
import pytest

from co2.api import lake as lake_mod
from co2.api.analytics import make_filters
from co2.api.config import ApiSettings
from co2.api.lake import FilterError, Lake
from co2.storage.config import S3Settings

pytestmark = pytest.mark.anyio


def select(
    df: pd.DataFrame,
    *,
    source=None,
    month=None,
    year=None,
    bbox=None,
    min_xco2=None,
    max_xco2=None,
) -> pd.DataFrame:
    """Đối chiếu độc lập với SQL: lọc bằng pandas."""
    out = df
    if source is not None:
        out = out[out.source.isin(source)]
    fd = pd.to_datetime(out.file_day)
    if year is not None:
        out = out[fd.dt.year == year]
        fd = fd[out.index]
    if month is not None:
        out = out[fd.dt.month.isin(month)]
    if bbox is not None:
        lon0, lat0, lon1, lat1 = bbox
        out = out[out.lon.between(lon0, lon1) & out.lat.between(lat0, lat1)]
    if min_xco2 is not None:
        out = out[out.xco2.astype("float64") >= min_xco2]
    if max_xco2 is not None:
        out = out[out.xco2.astype("float64") <= max_xco2]
    return out


async def get(client, path: str, **params):
    return await client.get(f"/api/v1/{path}", params=params)


# ---------------------------------------------------------------- U1.13: bộ lọc dùng chung
def test_make_filters_normalizes_satellites():
    f = make_filters(satellites=["OCO2, gosat2", "oco2", " "])
    assert f.satellites == ("oco2", "gosat2")


def test_make_filters_partial_corners_open_the_other_side():
    f = make_filters(min_lat=10, max_lat=20)
    assert f.bbox == (-180.0, 10.0, 180.0, 20.0)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"month": "13"},
        {"month": "Q9"},
        {"bbox": "1,2,3"},
        {"bbox": "100,5,118,25", "min_lat": 5},  # không dùng cả hai
        {"min_lat": 30, "max_lat": 20},
        {"min_lon": 200},
        {"min_xco2": 430, "max_xco2": 400},
        {"satellites": ["../etc"]},
        {"satellites": ["a b"]},
    ],
)
def test_make_filters_rejects_bad_input(kwargs):
    with pytest.raises(FilterError):
        make_filters(**kwargs)


@pytest.mark.parametrize(
    "path,params",
    [
        ("stats", {"month": "13"}),
        ("stats", {"month": "abc"}),
        ("stats", {"year": 1500}),
        ("stats", {"year": "abc"}),
        ("stats", {"bbox": "1,2,3"}),
        ("stats", {"bbox": "100,5,118,25", "min_lat": 5}),
        ("stats", {"min_lat": 30, "max_lat": 20}),
        ("stats", {"min_lat": -91}),
        ("stats", {"min_xco2": 430, "max_xco2": 400}),
        ("stats", {"satellites": "../x"}),
        ("timeseries", {"month": "13"}),
        ("histogram", {"month": "13"}),
        ("points", {"month": "13"}),
    ],
)
async def test_bad_filters_are_422_on_every_endpoint(lake_client, path, params):
    r = await get(lake_client, path, **params)
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------- U1.14: metadata
async def test_metadata(lake_client):
    r = await get(lake_client, "metadata")
    assert r.status_code == 200
    assert r.json() == {
        "satellites": ["GOSAT2", "OCO2"],
        "available_years": [2026],
        "timeline": [
            {"satellite": "GOSAT2", "year": 2026, "months": ["09"]},
            {"satellite": "OCO2", "year": 2026, "months": ["01", "09"]},
        ],
        # tháng MỚI NHẤT có dữ liệu (không cứng 2023-02 như legacy)
        "default_selection": {"satellite": "OCO2", "year": 2026, "month": "09"},
    }


async def test_metadata_of_empty_lake(make_client, dead_engine, tmp_path):
    async with make_client(engine=dead_engine, lake=Lake(root=tmp_path)) as c:
        body = (await get(c, "metadata")).json()
    assert body == {
        "satellites": [],
        "available_years": [],
        "timeline": [],
        "default_selection": None,
    }


async def test_metadata_default_follows_newest_month(lake_client, soundings):
    # thêm tháng 12/2026 vào kho; hết hạn cache bằng cách làm mới danh mục
    src = (
        soundings.root / "processed/soundings/source=oco2/year=2026/month=09/part-20260913.parquet"
    )
    dst = soundings.root / "processed/soundings/source=oco2/year=2026/month=12"
    dst.mkdir(parents=True)
    dst.joinpath("part-20261201.parquet").write_bytes(src.read_bytes())
    lake_client.app.state.lake.invalidate_catalog()
    body = (await get(lake_client, "metadata")).json()
    assert body["default_selection"] == {"satellite": "OCO2", "year": 2026, "month": "12"}


# ---------------------------------------------------------------- U1.15: stats
def _expected_stats(sub: pd.DataFrame) -> dict:
    x = sub.xco2.astype("float64").to_numpy()
    return {
        "total_soundings": len(x),
        "mean_xco2": float(np.mean(x)),
        "stddev_xco2": float(np.std(x, ddof=1)),
        "min_xco2": float(np.min(x)),
        "max_xco2": float(np.max(x)),
        "median_xco2": float(np.median(x)),
    }


def _assert_stats(body: dict, sub: pd.DataFrame):
    exp = _expected_stats(sub)
    assert body["total_soundings"] == exp["total_soundings"]
    assert body["min_xco2"] == round(exp["min_xco2"], 2)
    assert body["max_xco2"] == round(exp["max_xco2"], 2)
    for key in ("mean_xco2", "stddev_xco2", "median_xco2"):
        assert body[key] == pytest.approx(exp[key], abs=0.011), key


async def test_stats_everything(lake_client, soundings):
    r = await get(lake_client, "stats")
    assert r.status_code == 200
    _assert_stats(r.json(), soundings.df)


@pytest.mark.parametrize(
    "params,kw",
    [
        ({"satellites": "OCO2"}, {"source": ["oco2"]}),
        ({"satellites": "oco2,GOSAT2"}, {"source": ["oco2", "gosat2"]}),
        ({"satellite": "gosat2"}, {"source": ["gosat2"]}),
        ({"satellites": "OCO2", "year": 2026, "month": "09"}, {"source": ["oco2"], "month": [9]}),
        ({"satellites": "OCO2", "month": "9"}, {"source": ["oco2"], "month": [9]}),
        ({"satellites": "OCO2", "month": "Q1"}, {"source": ["oco2"], "month": [1, 2, 3]}),
        ({"month": "Q3"}, {"month": [7, 8, 9]}),
        ({"month": "all"}, {}),
        (
            {"satellites": "OCO2", "bbox": "104,10,110,20"},
            {"source": ["oco2"], "bbox": (104, 10, 110, 20)},
        ),
        (
            {"min_lat": 10, "max_lat": 20, "min_lon": 104, "max_lon": 110},
            {"bbox": (104, 10, 110, 20)},
        ),
        ({"min_lat": 15}, {"bbox": (-180, 15, 180, 90)}),
        ({"min_xco2": 410, "max_xco2": 420}, {"min_xco2": 410, "max_xco2": 420}),
        (
            {"satellites": "OCO2", "month": "09", "bbox": "100,5,112,18", "min_xco2": 405},
            {"source": ["oco2"], "month": [9], "bbox": (100, 5, 112, 18), "min_xco2": 405},
        ),
    ],
)
async def test_stats_matches_pandas(lake_client, soundings, params, kw):
    r = await get(lake_client, "stats", **params)
    assert r.status_code == 200, r.text
    sub = select(soundings.df, **kw)
    assert len(sub) > 0  # tổ hợp trong bảng này đều phải có dữ liệu, không thì test vô nghĩa
    _assert_stats(r.json(), sub)


async def test_stats_month_follows_file_day_not_sounding_time(lake_client, soundings):
    # tệp 2026-09-01 có một sounding lúc 23:59:59 ngày 31/8: vẫn thuộc tháng 9
    r = await get(lake_client, "stats", satellites="OCO2", month="09", min_xco2=0)
    assert r.json()["total_soundings"] == 300
    r = await get(lake_client, "stats", satellites="OCO2", month="08")
    assert r.json()["total_soundings"] == 0


async def test_stats_quality_flag_param_is_ignored(lake_client, soundings):
    a = (await get(lake_client, "stats")).json()
    b = (await get(lake_client, "stats", quality_flag=0)).json()
    assert a == b


@pytest.mark.parametrize(
    "params",
    [
        {"year": 2025},  # năm không có tháng nào
        {"satellites": "OCO2", "month": "05"},  # tháng không có
        {"satellites": "NOPE"},  # nguồn không có
        {"bbox": "0,-10,1,-9"},  # có tệp nhưng không điểm nào trong hộp
    ],
)
async def test_stats_without_data_returns_zeros(lake_client, params):
    r = await get(lake_client, "stats", **params)
    assert r.status_code == 200
    assert r.json() == {
        "total_soundings": 0,
        "mean_xco2": 0.0,
        "stddev_xco2": 0.0,
        "min_xco2": 0.0,
        "max_xco2": 0.0,
        "median_xco2": 0.0,
    }


async def test_stats_of_single_sounding_has_zero_stddev(lake_client, soundings):
    one = soundings.df.iloc[0]
    eps = 1e-6
    r = await get(
        lake_client,
        "stats",
        bbox=f"{one.lon - eps},{one.lat - eps},{one.lon + eps},{one.lat + eps}",
        satellites=one.source,
    )
    body = r.json()
    assert body["total_soundings"] == 1
    assert body["stddev_xco2"] == 0.0  # stddev_samp của 1 dòng là NULL → 0
    assert body["mean_xco2"] == round(float(one.xco2), 2)


async def test_stats_is_503_when_lake_is_unreachable(make_client, dead_engine, monkeypatch):
    # Nối thật vào cổng chết mất ~9 s trên Windows (không cài đặt DuckDB nào rút ngắn được), nên cho
    # con trỏ ném đúng lỗi mà DuckDB ném khi không nối được: vẫn kiểm tra IOException → 503, không lộ khóa.
    class DeadCursor:
        def execute(self, *a, **k):
            raise duckdb.IOException(
                "IO Error: Could not connect to server error for HTTP GET to 'http://127.0.0.1:1/processed/'"
            )

        def close(self):
            pass

    monkeypatch.setattr(lake_mod.Lake, "_cursor", lambda self: DeadCursor())
    dead_s3 = S3Settings("http://127.0.0.1:1", "ak-secret", "sk-secret", "r1")
    lk = Lake(dead_s3)
    try:
        async with make_client(engine=dead_engine, lake=lk) as c:
            r = await get(c, "stats")
    finally:
        lk.close()
    assert r.status_code == 503
    assert "sk-secret" not in r.text and "ak-secret" not in r.text


# ---------------------------------------------------------------- U1.16: timeseries
async def test_timeseries_matches_pandas(lake_client, soundings):
    r = await get(lake_client, "timeseries")
    assert r.status_code == 200
    got = r.json()
    df = soundings.df.assign(
        y=lambda d: pd.to_datetime(d.file_day).dt.year,
        m=lambda d: pd.to_datetime(d.file_day).dt.month,
        sat=lambda d: d.source.str.upper(),
    )
    exp = (
        df.assign(x=df.xco2.astype("float64"))
        .groupby(["y", "m", "sat"])
        .agg(mean=("x", "mean"), count=("x", "size"))
        .reset_index()
        .sort_values(["y", "m", "sat"])
    )
    assert [(g["year"], g["month"], g["satellite"], g["count"]) for g in got] == [
        (int(r_.y), f"{int(r_.m):02d}", r_.sat, int(r_["count"])) for _, r_ in exp.iterrows()
    ]
    for g, (_, r_) in zip(got, exp.iterrows(), strict=True):
        assert g["mean_xco2"] == pytest.approx(r_["mean"], abs=0.011)
    # sounding 23:59:59 ngày 31/8 được tính vào tháng 9 (theo ngày của tệp)
    sep = next(g for g in got if g["satellite"] == "OCO2" and g["month"] == "09")
    assert sep["count"] == 300


async def test_timeseries_filters(lake_client, soundings):
    r = await get(lake_client, "timeseries", satellites="OCO2", month="Q1", bbox="100,5,112,18")
    got = r.json()
    sub = select(soundings.df, source=["oco2"], month=[1, 2, 3], bbox=(100, 5, 112, 18))
    assert [(g["year"], g["month"], g["satellite"]) for g in got] == [(2026, "01", "OCO2")]
    assert got[0]["count"] == len(sub)


async def test_timeseries_without_data_is_empty_list(lake_client):
    assert (await get(lake_client, "timeseries", year=2020)).json() == []


# ---------------------------------------------------------------- U1.17: histogram
def _expected_hist(sub: pd.DataFrame, lo: float, hi: float, step: float) -> list[int]:
    n = int(np.ceil((hi - lo) / step - 1e-9))
    x = sub.xco2.astype("float64").to_numpy()
    x = x[(x >= lo) & (x < hi)]
    idx = np.floor((x - lo) / step).astype(int)
    return [int((idx == i).sum()) for i in range(n)]


async def test_histogram_defaults_match_numpy(lake_client, soundings):
    r = await get(lake_client, "histogram")
    assert r.status_code == 200
    bins = r.json()
    assert len(bins) == 20  # 395..435 bước 2
    assert bins[0] == {"bin_start": 395.0, "bin_end": 397.0, "count": 0}
    assert [b["count"] for b in bins] == _expected_hist(soundings.df, 395, 435, 2)
    assert sum(b["count"] for b in bins) == len(soundings.df)  # dữ liệu nằm trong 400..430


async def test_histogram_custom_range_step_and_filters(lake_client, soundings):
    r = await get(
        lake_client,
        "histogram",
        satellites="OCO2",
        month="09",
        min_ppm=401,
        max_ppm=428,
        bin_step=2.5,
        bbox="100,5,112,18",
    )
    bins = r.json()
    sub = select(soundings.df, source=["oco2"], month=[9], bbox=(100, 5, 112, 18))
    assert [b["count"] for b in bins] == _expected_hist(sub, 401, 428, 2.5)
    # dải 27 ppm không chia hết cho 2.5: bin cuối [426, 428.5) vượt max_ppm như legacy
    assert len(bins) == 11
    assert bins[0]["bin_start"] == 401.0 and bins[-1]["bin_end"] == 428.5
    assert all(b["bin_end"] - b["bin_start"] == pytest.approx(2.5) for b in bins)


async def test_histogram_combines_with_xco2_filters(lake_client, soundings):
    r = await get(lake_client, "histogram", min_xco2=410, max_xco2=420, min_ppm=400, max_ppm=430)
    sub = select(soundings.df, min_xco2=410, max_xco2=420)
    assert [b["count"] for b in r.json()] == _expected_hist(sub, 400, 430, 2)


async def test_histogram_without_data_still_returns_empty_bins(lake_client):
    bins = (await get(lake_client, "histogram", year=2020)).json()
    assert len(bins) == 20 and all(b["count"] == 0 for b in bins)


async def test_histogram_min_not_below_max_is_400(lake_client):
    for lo, hi in ((430, 400), (400, 400)):
        r = await get(lake_client, "histogram", min_ppm=lo, max_ppm=hi)
        assert r.status_code == 400
        assert "min_ppm" in r.json()["detail"]


@pytest.mark.parametrize(
    "params",
    [
        {"bin_step": 0},
        {"bin_step": -1},
        {"bin_step": 0.001},  # 40 000 bin
        {"min_ppm": "nan"},
    ],
)
async def test_histogram_bad_bins_are_422(lake_client, params):
    assert (await get(lake_client, "histogram", **params)).status_code == 422


# ---------------------------------------------------------------- U1.18: points
COLUMNS = ["latitude", "longitude", "xco2", "sounding_id", "time", "satellite"]


def _expected_rows(sub: pd.DataFrame) -> list[list]:
    sub = sub.sort_values(["time", "sounding_id"], kind="stable")
    return [
        [
            round(float(r.lat), 5),
            round(float(r.lon), 5),
            round(float(r.xco2), 2),
            int(r.sounding_id),
            r.time.strftime("%Y-%m-%d %H:%M:%S"),
            r.source.upper(),
        ]
        for r in sub.itertuples()
    ]


async def test_points_returns_everything_under_limit(lake_client, soundings):
    r = await get(lake_client, "points", satellites="OCO2", month="01")
    assert r.status_code == 200
    body = r.json()
    assert body["columns"] == COLUMNS
    assert body["total"] == 200 and body["count"] == 200 and body["sampled"] is False
    assert body["data"] == _expected_rows(select(soundings.df, source=["oco2"], month=[1]))


async def test_points_time_is_utc_text(lake_client):
    body = (await get(lake_client, "points", satellites="OCO2", month="09")).json()
    # sounding đầu theo thời gian là 23:59:59 ngày 31/8 (UTC) trong tệp tháng 9
    assert body["data"][0][4] == "2026-08-31 23:59:59"


async def test_points_matches_pandas_with_filters(lake_client, soundings):
    r = await get(lake_client, "points", bbox="100,5,112,18", min_xco2=405, max_xco2=425)
    body = r.json()
    sub = select(soundings.df, bbox=(100, 5, 112, 18), min_xco2=405, max_xco2=425)
    assert body["total"] == len(sub) == body["count"]
    assert body["data"] == _expected_rows(sub)


async def test_points_over_limit_is_even_sample_not_first_n(lake_client, soundings):
    r = await get(lake_client, "points", limit=100)
    body = r.json()
    assert body["total"] == 600 and body["sampled"] is True
    assert body["count"] == len(body["data"]) == 100
    rows = _expected_rows(soundings.df)
    assert body["data"] == rows[::6][:100]  # mỗi 6 điểm theo thời gian
    # mẫu phủ cả khoảng thời gian (legacy chỉ trả N điểm đầu → vài ngày đầu)
    days = {row[4][:10] for row in body["data"]}
    assert {"2026-01-02", "2026-01-05", "2026-09-01", "2026-09-02", "2026-09-13"} <= days


async def test_points_sample_never_exceeds_limit(lake_client):
    for limit in (1, 7, 99, 100, 101, 599, 600, 601):
        body = (await get(lake_client, "points", limit=limit)).json()
        assert body["count"] <= limit, limit
        assert body["total"] == 600
        assert body["sampled"] is (limit < 600)


async def test_points_offset_pages_through_sample(lake_client, soundings):
    rows = _expected_rows(soundings.df)
    # không lấy mẫu: offset là vị trí trong chuỗi đầy đủ
    r = await get(lake_client, "points", limit=1000, offset=590)
    assert r.json()["data"] == rows[590:]
    # có lấy mẫu: offset tính trên chuỗi đã lấy mẫu; hai trang liên tiếp ghép lại thành mẫu đủ
    p1 = (await get(lake_client, "points", limit=100, offset=0)).json()["data"]
    p2 = (await get(lake_client, "points", limit=100, offset=50)).json()["data"]
    assert p2[:50] == p1[50:]


async def test_points_without_data(lake_client):
    body = (await get(lake_client, "points", year=2020)).json()
    assert body == {"count": 0, "columns": COLUMNS, "data": [], "total": 0, "sampled": False}
    body = (await get(lake_client, "points", bbox="0,-10,1,-9")).json()
    assert body["count"] == 0 and body["total"] == 0


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": -1}, {"offset": -1}, {"limit": "x"}])
async def test_points_bad_paging_is_422(lake_client, params):
    assert (await get(lake_client, "points", **params)).status_code == 422


async def test_points_limit_is_capped_by_settings(make_client, dead_engine, lake):
    async with make_client(ApiSettings(max_limit=50), engine=dead_engine, lake=lake) as c:
        assert (await get(c, "points", limit=51)).status_code == 422
        r = await get(c, "points", limit=50)
        assert r.status_code == 200 and r.json()["count"] == 50


async def test_endpoints_are_documented_under_prefix(lake_client):
    paths = (await lake_client.get("/api/v1/openapi.json")).json()["paths"]
    for name in ("metadata", "stats", "timeseries", "histogram", "points"):
        assert f"/api/v1/{name}" in paths
