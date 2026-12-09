"""U2.1, U2.3, U2.4: `/admin/overview`, `/admin/raw-files`, `/admin/processing-runs` (cần Postgres + PostGIS,
schema tạm: xem fixture `repo_engine`)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import insert

from co2.api import repo
from co2.api.db import make_sessionmaker
from co2.storage.models import ProcessingRun, RawFile

pytestmark = [pytest.mark.anyio, pytest.mark.integration]

CUR = repo.current_grid_hash()
OLD = "0ld0ld0ld0ld"
T0 = datetime(2026, 9, 1, tzinfo=UTC)


def day(n: int) -> datetime:
    return T0 + timedelta(days=n)


def raw(name: str, d: int | None, **kw) -> dict:
    base = {
        "source": "oco2",
        "product": "Lite",
        "version": "v11.3r",
        "file_name": name,
        "object_key": f"raw/oco2/v11.3r/{name}",
        "time_start": day(d) if d is not None else None,
        "time_end": day(d) + timedelta(hours=23, minutes=59) if d is not None else None,
        "size_bytes": 1000,
        "status": "REGISTERED",
        "footprint": "SRID=4326;POLYGON((100 5,102 5,102 7,100 7,100 5))",
    }
    return base | kw


@pytest.fixture
async def seeded(repo_engine):
    """Mỗi trạng thái xử lý một tệp: f0 OK, f1 ERROR, f2 STALE, f3 PENDING, f4 ERROR sau OK cũ,
    f5 OK sau ERROR (OK thắng), cộng tệp REJECTED, tệp trạm và tệp không footprint."""
    files = [
        raw("f0.nc4", 0),
        raw("f1.nc4", 1),
        raw("f2.nc4", 2),
        raw("f3.nc4", 3, footprint=None),
        raw("f4.nc4", 4),
        raw("f5.nc4", 5),
        raw(
            "bad.nc4",
            None,
            status="REJECTED",
            reject_reason="thiếu biến",
            size_bytes=50,
            footprint=None,
        ),
        raw(
            "st.csv",
            None,
            source="station",
            product="measurements",
            version="v1",
            size_bytes=7,
            footprint=None,
        ),
    ]
    async with make_sessionmaker(repo_engine)() as s:
        ids = {}
        for f in files:
            ids[f["file_name"]] = (
                await s.execute(insert(RawFile).values(**f).returning(RawFile.id))
            ).scalar_one()

        def run(name, h, status, minute, error=None, stage="grid"):
            return {
                "raw_file_id": ids[name],
                "stage": stage,
                "params_hash": h,
                "status": status,
                "error": error,
                "n_total": 10,
                "n_aoi": 5,
                "n_qc": 4,
                "n_cells": 3,
                "elapsed_s": 1.5,
                "processed_at": T0 + timedelta(days=30, minutes=minute),
            }

        runs = [
            run("f0.nc4", CUR, "OK", 1),
            run("f1.nc4", CUR, "ERROR", 2, "OSError: hỏng"),
            run("f1.nc4", CUR, "ERROR", 3, "OSError: lần hai"),
            run("f2.nc4", OLD, "OK", 4),
            run("f4.nc4", OLD, "OK", 5),
            run("f4.nc4", CUR, "ERROR", 6, "boom"),
            run("f5.nc4", CUR, "ERROR", 7, "tạm thời"),
            run("f5.nc4", CUR, "OK", 8),
            run("st.csv", "stationhash", "OK", 9, stage="station"),
        ]
        await s.execute(insert(ProcessingRun), runs)
        await s.commit()
    return ids


async def get(make_client, engine, url: str):
    async with make_client(engine=engine) as client:
        return await client.get(url)


# ---------------------------------------------------------------- overview
async def test_overview(make_client, repo_engine, seeded):
    r = await get(make_client, repo_engine, "/api/v1/admin/overview")
    assert r.status_code == 200
    body = r.json()
    assert body["raw"]["total"] == 8
    assert body["raw"]["by_status"] == {"REGISTERED": 7, "REJECTED": 1}
    assert body["raw"]["by_source"] == {"oco2": 7, "station": 1}
    assert body["raw"]["total_size_bytes"] == 6 * 1000 + 50 + 7
    assert body["raw"]["time_start"].startswith("2026-09-01")
    assert body["raw"]["time_end"].startswith("2026-09-06T23:59")
    assert body["processing"] == {
        "stage": "grid",
        "params_hash": CUR,
        # f0, f5 OK; f1, f4 ERROR; f2 STALE; f3 PENDING. REJECTED và tệp trạm không tính.
        "by_state": {"OK": 2, "ERROR": 2, "STALE": 1, "PENDING": 1},
    }


async def test_overview_of_empty_store(make_client, repo_engine):
    r = await get(make_client, repo_engine, "/api/v1/admin/overview")
    assert r.status_code == 200
    body = r.json()
    assert body["raw"]["total"] == 0 and body["raw"]["total_size_bytes"] == 0
    assert body["raw"]["by_status"] == {"REGISTERED": 0, "REJECTED": 0}
    assert body["raw"]["time_start"] is None and body["raw"]["time_end"] is None
    assert body["processing"]["by_state"] == {"OK": 0, "ERROR": 0, "STALE": 0, "PENDING": 0}


# ---------------------------------------------------------------- raw-files
async def test_raw_files_newest_first_with_processing_state(make_client, repo_engine, seeded):
    r = await get(make_client, repo_engine, "/api/v1/admin/raw-files?limit=100")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 8 and body["params_hash"] == CUR
    names = [i["file_name"] for i in body["items"]]
    # time_start giảm dần; tệp thiếu thời gian (bad, st) xếp cuối, id giảm dần
    assert names == [
        "f5.nc4",
        "f4.nc4",
        "f3.nc4",
        "f2.nc4",
        "f1.nc4",
        "f0.nc4",
        "st.csv",
        "bad.nc4",
    ]
    state = {i["file_name"]: (i["processing"], i["processing_error"]) for i in body["items"]}
    assert state == {
        "f0.nc4": ("OK", None),
        "f1.nc4": ("ERROR", "OSError: lần hai"),  # lỗi MỚI NHẤT
        "f2.nc4": ("STALE", None),
        "f3.nc4": ("PENDING", None),
        "f4.nc4": ("ERROR", "boom"),  # OK ở băm cũ không cứu được: băm hiện hành chưa OK
        "f5.nc4": ("OK", None),  # OK thắng ERROR cùng băm
        "bad.nc4": (None, None),
        "st.csv": (None, None),
    }
    items = {i["file_name"]: i for i in body["items"]}
    assert items["f3.nc4"]["has_footprint"] is False and items["f0.nc4"]["has_footprint"] is True
    assert (
        items["bad.nc4"]["reject_reason"] == "thiếu biến" and items["bad.nc4"]["time_start"] is None
    )


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("status=REJECTED", {"bad.nc4"}),
        ("source=station", {"st.csv"}),
        ("processing=PENDING", {"f3.nc4"}),
        ("processing=ERROR", {"f1.nc4", "f4.nc4"}),
        ("processing=OK", {"f0.nc4", "f5.nc4"}),
        ("start=2026-09-03&end=2026-09-04", {"f2.nc4", "f3.nc4"}),  # hai đầu gồm cả
        ("start=2026-09-06", {"f5.nc4"}),  # tệp ngày 6 kết thúc 23:59 ngày đó
        ("end=2026-09-01", {"f0.nc4"}),
        ("status=REGISTERED&processing=ERROR&start=2026-09-02&end=2026-09-02", {"f1.nc4"}),
    ],
)
async def test_raw_files_filters(make_client, repo_engine, seeded, query, expected):
    r = await get(make_client, repo_engine, f"/api/v1/admin/raw-files?limit=100&{query}")
    assert r.status_code == 200
    body = r.json()
    assert {i["file_name"] for i in body["items"]} == expected
    assert body["total"] == len(expected)


async def test_raw_files_paging(make_client, repo_engine, seeded):
    seen = []
    for offset in (0, 3, 6):
        r = await get(make_client, repo_engine, f"/api/v1/admin/raw-files?limit=3&offset={offset}")
        body = r.json()
        assert body["total"] == 8 and body["limit"] == 3 and body["offset"] == offset
        seen += [i["file_name"] for i in body["items"]]
    assert len(seen) == 8 and len(set(seen)) == 8  # không trùng, không sót
    r = await get(make_client, repo_engine, "/api/v1/admin/raw-files?limit=3&offset=99")
    assert r.json()["items"] == [] and r.json()["total"] == 8


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        "limit=501",
        "offset=-1",
        "status=NOPE",
        "processing=DONE",
        "start=2026-13-01",
        "start=2026-09-05&end=2026-09-01",
        "source=",
    ],
)
async def test_raw_files_bad_params_are_422(make_client, repo_engine, query):
    r = await get(make_client, repo_engine, f"/api/v1/admin/raw-files?{query}")
    assert r.status_code == 422


async def test_raw_files_value_is_not_interpolated_into_sql(make_client, repo_engine, seeded):
    r = await get(make_client, repo_engine, "/api/v1/admin/raw-files?source=x'%20OR%20'1'='1")
    assert r.status_code == 200 and r.json()["total"] == 0


# ---------------------------------------------------------------- processing-runs
async def test_processing_runs_newest_first_with_current_flag(make_client, repo_engine, seeded):
    r = await get(make_client, repo_engine, "/api/v1/admin/processing-runs?limit=100")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 9 and body["params_hash"] == CUR
    # processed_at giảm dần: trạm (9), f5 OK (8), f5 ERROR (7), f4 CUR ERROR (6), ...
    assert [(i["file_name"], i["status"]) for i in body["items"][:4]] == [
        ("st.csv", "OK"),
        ("f5.nc4", "OK"),
        ("f5.nc4", "ERROR"),
        ("f4.nc4", "ERROR"),
    ]
    flags = {(i["file_name"], i["params_hash"]): i["is_current"] for i in body["items"]}
    assert flags[("f4.nc4", OLD)] is False and flags[("f4.nc4", CUR)] is True
    assert flags[("st.csv", "stationhash")] is False  # khác công đoạn
    first = body["items"][1]
    assert (
        first["n_total"],
        first["n_aoi"],
        first["n_qc"],
        first["n_cells"],
        first["elapsed_s"],
    ) == (10, 5, 4, 3, 1.5)


@pytest.mark.parametrize(
    ("query", "count"),
    [("status=ERROR", 4), ("status=OK", 5), ("stage=station", 1), ("stage=grid&status=OK", 4)],
)
async def test_processing_runs_filters(make_client, repo_engine, seeded, query, count):
    r = await get(make_client, repo_engine, f"/api/v1/admin/processing-runs?limit=100&{query}")
    assert r.status_code == 200 and r.json()["total"] == count == len(r.json()["items"])


async def test_processing_runs_for_one_file_shows_error_text(make_client, repo_engine, seeded):
    rid = seeded["f1.nc4"]
    r = await get(make_client, repo_engine, f"/api/v1/admin/processing-runs?raw_file_id={rid}")
    assert [i["error"] for i in r.json()["items"]] == ["OSError: lần hai", "OSError: hỏng"]


@pytest.mark.parametrize(
    "query", ["limit=0", "limit=501", "status=MAYBE", "raw_file_id=0", "offset=-3"]
)
async def test_processing_runs_bad_params_are_422(make_client, repo_engine, query):
    r = await get(make_client, repo_engine, f"/api/v1/admin/processing-runs?{query}")
    assert r.status_code == 422


# ---------------------------------------------------------------- khác
def test_stage_constant_matches_the_pipeline():
    from co2.processing.pipeline import STAGE

    assert repo.GRID_STAGE == STAGE


def test_current_hash_is_the_default_params_hash():
    from co2.processing import Params

    assert repo.current_grid_hash() == Params().hash()


# ---------------------------------------------------------------- nguồn mới (ACOS, OCO-3)
async def test_new_satellite_sources_have_processing_state(make_client, repo_engine):
    """Tệp ACOS/OCO-3 cũng có trạng thái xử lý (OK/PENDING), không bị coi như nguồn không áp dụng."""
    files = [
        raw("o3.nc4", 0, source="oco3", product="OCO3_L2_Lite_FP", version="v11r"),
        raw("ac.nc4", 1, source="acos", product="ACOS_L2_Lite_FP", version="v11.0"),
        raw("ac2.nc4", 2, source="acos", product="ACOS_L2_Lite_FP", version="v11.0"),
    ]
    async with make_sessionmaker(repo_engine)() as s:
        ids = {}
        for f in files:
            ids[f["file_name"]] = (
                await s.execute(insert(RawFile).values(**f).returning(RawFile.id))
            ).scalar_one()
        await s.execute(
            insert(ProcessingRun),
            [
                {
                    "raw_file_id": ids["ac.nc4"],
                    "stage": "grid",
                    "params_hash": CUR,
                    "status": "OK",
                    "processed_at": T0 + timedelta(days=30),
                }
            ],
        )
        await s.commit()

    r = await get(make_client, repo_engine, "/api/v1/admin/raw-files?page_size=50")
    assert r.status_code == 200
    items = {i["file_name"]: i for i in r.json()["items"]}
    assert items["o3.nc4"]["processing"] == "PENDING"
    assert items["ac.nc4"]["processing"] == "OK"
    assert items["ac2.nc4"]["processing"] == "PENDING"

    ov = (await get(make_client, repo_engine, "/api/v1/admin/overview")).json()
    assert ov["raw"]["by_source"] == {"oco3": 1, "acos": 2}
    assert ov["processing"]["by_state"] == {"OK": 1, "ERROR": 0, "STALE": 0, "PENDING": 2}


# ---------------------------------------------------------------- ERA5 (công đoạn aux)
async def test_era5_files_have_aux_processing_state(make_client, repo_engine):
    """ERA5 có trạng thái xử lý theo công đoạn `aux` + băm `AuxParams()`, tách khỏi số liệu lưới XCO2."""
    aux_cur = repo.current_aux_hash()
    files = [
        raw(
            f"era5_sl_2026110{i}.nc",
            i,
            source="era5",
            product="single-levels",
            version="v1",
            footprint=None,
        )
        for i in (1, 2, 3)
    ]
    async with make_sessionmaker(repo_engine)() as s:
        ids = {}
        for f in files:
            ids[f["file_name"]] = (
                await s.execute(insert(RawFile).values(**f).returning(RawFile.id))
            ).scalar_one()

        def run(name, h, status, stage="aux"):
            return {
                "raw_file_id": ids[name],
                "stage": stage,
                "params_hash": h,
                "status": status,
                "processed_at": T0 + timedelta(days=30),
            }

        await s.execute(
            insert(ProcessingRun),
            [
                run("era5_sl_20261101.nc", aux_cur, "OK"),
                run("era5_sl_20261102.nc", OLD, "OK"),
                # băm của công đoạn grid không được tính cho tệp ERA5
                run("era5_sl_20261103.nc", CUR, "OK", stage="grid"),
            ],
        )
        await s.commit()

    r = await get(make_client, repo_engine, "/api/v1/admin/raw-files?source=era5")
    items = {i["file_name"]: i["processing"] for i in r.json()["items"]}
    assert items == {
        "era5_sl_20261101.nc": "OK",
        "era5_sl_20261102.nc": "STALE",
        "era5_sl_20261103.nc": "PENDING",  # dòng công đoạn grid không tính cho ERA5
    }

    ov = (await get(make_client, repo_engine, "/api/v1/admin/overview")).json()
    assert ov["processing_aux"] == {
        "stage": "aux",
        "params_hash": aux_cur,
        "by_state": {"OK": 1, "ERROR": 0, "STALE": 1, "PENDING": 1},
    }
    assert ov["processing"]["by_state"] == {"OK": 0, "ERROR": 0, "STALE": 0, "PENDING": 0}

    runs = (await get(make_client, repo_engine, "/api/v1/admin/processing-runs")).json()["items"]
    cur = {(i["stage"], i["params_hash"]): i["is_current"] for i in runs}
    assert cur[("aux", aux_cur)] is True
    assert cur[("aux", OLD)] is False
    assert cur[("grid", CUR)] is True


def test_aux_stage_constant_matches_the_pipeline():
    from co2.processing.auxiliary import STAGE

    assert repo.AUX_STAGE == STAGE
