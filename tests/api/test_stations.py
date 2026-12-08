"""U4.1: `/stations`, `/stations/{code}[/measurements|/export]`, `/admin/stations` (cần Postgres +
PostGIS thật cho bảng `stations` trong schema tạm; số đo là Parquet cục bộ)."""

from __future__ import annotations

import csv
import io

import pytest
from sqlalchemy import insert

from co2.api.db import make_sessionmaker
from co2.api.stations import LOCAL_OFFSET_HOURS, parse_bound
from co2.storage.models import Station

pytestmark = [pytest.mark.anyio, pytest.mark.integration]


def st(code: str, name: str, *, has: bool, active: bool = True, **kw) -> dict:
    base = {
        "station_code": code,
        "name": name,
        "province": "Quảng Ninh",
        "station_type": "khí",
        "address": f"Địa chỉ {name}",
        "latitude": 21.0,
        "longitude": 107.0,
        "coord_status": "ok",
        "active": active,
        "status_raw": "0",
        "has_measurements": has,
    }
    return base | kw


@pytest.fixture
async def seeded(stations_engine):
    rows = [
        st("ST_A", "Trạm A", has=True),
        st("ST_B", "Trạm B", has=False, active=False),
        st("ST_C", "Trạm C 50%", has=False, latitude=None, longitude=None, coord_status="missing"),
    ]
    async with make_sessionmaker(stations_engine)() as session:
        await session.execute(insert(Station), rows)
        await session.commit()
    return rows


def test_local_offset_is_vietnam():
    assert LOCAL_OFFSET_HOURS == 7


def test_parse_bound_date_is_local_day():
    # 2025-01-01 00:00 giờ địa phương (UTC+7) = 2024-12-31 17:00Z
    assert parse_bound("2025-01-01").isoformat() == "2024-12-31T17:00:00+00:00"
    assert parse_bound("2025-01-01", end=True).isoformat() == "2025-01-01T16:59:59.999999+00:00"
    assert parse_bound("2025-01-01T00:00:00Z").isoformat() == "2025-01-01T00:00:00+00:00"
    assert parse_bound(None) is None and parse_bound("  ") is None


async def test_list_stations(station_client, seeded):
    r = await station_client.get("/api/v1/stations")
    assert r.status_code == 200, r.text
    items = r.json()
    # trạm có số đo lên đầu
    assert [i["station_code"] for i in items] == ["ST_A", "ST_B", "ST_C"]
    a = items[0]
    assert a["has_data"] is True and a["records_count"] == 2 * 100 * 24
    assert a["start_time"] == "2025-01-01T00:00:00Z"
    assert a["latest_time"] == "2025-04-10T23:00:00Z"
    assert items[1]["records_count"] is None and items[1]["active"] is False
    assert items[2]["coord_status"] == "missing" and items[2]["latitude"] is None


async def test_list_filters(station_client, seeded):
    def codes(r):
        return [i["station_code"] for i in r.json()]

    assert codes(await station_client.get("/api/v1/stations", params={"has_data": "true"})) == [
        "ST_A"
    ]
    assert codes(await station_client.get("/api/v1/stations", params={"active": "false"})) == [
        "ST_B"
    ]
    assert codes(await station_client.get("/api/v1/stations", params={"q": "trạm b"})) == ["ST_B"]
    # '%' trong từ khóa là ký tự thường, không phải ký tự đại diện
    assert codes(await station_client.get("/api/v1/stations", params={"q": "50%"})) == ["ST_C"]
    assert codes(await station_client.get("/api/v1/stations", params={"q": "%"})) == ["ST_C"]
    assert codes(await station_client.get("/api/v1/stations", params={"q": "zzz"})) == []


async def test_list_without_parquet_files(make_client, stations_engine, tmp_path, seeded):
    """Chưa có tệp Parquet nào: danh sách vẫn trả được (không để DuckDB báo 'No files found')."""
    from co2.api.lake import Lake

    lk = Lake(root=tmp_path)
    try:
        async with make_client(engine=stations_engine, lake=lk) as c:
            r = await c.get("/api/v1/stations")
    finally:
        lk.close()
    assert r.status_code == 200
    assert (
        r.json()[0]["records_count"] == 0
    )  # has_measurements nhưng không có tệp: 0, không phải lỗi


async def test_station_detail(station_client, seeded):
    r = await station_client.get("/api/v1/stations/ST_A")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["available_parameters"] == ["co", "temperature"]
    co = d["parameters"][0]
    assert co["key"] == "co" and co["unit"] == "ug/m3" and co["n_records"] == 2400
    assert co["n_good"] == 2400 - 2  # trừ giờ qc 1 và qc 2
    b = (await station_client.get("/api/v1/stations/ST_B")).json()
    assert b["available_parameters"] == [] and b["parameters"] == []
    assert (await station_client.get("/api/v1/stations/NOPE")).status_code == 404


async def test_measurements_hourly_matches_pandas(station_client, seeded, station_data):
    r = await station_client.get(
        "/api/v1/stations/ST_A/measurements",
        params={"parameter": "co", "from_date": "2025-01-02", "to_date": "2025-01-03"},
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["resolution"] == "hourly" and d["max_qc"] == 1
    assert d["parameter"] == {"key": "co", "name": "Carbon monoxide (CO)", "unit": "ug/m3"}
    # 2025-01-02 và 2025-01-03 theo giờ địa phương = [01-01 17:00Z, 01-03 17:00Z)
    long = station_data.long
    sel = long[
        (long.parameter == "co")
        & (long.qc_flag <= 1)
        & (long.time >= "2025-01-01 17:00+00:00")
        & (long.time <= "2025-01-03 16:59:59.999+00:00")
    ]
    assert d["kpis"]["total_records"] == len(sel) == 48
    assert d["kpis"]["mean"] == round(sel.value.mean(), 2)
    assert d["kpis"]["min"] == sel.value.min() and d["kpis"]["max"] == sel.value.max()
    assert d["kpis"]["stddev"] == round(sel.value.std(), 2)
    assert d["kpis"]["latest"] == sel.value.iloc[-1]
    assert d["kpis"]["start_time"] == "2025-01-01T17:00:00Z"
    assert len(d["timeseries"]) == 48
    assert d["timeseries"][0] == ["2025-01-01T17:00:00Z", 1017.0]


async def test_measurements_qc_levels(station_client, seeded):
    async def n(max_qc):
        r = await station_client.get(
            "/api/v1/stations/ST_A/measurements",
            params={"parameter": "co", "to_date": "2025-01-01", "max_qc": max_qc},
        )
        return r.json()["kpis"]["total_records"]

    # to_date 2025-01-01 (địa phương) = tới 2025-01-01 16:59Z → giờ 0..16 = 17 dòng; giờ 5 qc 2, giờ 7 qc 1
    assert await n(0) == 17 - 2
    assert await n(1) == 17 - 1
    assert await n(2) == 17


async def test_measurements_auto_daily_and_explicit(station_client, seeded):
    r = await station_client.get(
        "/api/v1/stations/ST_A/measurements", params={"parameter": "temperature"}
    )
    d = r.json()
    # 100 ngày UTC > 60 ngày → tự gộp theo ngày địa phương; ngày địa phương đầu tiên = 01-01 (0h–16h Z)
    assert d["resolution"] == "daily"
    assert d["timeseries"][0] == ["2024-12-31T17:00:00Z", 25.0]
    assert all(v == 25.0 for _, v in d["timeseries"])
    r2 = await station_client.get(
        "/api/v1/stations/ST_A/measurements",
        params={"parameter": "temperature", "resolution": "hourly"},
    )
    assert r2.json()["resolution"] == "hourly" and len(r2.json()["timeseries"]) == 2400


async def test_measurements_daily_mean_is_per_local_day(station_client, seeded, station_data):
    r = await station_client.get(
        "/api/v1/stations/ST_A/measurements",
        params={
            "parameter": "co",
            "resolution": "daily",
            "from_date": "2025-01-02",
            "to_date": "2025-01-02",
        },
    )
    ts = r.json()["timeseries"]
    assert len(ts) == 1 and ts[0][0] == "2025-01-01T17:00:00Z"
    long = station_data.long
    sel = long[
        (long.parameter == "co")
        & (long.time >= "2025-01-01 17:00+00:00")
        & (long.time < "2025-01-02 17:00+00:00")
    ]
    assert ts[0][1] == round(sel.value.mean(), 2)


async def test_measurements_errors(station_client, seeded):
    base = "/api/v1/stations"
    assert (await station_client.get(f"{base}/NOPE/measurements")).status_code == 404
    assert (
        await station_client.get(f"{base}/ST_A/measurements", params={"parameter": "xx"})
    ).status_code == 400
    assert (
        await station_client.get(f"{base}/ST_A/measurements", params={"from_date": "hôm qua"})
    ).status_code == 422
    assert (
        await station_client.get(
            f"{base}/ST_A/measurements", params={"from_date": "2025-02-01", "to_date": "2025-01-01"}
        )
    ).status_code == 422
    assert (
        await station_client.get(f"{base}/ST_A/measurements", params={"resolution": "weekly"})
    ).status_code == 422
    assert (
        await station_client.get(f"{base}/ST_A/measurements", params={"max_qc": 3})
    ).status_code == 422
    # tên cũ của giao diện legacy vẫn dùng được
    ok = await station_client.get(
        f"{base}/ST_A/measurements", params={"parameter": "wind_direction"}
    )
    assert ok.status_code == 200 and ok.json()["parameter"]["key"] == "wind_dir"
    assert ok.json()["kpis"]["total_records"] == 0  # trạm không có chỉ tiêu này


async def test_measurements_station_without_data(station_client, seeded):
    r = await station_client.get("/api/v1/stations/ST_B/measurements", params={"parameter": "co"})
    assert r.status_code == 200
    assert r.json()["timeseries"] == [] and r.json()["kpis"]["total_records"] == 0


async def test_export_csv(station_client, seeded):
    r = await station_client.get("/api/v1/stations/ST_A/export")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "station_ST_A_measurements.csv" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    header = rows[0]
    assert (
        header[0] == "time" and "co" in header and "temperature" in header and "wind_dir" in header
    )
    assert len(rows) - 1 == 2400  # mỗi giờ một dòng (hai chỉ tiêu cùng giờ gộp thành một dòng)
    co, temp = header.index("co"), header.index("temperature")
    assert (
        rows[1][0] == "2025-01-01T00:00:00Z" and rows[1][co] == "1000.0" and rows[1][temp] == "25.0"
    )
    assert rows[6][co] == ""  # giờ 5 có qc 2 → bị loại ở mức mặc định
    assert rows[8][co] == "1007.0"  # giờ 7 qc 1 → còn ở mức mặc định
    wind = header.index("wind_dir")
    assert rows[1][wind] == ""  # chỉ tiêu trạm không có → ô trống
    # max_qc=0 loại cả giờ nghi ngờ
    r0 = await station_client.get("/api/v1/stations/ST_A/export", params={"max_qc": 0})
    assert list(csv.reader(io.StringIO(r0.text)))[8][co] == ""
    assert (await station_client.get("/api/v1/stations/ST_B/export")).status_code == 404
    assert (await station_client.get("/api/v1/stations/NOPE/export")).status_code == 404


async def test_create_station(station_client):
    body = {
        "station_code": "NEW_01",
        "name": "  Trạm mới  ",
        "latitude": 20.95,
        "longitude": 107.07,
        "province": "Quảng Ninh",
        "address": "  ",
    }
    r = await station_client.post("/api/v1/admin/stations", json=body)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["station_code"] == "NEW_01" and d["name"] == "Trạm mới"
    assert d["address"] is None and d["active"] is True and d["has_data"] is False
    assert d["coord_status"] == "ok" and d["latitude"] == 20.95
    assert (await station_client.get("/api/v1/stations/NEW_01")).status_code == 200
    # trùng mã → 409
    assert (await station_client.post("/api/v1/admin/stations", json=body)).status_code == 409


@pytest.mark.parametrize(
    "patch",
    [
        {"station_code": "a b"},  # ký tự không cho phép
        {"station_code": ""},
        {"latitude": 91},
        {"latitude": 40.0},  # ngoài AOI (5–25°N)
        {"longitude": 50.0},  # ngoài AOI (100–118°E)
        {"name": "   "},
        {"unknown": 1},
    ],
)
async def test_create_station_rejects_invalid(station_client, patch):
    body = {"station_code": "OK_1", "name": "x", "latitude": 21.0, "longitude": 107.0} | patch
    r = await station_client.post("/api/v1/admin/stations", json=body)
    assert r.status_code == 422, r.text


async def test_update_station(station_client, seeded):
    url = "/api/v1/admin/stations/ST_B"
    r = await station_client.patch(
        url, json={"name": "Trạm B mới", "active": True, "address": None}
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["name"] == "Trạm B mới" and d["active"] is True and d["address"] is None
    assert d["province"] == "Quảng Ninh"  # trường không gửi giữ nguyên
    # sửa tọa độ cho trạm 'missing' → thành ok
    r = await station_client.patch(
        "/api/v1/admin/stations/ST_C", json={"latitude": 21.5, "longitude": 107.5}
    )
    assert (
        r.status_code == 200 and r.json()["coord_status"] == "ok" and r.json()["longitude"] == 107.5
    )
    # has_data/records_count lấy từ số đo, không bị sửa tay
    a = await station_client.patch("/api/v1/admin/stations/ST_A", json={"name": "A2"})
    assert a.json()["has_data"] is True and a.json()["records_count"] == 4800


@pytest.mark.parametrize(
    ("patch", "code"),
    [
        ({}, 422),
        ({"latitude": 21.0}, 422),  # thiếu kinh độ
        ({"latitude": 21.0, "longitude": 50.0}, 422),  # ngoài AOI
        ({"name": None}, 422),
        ({"active": None}, 422),
        ({"has_measurements": True}, 422),  # không cho sửa
    ],
)
async def test_update_station_rejects_invalid(station_client, seeded, patch, code):
    r = await station_client.patch("/api/v1/admin/stations/ST_B", json=patch)
    assert r.status_code == code, r.text


async def test_update_unknown_station(station_client, seeded):
    r = await station_client.patch("/api/v1/admin/stations/NOPE", json={"name": "x"})
    assert r.status_code == 404
