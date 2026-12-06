"""
API phân hệ Xử lý dữ liệu (chỉ dành cho quản trị viên).

Tiền tố: /api/co2/admin/processing
  Dữ liệu đầu vào : GET /overview, GET|POST /inputs/{kind}, DELETE /inputs/{kind}/{name}, GET /stations
  Vùng            : GET /regions, POST /regions/preview
  Phương pháp     : GET /methods
  Tác vụ          : POST /jobs/{job_type}, GET /jobs, GET /jobs/{id}, GET /jobs/{id}/log,
                    GET /jobs/{id}/files/{name}, POST /jobs/{id}/cancel, DELETE /jobs/{id}
  Mô hình         : GET /models, DELETE /models/{id}
"""
import io
import json
import os
import zipfile
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from processing import datasources as DS
from processing import jobs as J
from processing import model_registry as MR
from processing.paths import INPUT_KINDS, ensure_dirs, input_dir, safe_name
from processing.regions import list_presets, load_region
from routes.admin import require_admin_user

router = APIRouter(prefix="/api/co2/admin/processing", tags=["Admin – Xử lý dữ liệu"])

ALLOWED_EXT = {
    "stations": {".csv"}, "station_meta": {".csv"}, "ground_mobile": {".csv"}, "xco2": {".csv"},
    "regions": {".shp", ".shx", ".dbf", ".prj", ".cpg", ".geojson", ".json", ".zip"},
}


def _jsonable(obj: Any) -> Any:
    return json.loads(json.dumps(obj, default=str))


# --------------------------------------------------------------------------
# DỮ LIỆU ĐẦU VÀO
# --------------------------------------------------------------------------
@router.get("/overview")
async def processing_overview(admin: dict = Depends(require_admin_user)):
    """Tình trạng các nguồn dữ liệu, thư viện và mô hình đã có."""
    def work():
        ensure_dirs()
        from processing.imputation import availability
        gm_info: Dict[str, Any] = {"files": DS.list_input_files("ground_mobile")}
        try:
            gm = DS.load_ground_mobile(drop_saturated=False)
            gm_info.update(rows=int(len(gm)), saturated=int(gm["saturated"].sum()),
                           with_xy=int(gm["lat"].notna().sum()),
                           start=str(gm["datetime"].min()), end=str(gm["datetime"].max()))
        except Exception as e:  # noqa: BLE001
            gm_info["error"] = str(e)
        return {
            "inputs": {k: {"label": v, "files": DS.list_input_files(k)} for k, v in INPUT_KINDS.items()},
            "station_sources": DS.list_station_sources(),
            "station_meta_count": int(len(DS.load_station_meta())),
            "ground_mobile": gm_info,
            "xco2": DS.xco2_inventory(),
            "regions": list_presets(),
            "libraries": availability(),
            "models": {t: len(MR.list_models(t)) for t in ("imputation", "co_co2", "xco2_co2")},
        }
    return _jsonable(await run_in_threadpool(work))


@router.get("/inputs/{kind}")
async def list_inputs(kind: str, admin: dict = Depends(require_admin_user)):
    if kind not in INPUT_KINDS:
        raise HTTPException(404, "Loại dữ liệu không hợp lệ")
    return DS.list_input_files(kind)


@router.post("/inputs/{kind}")
async def upload_inputs(kind: str, files: List[UploadFile] = File(...), admin: dict = Depends(require_admin_user)):
    """Tải lên file dữ liệu (CSV; ranh giới: .geojson hoặc bộ shapefile / .zip)."""
    if kind not in INPUT_KINDS:
        raise HTTPException(404, "Loại dữ liệu không hợp lệ")
    d = input_dir(kind)
    saved = []
    for up in files:
        name = safe_name(up.filename or "")
        ext = os.path.splitext(name)[1].lower()
        if ext not in ALLOWED_EXT[kind]:
            raise HTTPException(400, f"{name}: định dạng {ext} không được hỗ trợ cho mục này")
        if ext == ".zip":
            data = await up.read()
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for zi in z.infolist():
                    zn = safe_name(zi.filename) if not zi.is_dir() else ""
                    if zn and os.path.splitext(zn)[1].lower() in ALLOWED_EXT[kind] - {".zip"}:
                        with open(os.path.join(d, zn), "wb") as f:
                            f.write(z.read(zi))
                        saved.append(zn)
            continue
        dst = os.path.join(d, name)
        with open(dst + ".part", "wb") as f:
            while True:
                chunk = await up.read(4 * 1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
        os.replace(dst + ".part", dst)
        saved.append(name)
    return {"saved": saved, "files": DS.list_input_files(kind)}


@router.delete("/inputs/{kind}/{name}")
async def delete_input(kind: str, name: str, admin: dict = Depends(require_admin_user)):
    if kind not in INPUT_KINDS:
        raise HTTPException(404, "Loại dữ liệu không hợp lệ")
    p = os.path.join(input_dir(kind), safe_name(name))
    if not os.path.exists(p):
        raise HTTPException(404, "Không tìm thấy file")
    os.remove(p)
    if kind == "regions" and p.lower().endswith(".shp"):
        for ext in (".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx"):
            q = p[:-4] + ext
            if os.path.exists(q):
                os.remove(q)
    return {"deleted": name}


@router.get("/stations")
async def stations_inventory(source: str = Query("db"), admin: dict = Depends(require_admin_user)):
    """Danh sách trạm có dữ liệu theo giờ trong nguồn đã chọn (số giờ, thời gian, độ phủ CO, toạ độ)."""
    try:
        inv = await run_in_threadpool(DS.station_inventory, source)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))
    return _jsonable(inv.to_dict("records"))


# --------------------------------------------------------------------------
# VÙNG
# --------------------------------------------------------------------------
@router.get("/regions")
async def regions(admin: dict = Depends(require_admin_user)):
    return await run_in_threadpool(list_presets)


@router.post("/regions/preview")
async def region_preview(spec: Dict[str, Any] = Body(...), admin: dict = Depends(require_admin_user)):
    """Trả về GeoJSON + khung bao của vùng để hiển thị trên bản đồ."""
    try:
        r = await run_in_threadpool(load_region, spec)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))
    if r is None:
        return {"region": None}
    gj = r.to_geojson()
    # giảm số đỉnh để truyền nhanh ra trình duyệt
    coords = gj["geometry"]["coordinates"]
    step = max(1, sum(len(ring) for poly in coords for ring in poly) // 8000)
    gj["geometry"]["coordinates"] = [
        [[[round(x, 5), round(y, 5)] for x, y in (ring[::step] + [ring[0]] if step > 1 else ring)]
         for ring in poly if len(ring) >= 4 * step or step == 1]
        for poly in coords]
    gj["geometry"]["coordinates"] = [p for p in gj["geometry"]["coordinates"] if p]
    return {"region": r.describe(), "geojson": gj}


# --------------------------------------------------------------------------
# PHƯƠNG PHÁP
# --------------------------------------------------------------------------
@router.get("/methods")
async def methods(admin: dict = Depends(require_admin_user)):
    from processing.conversion import XCO2_METHODS
    from processing.imputation import SCENARIOS, availability, list_methods
    av = availability()
    xm = [{**m, "available": m["id"] in ("RF", "LR", "MLP") or av.get("torch", False)} for m in XCO2_METHODS]
    return {"imputation": list_methods(), "scenarios": [s[0] for s in SCENARIOS], "xco2": xm,
            "libraries": av, "job_types": J.JOB_TYPES}


# --------------------------------------------------------------------------
# TÁC VỤ
# --------------------------------------------------------------------------
@router.post("/jobs/{job_type}")
async def submit_job(job_type: str, params: Dict[str, Any] = Body(default={}),
                     admin: dict = Depends(require_admin_user)):
    """Tạo tác vụ xử lý chạy nền. Trả về ngay; theo dõi tiến độ bằng GET /jobs/{id}."""
    if job_type not in J.JOB_TYPES:
        raise HTTPException(404, f"Loại tác vụ không hợp lệ: {job_type}")
    running = [j for j in J.list_jobs(50) if j["status"] in ("queued", "running")]
    limit = int(os.getenv("PROCESSING_MAX_CONCURRENT", "2"))
    if len(running) >= limit:
        raise HTTPException(429, f"Đang có {len(running)} tác vụ chạy – chờ xong hoặc huỷ bớt (tối đa {limit}).")
    if params.get("region"):
        try:
            load_region(params["region"])
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"Vùng không hợp lệ: {e}")
    return J.create_job(job_type, params, user=admin.get("username", "admin"))


@router.get("/jobs")
async def jobs_list(job_type: Optional[str] = None, limit: int = 100, admin: dict = Depends(require_admin_user)):
    js = J.list_jobs(limit)
    if job_type:
        js = [j for j in js if j["type"] == job_type]
    return js


@router.get("/jobs/{job_id}")
async def job_get(job_id: str, admin: dict = Depends(require_admin_user)):
    j = J.get_job(job_id)
    if not j:
        raise HTTPException(404, "Không tìm thấy tác vụ")
    return j


@router.get("/jobs/{job_id}/log")
async def job_log(job_id: str, tail: int = 400, admin: dict = Depends(require_admin_user)):
    return {"log": J.read_log(job_id, tail)}


@router.get("/jobs/{job_id}/files/{name}")
async def job_file(job_id: str, name: str, admin: dict = Depends(require_admin_user)):
    p = os.path.join(J.job_path(job_id), safe_name(name))
    if not os.path.exists(p) or name in ("job.json",):
        raise HTTPException(404, "Không tìm thấy file")
    media = {"png": "image/png", "csv": "text/csv; charset=utf-8", "geojson": "application/geo+json",
             "json": "application/json", "tif": "image/tiff", "txt": "text/plain; charset=utf-8"}
    ext = name.rsplit(".", 1)[-1].lower()
    return FileResponse(p, media_type=media.get(ext, "application/octet-stream"), filename=name,
                        content_disposition_type="inline" if ext in ("png", "geojson", "json") else "attachment")


@router.post("/jobs/{job_id}/cancel")
async def job_cancel(job_id: str, admin: dict = Depends(require_admin_user)):
    try:
        return J.cancel_job(job_id)
    except KeyError:
        raise HTTPException(404, "Không tìm thấy tác vụ")


@router.delete("/jobs/{job_id}")
async def job_delete(job_id: str, admin: dict = Depends(require_admin_user)):
    J.delete_job(job_id)
    return {"deleted": job_id}


# --------------------------------------------------------------------------
# MÔ HÌNH
# --------------------------------------------------------------------------
@router.get("/models")
async def models(task: Optional[str] = None, admin: dict = Depends(require_admin_user)):
    return _jsonable(MR.list_models(task))


@router.delete("/models/{model_id}")
async def model_delete(model_id: str, admin: dict = Depends(require_admin_user)):
    if not MR.get_meta(model_id):
        raise HTTPException(404, "Không tìm thấy mô hình")
    MR.delete_model(model_id)
    return {"deleted": model_id}
