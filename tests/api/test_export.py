"""U2.6: `GET /admin/export` (CSV/GeoJSON). Đối chiếu với pandas trên fixture `soundings`; không cần Docker."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import replace

import pandas as pd
import pytest

from co2.api.config import ApiSettings
from co2.api.export import COLUMNS
from co2.storage.config import ConfigError

pytestmark = pytest.mark.anyio

URL = "/api/v1/admin/export"


def expected(soundings, **kw) -> pd.DataFrame:
    df = soundings.df
    fd = pd.to_datetime(df.file_day)
    df = df[(df.source == "oco2") & (fd.dt.year == 2026) & (fd.dt.month == kw.get("month", 9))]
    return df.sort_values(["time", "sounding_id"]).reset_index(drop=True)


async def test_export_csv_matches_pandas(lake_client, soundings):
    r = await lake_client.get(URL, params={"satellites": "OCO2", "year": 2026, "month": 9})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"] == 'attachment; filename="soundings.csv"'
    exp = expected(soundings)
    assert r.headers["x-total-rows"] == r.headers["x-exported-rows"] == str(len(exp))
    assert r.headers["x-truncated"] == "false"
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert list(rows[0]) == COLUMNS and len(rows) == len(exp) == 300
    first, last = rows[0], rows[-1]
    assert first["time"] == exp.time.iloc[0].strftime("%Y-%m-%dT%H:%M:%SZ")
    assert float(first["latitude"]) == pytest.approx(exp.lat.iloc[0], abs=1e-5)
    assert float(first["longitude"]) == pytest.approx(exp.lon.iloc[0], abs=1e-5)
    assert float(first["xco2"]) == pytest.approx(float(exp.xco2.iloc[0]), abs=1e-4)
    assert float(first["xco2_uncertainty"]) == pytest.approx(0.5)
    assert int(last["sounding_id"]) == int(exp.sounding_id.iloc[-1]) and last["source"] == "oco2"
    # sắp theo thời gian
    assert [x["time"] for x in rows] == sorted(x["time"] for x in rows)


async def test_export_filters_apply(lake_client, soundings):
    exp = expected(soundings)
    sel = exp[exp.lon.between(105, 110) & exp.lat.between(10, 20) & (exp.xco2 >= 415)]
    r = await lake_client.get(
        URL,
        params={
            "satellites": "oco2",
            "year": 2026,
            "month": "09",
            "bbox": "105,10,110,20",
            "min_xco2": 415,
        },
    )
    assert r.status_code == 200
    assert len(list(csv.DictReader(io.StringIO(r.text)))) == len(sel) > 0


async def test_export_geojson(lake_client, soundings):
    r = await lake_client.get(
        URL, params={"format": "geojson", "satellites": "oco2", "year": 2026, "month": 9}
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/geo+json")
    assert r.headers["content-disposition"] == 'attachment; filename="soundings.geojson"'
    doc = json.loads(r.text)  # phải là JSON hợp lệ dù được truyền theo từng lô
    assert doc["type"] == "FeatureCollection" and len(doc["features"]) == 300
    exp = expected(soundings)
    f0 = doc["features"][0]
    assert f0["geometry"]["type"] == "Point"
    lon, lat = f0["geometry"]["coordinates"]
    assert lon == pytest.approx(exp.lon.iloc[0], abs=1e-5) and lat == pytest.approx(
        exp.lat.iloc[0], abs=1e-5
    )
    assert f0["properties"]["sounding_id"] == str(
        int(exp.sounding_id.iloc[0])
    )  # chuỗi, không mất độ chính xác
    assert f0["properties"]["source"] == "oco2"


async def test_export_truncates_at_limit(lake_client, soundings):
    r = await lake_client.get(
        URL, params={"satellites": "oco2", "year": 2026, "month": 9, "limit": 10}
    )
    assert r.headers["x-total-rows"] == "300" and r.headers["x-exported-rows"] == "10"
    assert r.headers["x-truncated"] == "true"
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == 10
    assert rows[0]["time"] == expected(soundings).time.iloc[0].strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )  # phần đầu theo thời gian
    g = await lake_client.get(
        URL,
        params={"format": "geojson", "satellites": "oco2", "year": 2026, "month": 9, "limit": 10},
    )
    assert len(json.loads(g.text)["features"]) == 10


async def test_export_empty_selection(lake_client):
    r = await lake_client.get(URL, params={"satellites": "oco2", "year": 2019})
    assert r.status_code == 200 and r.headers["x-total-rows"] == "0"
    assert r.text.strip() == ",".join(COLUMNS)
    g = await lake_client.get(URL, params={"format": "geojson", "year": 2019})
    assert json.loads(g.text) == {"type": "FeatureCollection", "features": []}


async def test_export_rejects_bad_input(make_client, dead_engine, lake):
    settings = replace(ApiSettings(), export_max_rows=50)
    async with make_client(settings=settings, engine=dead_engine, lake=lake) as c:
        assert (await c.get(URL, params={"limit": 51})).status_code == 422
        assert (await c.get(URL, params={"limit": 0})).status_code == 422
        assert (await c.get(URL, params={"format": "xml"})).status_code == 422
        assert (await c.get(URL, params={"bbox": "1,2"})).status_code == 422
        # mặc định lấy theo trần cấu hình
        r = await c.get(URL, params={"satellites": "oco2"})
        assert r.headers["x-exported-rows"] == "50" and r.headers["x-truncated"] == "true"


def test_export_max_rows_from_env():
    assert ApiSettings.from_env({"API_EXPORT_MAX_ROWS": "123"}).export_max_rows == 123
    assert ApiSettings.from_env({}).export_max_rows == 1_000_000
    with pytest.raises(ConfigError):
        ApiSettings.from_env({"API_EXPORT_MAX_ROWS": "0"})
