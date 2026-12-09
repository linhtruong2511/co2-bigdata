"""Phân hệ Xử lý dữ liệu (admin): hợp đồng API giữ nguyên legacy để giao diện chạy không đổi.

Không cần Docker: thư mục làm việc là thư mục tạm, kho S3/Postgres của nền tảng bị thay bằng bản giả.
"""

from __future__ import annotations

import io
import os
import zipfile

import geopandas as gpd
import pytest
from shapely.geometry import Polygon

from co2.analysis import datasources as ds
from co2.analysis import jobs, model_registry
from co2.analysis.paths import input_dir

pytestmark = pytest.mark.anyio

BASE = "/api/v1/admin/processing"


@pytest.fixture(autouse=True)
def analysis_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    monkeypatch.setattr(ds, "_station_parquet_files", list)
    monkeypatch.setattr(
        ds, "_db_station_meta", lambda: (_ for _ in ()).throw(RuntimeError("no pg"))
    )
    monkeypatch.setattr(ds, "_lake_files", lambda label, start, end: [])


@pytest.fixture
async def api(make_client):
    async with make_client() as c:
        yield c


def _shp_files(tmp_path, name="v") -> dict[str, bytes]:
    gdf = gpd.GeoDataFrame(
        {"id": [1]},
        geometry=[Polygon([(100, 10), (102, 10), (102, 12), (100, 12)])],
        crs="EPSG:4326",
    )
    gdf.to_file(tmp_path / f"{name}.shp")
    return {p.name: p.read_bytes() for p in tmp_path.glob(f"{name}.*")}


# ---------------------------------------------------------------- xác thực
async def test_every_processing_route_requires_login(make_client):
    async with make_client(authenticated=False) as c:
        for method, path in [
            ("get", "/overview"),
            ("get", "/methods"),
            ("get", "/jobs"),
            ("get", "/models"),
            ("get", "/regions"),
            ("get", "/inputs/xco2"),
            ("get", "/stations"),
            ("post", "/jobs/imputation_run"),
            ("delete", "/jobs/x"),
            ("delete", "/models/x"),
        ]:
            r = await getattr(c, method)(BASE + path)
            assert r.status_code == 401, (method, path, r.status_code)


# ---------------------------------------------------------------- tổng quan / phương pháp
async def test_overview_shape(api):
    r = await api.get(f"{BASE}/overview")
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(b["inputs"]) == {"stations", "station_meta", "ground_mobile", "xco2", "regions"}
    assert b["station_sources"][0]["id"] == "db" and b["station_sources"][0]["available"] is False
    assert (
        b["ground_mobile"]["files"] == [] and "error" in b["ground_mobile"]
    )  # chưa có dữ liệu → báo lỗi, không sập
    assert b["station_meta_count"] == 0
    assert b["xco2"] == {
        "csv": [],
        "parquet": {
            "OCO-2": 0,
            "GOSAT-2": 0,
            "ACOS GOSAT": 0,
            "OCO-3": 0,
        },  # mỗi nguồn sounding một mục
    }
    assert set(b["libraries"]) == {"xgboost", "torch", "pypots"}
    assert b["models"] == {"imputation": 0, "co_co2": 0, "xco2_co2": 0}


async def test_methods(api):
    b = (await api.get(f"{BASE}/methods")).json()
    assert len(b["imputation"]) == 11 and len(b["scenarios"]) == 7 and len(b["xco2"]) == 5
    assert b["job_types"]["co2_map"] == "Nội suy bản đồ CO2 mặt đất"
    assert {"id", "group", "label", "available", "missing"} <= set(b["imputation"][0])


# ---------------------------------------------------------------- đầu vào
async def test_upload_list_delete_csv(api):
    r = await api.post(
        f"{BASE}/inputs/ground_mobile", files=[("files", ("a.csv", b"lon,lat\n1,2\n", "text/csv"))]
    )
    assert r.status_code == 200, r.text
    assert r.json()["saved"] == ["a.csv"] and r.json()["files"][0]["name"] == "a.csv"
    assert [f["name"] for f in (await api.get(f"{BASE}/inputs/ground_mobile")).json()] == ["a.csv"]
    assert (await api.delete(f"{BASE}/inputs/ground_mobile/a.csv")).json() == {"deleted": "a.csv"}
    assert (await api.get(f"{BASE}/inputs/ground_mobile")).json() == []
    assert (await api.delete(f"{BASE}/inputs/ground_mobile/a.csv")).status_code == 404


async def test_upload_rejects_bad_kind_and_extension(api):
    f = [("files", ("a.csv", b"x", "text/csv"))]
    assert (await api.post(f"{BASE}/inputs/khong_co", files=f)).status_code == 404
    assert (await api.get(f"{BASE}/inputs/khong_co")).status_code == 404
    r = await api.post(f"{BASE}/inputs/regions", files=f)  # .csv không hợp lệ cho vùng
    assert r.status_code == 400 and ".csv" in r.json()["detail"]
    r = await api.post(
        f"{BASE}/inputs/xco2", files=[("files", ("a.exe", b"x", "application/octet-stream"))]
    )
    assert r.status_code == 400


async def test_upload_filename_cannot_escape_directory(api):
    r = await api.post(
        f"{BASE}/inputs/xco2", files=[("files", ("../../evil.csv", b"a\n", "text/csv"))]
    )
    assert r.status_code == 200 and r.json()["saved"] == ["evil.csv"]
    assert os.path.exists(os.path.join(input_dir("xco2"), "evil.csv"))
    assert not os.path.exists(os.path.join(os.path.dirname(input_dir("xco2")), "..", "evil.csv"))


async def test_upload_zip_extracts_shapefile_and_blocks_zip_slip(api, tmp_path):
    parts = _shp_files(tmp_path)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, data in parts.items():
            z.writestr(n, data)
        z.writestr("../../escape.shp", b"x")  # zip-slip: chỉ được lấy tên tệp
        z.writestr("note.txt", b"bo qua")  # không thuộc loại cho phép
    r = await api.post(
        f"{BASE}/inputs/regions", files=[("files", ("v.zip", buf.getvalue(), "application/zip"))]
    )
    assert r.status_code == 200, r.text
    saved = r.json()["saved"]
    assert "v.shp" in saved and "note.txt" not in saved
    # `../../escape.shp` tính từ inputs/regions sẽ rơi vào thư mục làm việc: phải KHÔNG có ở đó
    work = tmp_path / "analysis"
    assert not (work / "escape.shp").exists() and not (work / "inputs" / "escape.shp").exists()
    assert "escape.shp" in saved  # chỉ được lưu bằng tên tệp, ngay trong inputs/regions
    assert (work / "inputs" / "regions" / "escape.shp").exists()
    regs = (await api.get(f"{BASE}/regions")).json()
    assert {x["name"]: x["ok"] for x in regs}["v.shp"] is True


async def test_upload_bad_zip(api):
    r = await api.post(
        f"{BASE}/inputs/regions", files=[("files", ("v.zip", b"khong phai zip", "application/zip"))]
    )
    assert r.status_code == 400


async def test_delete_shapefile_removes_sidecars(api, tmp_path):
    for n, data in _shp_files(tmp_path).items():
        await api.post(
            f"{BASE}/inputs/regions", files=[("files", (n, data, "application/octet-stream"))]
        )
    before = set(os.listdir(input_dir("regions")))
    assert {"v.shp", "v.shx", "v.dbf"} <= before
    assert (await api.delete(f"{BASE}/inputs/regions/v.shp")).status_code == 200
    assert os.listdir(input_dir("regions")) == []


async def test_stations_inventory_from_uploaded_csv(api):
    csv = "stationCode,getTime,CO\nA,2025-01-01 00:00:00,10\nA,2025-01-01 01:00:00,20\n"
    await api.post(
        f"{BASE}/inputs/stations", files=[("files", ("t.csv", csv.encode(), "text/csv"))]
    )
    r = await api.get(f"{BASE}/stations", params={"source": "file:t.csv"})
    assert r.status_code == 200
    (row,) = r.json()
    assert row["stationCode"] == "A" and row["n"] == 2 and row["n_CO"] == 2
    bad = await api.get(f"{BASE}/stations", params={"source": "file:none.csv"})
    assert bad.status_code == 400 and "Không thấy" in bad.json()["detail"]


# ---------------------------------------------------------------- vùng
async def test_region_preview_bbox_and_none(api):
    r = await api.post(f"{BASE}/regions/preview", json={"type": "bbox", "bbox": [100, 8, 110, 20]})
    b = r.json()
    assert b["region"]["bbox"] == [100.0, 8.0, 110.0, 20.0]
    assert b["geojson"]["geometry"]["type"] == "MultiPolygon"
    assert (await api.post(f"{BASE}/regions/preview", json={})).json() == {"region": None}
    bad = await api.post(f"{BASE}/regions/preview", json={"type": "bbox", "bbox": [5, 5, 1, 1]})
    assert bad.status_code == 400


# ---------------------------------------------------------------- tác vụ
async def test_submit_unknown_and_unimplemented_job(api):
    assert (await api.post(f"{BASE}/jobs/xyz", json={})).status_code == 404
    r = await api.post(f"{BASE}/jobs/co_to_co2", json={})
    assert r.status_code == 501 and "chưa được port" in r.json()["detail"]
    assert (await api.get(f"{BASE}/jobs")).json() == []  # 501 không tạo job rác


async def test_submit_job_when_implemented(api, monkeypatch):
    monkeypatch.setattr(jobs, "IMPLEMENTED_JOB_TYPES", {"imputation_run"})
    created = {}

    def fake_create(job_type, params, user="admin"):
        created.update(type=job_type, params=params, user=user)
        return {"id": "J1", "type": job_type, "status": "queued"}

    monkeypatch.setattr(jobs, "create_job", fake_create)
    r = await api.post(f"{BASE}/jobs/imputation_run", json={"source": "db"})
    assert r.status_code == 200 and r.json()["id"] == "J1"
    assert created == {"type": "imputation_run", "params": {"source": "db"}, "user": "tester"}
    # thân rỗng vẫn được (legacy: Body(default={}))
    assert (await api.post(f"{BASE}/jobs/imputation_run")).status_code == 200


async def test_submit_job_validates_region_and_concurrency(api, monkeypatch):
    monkeypatch.setattr(jobs, "IMPLEMENTED_JOB_TYPES", {"imputation_run"})
    monkeypatch.setattr(jobs, "create_job", lambda *a, **k: {"id": "J"})
    r = await api.post(
        f"{BASE}/jobs/imputation_run", json={"region": {"type": "bbox", "bbox": [9, 9, 1, 1]}}
    )
    assert r.status_code == 400 and "Vùng không hợp lệ" in r.json()["detail"]

    monkeypatch.setenv("PROCESSING_MAX_CONCURRENT", "1")
    monkeypatch.setattr(jobs, "list_jobs", lambda limit=50: [{"status": "running"}])
    r = await api.post(f"{BASE}/jobs/imputation_run", json={})
    assert r.status_code == 429 and "tối đa 1" in r.json()["detail"]


def _seed_job(job_id="20260101-000000-abc123", status="completed", pid=None):
    os.makedirs(jobs.job_path(job_id), exist_ok=True)
    jobs._write(
        job_id,
        {
            "id": job_id,
            "type": "co2_map",
            "type_label": "x",
            "params": {},
            "status": status,
            "progress": 100,
            "files": [],
            "result": None,
            "error": None,
            "pid": pid,
        },
    )
    return job_id


def _write_job_files(jid: str) -> None:
    base = jobs.job_path(jid)
    with open(os.path.join(base, "log.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("dong 1\ndong 2\ndong 3\n")
    with open(os.path.join(base, "kq.png"), "wb") as f:
        f.write(b"\x89PNG")
    with open(os.path.join(base, "kq.csv"), "w", encoding="utf-8", newline="\n") as f:
        f.write("a\n")


async def test_job_get_list_log_files_delete(api):
    jid = _seed_job()
    _write_job_files(jid)

    assert (await api.get(f"{BASE}/jobs/{jid}")).json()["status"] == "completed"
    assert [j["id"] for j in (await api.get(f"{BASE}/jobs")).json()] == [jid]
    assert (await api.get(f"{BASE}/jobs", params={"job_type": "imputation_run"})).json() == []
    assert (await api.get(f"{BASE}/jobs/{jid}/log", params={"tail": 2})).json() == {
        "log": "dong 2\ndong 3\n"
    }

    png = await api.get(f"{BASE}/jobs/{jid}/files/kq.png")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert png.headers["content-disposition"].startswith("inline")
    csv = await api.get(f"{BASE}/jobs/{jid}/files/kq.csv")
    assert csv.headers["content-disposition"].startswith("attachment")
    assert (
        await api.get(f"{BASE}/jobs/{jid}/files/job.json")
    ).status_code == 404  # không lộ trạng thái nội bộ
    assert (await api.get(f"{BASE}/jobs/{jid}/files/khong_co.png")).status_code == 404

    assert (await api.delete(f"{BASE}/jobs/{jid}")).json() == {"deleted": jid}
    assert (await api.get(f"{BASE}/jobs/{jid}")).status_code == 404


async def test_job_404s(api):
    assert (await api.get(f"{BASE}/jobs/khong-co")).status_code == 404
    assert (await api.post(f"{BASE}/jobs/khong-co/cancel")).status_code == 404


async def test_job_file_path_traversal(api):
    jid = _seed_job()
    r = await api.get(f"{BASE}/jobs/{jid}/files/..%2F..%2Fsecret.txt")
    assert r.status_code == 404


async def test_cancel_job(api):
    jid = _seed_job(status="completed")
    r = await api.post(f"{BASE}/jobs/{jid}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"


# ---------------------------------------------------------------- mô hình
async def test_models_list_and_delete(api):
    mid = model_registry.new_model_dir("imputation", "SAITS", "k" * 16)
    model_registry.save_meta(mid, {"task": "imputation", "method": "SAITS", "key": "k" * 16})
    other = model_registry.new_model_dir("co_co2", "loglin", "z" * 16)
    model_registry.save_meta(other, {"task": "co_co2", "method": "loglin", "key": "z" * 16})

    allm = (await api.get(f"{BASE}/models")).json()
    assert {m["id"] for m in allm} == {mid, other} and all("size" in m for m in allm)
    only = (await api.get(f"{BASE}/models", params={"task": "imputation"})).json()
    assert [m["id"] for m in only] == [mid]
    assert (await api.get(f"{BASE}/overview")).json()["models"] == {
        "imputation": 1,
        "co_co2": 1,
        "xco2_co2": 0,
    }

    assert (await api.delete(f"{BASE}/models/{mid}")).json() == {"deleted": mid}
    assert (await api.delete(f"{BASE}/models/{mid}")).status_code == 404
