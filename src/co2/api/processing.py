"""Phân hệ Xử lý dữ liệu (admin): hợp đồng API giữ nguyên `legacy/co2_app/routes/processing.py`
để giao diện `web/src/views/admin/processing` chạy không đổi (chỉ khác tiền tố `/api/v1/admin/processing`
và xác thực JWT chung của app).

  Dữ liệu đầu vào : GET /overview, GET|POST /inputs/{kind}, DELETE /inputs/{kind}/{name}, GET /stations
  Vùng            : GET /regions, POST /regions/preview
  Phương pháp     : GET /methods
  Tác vụ          : POST /jobs/{job_type}, GET /jobs, GET /jobs/{id}, GET /jobs/{id}/log,
                    GET /jobs/{id}/files/{name}, POST /jobs/{id}/cancel, DELETE /jobs/{id}
  Mô hình         : GET /models, DELETE /models/{id}

Logic nằm ở `co2.analysis` (không import ngược `co2.api`). Việc nặng/đồng bộ (đọc S3, đọc shapefile,
quét thư mục) chạy trong threadpool. Tác vụ chạy nền là tiến trình con, xem `co2.analysis.jobs`.
Tác vụ chưa port trả 501 (`jobs.IMPLEMENTED_JOB_TYPES`).
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import zipfile
from typing import Annotated, Any

from fastapi import APIRouter, Body, File, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from co2.analysis import catalog, jobs, model_registry
from co2.analysis import datasources as ds
from co2.analysis.paths import INPUT_KINDS, ensure_dirs, input_dir, safe_name
from co2.analysis.regions import list_presets, load_region
from co2.api.auth import CurrentUserDep

router = APIRouter(prefix="/admin/processing", tags=["admin-processing"])

ALLOWED_EXT = {
    "stations": {".csv"},
    "station_meta": {".csv"},
    "ground_mobile": {".csv"},
    "xco2": {".csv"},
    "regions": {
        ".shp",
        ".shx",
        ".dbf",
        ".prj",
        ".cpg",
        ".sbn",
        ".sbx",
        ".geojson",
        ".json",
        ".zip",
    },
}
# Phần mở rộng đi kèm .shp phải xoá cùng khi xoá ranh giới
SHAPEFILE_SIDECARS = (".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx")
MEDIA_TYPES = {
    "png": "image/png",
    "csv": "text/csv; charset=utf-8",
    "geojson": "application/geo+json",
    "json": "application/json",
    "tif": "image/tiff",
    "txt": "text/plain; charset=utf-8",
}
UPLOAD_CHUNK = 4 * 1024 * 1024


def _jsonable(obj: Any) -> Any:
    return json.loads(json.dumps(obj, default=str))


def _max_concurrent() -> int:
    return int(os.getenv("PROCESSING_MAX_CONCURRENT", "2"))


def _extract_zip(data: bytes, dest: str, allowed: set[str]) -> list[str]:
    """Giải nén các tệp có phần mở rộng hợp lệ vào `dest`; chỉ lấy tên tệp (chặn zip-slip)."""
    saved: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for zi in z.infolist():
            if zi.is_dir():
                continue
            zn = safe_name(zi.filename)  # chặn zip-slip: chỉ lấy tên tệp
            if os.path.splitext(zn)[1].lower() in allowed:
                with open(os.path.join(dest, zn), "wb") as f:
                    f.write(z.read(zi))
                saved.append(zn)
    return saved


def _check_kind(kind: str) -> None:
    if kind not in INPUT_KINDS:
        raise HTTPException(404, "Loại dữ liệu không hợp lệ")


# --------------------------------------------------------------------------
# DỮ LIỆU ĐẦU VÀO
# --------------------------------------------------------------------------
def _ground_mobile_info() -> dict[str, Any]:
    info: dict[str, Any] = {"files": ds.list_input_files("ground_mobile")}
    try:
        gm = ds.load_ground_mobile(drop_saturated=False)
        info.update(
            rows=len(gm),
            saturated=int(gm["saturated"].sum()),
            with_xy=int(gm["lat"].notna().sum()),
            start=str(gm["datetime"].min()),
            end=str(gm["datetime"].max()),
        )
    except Exception as e:  # noqa: BLE001 – chưa có dữ liệu / sai định dạng: hiện lỗi trên giao diện, không sập
        info["error"] = str(e)
    return info


@router.get("/overview")
async def processing_overview() -> Any:
    """Tình trạng các nguồn dữ liệu, thư viện và mô hình đã có.

    Ba lần dò kho dữ liệu (S3, Postgres, S3) chạy **song song**: hạ tầng tắt thì cả màn chỉ chờ một
    lần timeout kết nối (`datasources.CONNECT_TIMEOUT_S`) thay vì cộng dồn.
    """
    ensure_dirs()
    gm_info, sources, meta, xco2, regions_, counts = await asyncio.gather(
        run_in_threadpool(_ground_mobile_info),
        run_in_threadpool(ds.list_station_sources),
        run_in_threadpool(ds.load_station_meta),
        run_in_threadpool(ds.xco2_inventory),
        run_in_threadpool(list_presets),
        run_in_threadpool(
            lambda: {
                t: len(model_registry.list_models(t)) for t in ("imputation", "co_co2", "xco2_co2")
            }
        ),
    )
    return _jsonable(
        {
            "inputs": {
                k: {"label": v, "files": ds.list_input_files(k)} for k, v in INPUT_KINDS.items()
            },
            "station_sources": sources,
            "station_meta_count": len(meta),
            "ground_mobile": gm_info,
            "xco2": xco2,
            "regions": regions_,
            "libraries": catalog.availability(),
            "models": counts,
        }
    )


@router.get("/inputs/{kind}")
async def list_inputs(kind: str) -> Any:
    _check_kind(kind)
    return await run_in_threadpool(ds.list_input_files, kind)


@router.post("/inputs/{kind}")
async def upload_inputs(kind: str, files: Annotated[list[UploadFile], File()]) -> Any:
    """Tải lên file dữ liệu (CSV; ranh giới: .geojson hoặc bộ shapefile / .zip)."""
    _check_kind(kind)
    d = input_dir(kind)
    saved: list[str] = []
    for up in files:
        try:
            name = safe_name(up.filename or "")
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        ext = os.path.splitext(name)[1].lower()
        if ext not in ALLOWED_EXT[kind]:
            raise HTTPException(400, f"{name}: định dạng {ext} không được hỗ trợ cho mục này")
        if ext == ".zip":
            data = await up.read()
            try:
                saved += await run_in_threadpool(
                    _extract_zip, data, d, ALLOWED_EXT[kind] - {".zip"}
                )
            except zipfile.BadZipFile as e:
                raise HTTPException(400, f"{name}: không phải tệp zip hợp lệ") from e
            continue
        dst = os.path.join(d, name)
        # Ghi vào tệp .part rồi đổi tên (nguyên tử); mọi thao tác đĩa chạy trong threadpool để không chặn event loop
        f = await run_in_threadpool(open, dst + ".part", "wb")
        try:
            while chunk := await up.read(UPLOAD_CHUNK):
                await run_in_threadpool(f.write, chunk)
        finally:
            await run_in_threadpool(f.close)
        await run_in_threadpool(os.replace, dst + ".part", dst)
        saved.append(name)
    return {"saved": saved, "files": await run_in_threadpool(ds.list_input_files, kind)}


@router.delete("/inputs/{kind}/{name}")
async def delete_input(kind: str, name: str) -> Any:
    _check_kind(kind)
    try:
        p = os.path.join(input_dir(kind), safe_name(name))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if not os.path.exists(p):
        raise HTTPException(404, "Không tìm thấy file")
    os.remove(p)
    if kind == "regions" and p.lower().endswith(".shp"):
        for ext in SHAPEFILE_SIDECARS:
            q = p[:-4] + ext
            if os.path.exists(q):
                os.remove(q)
    return {"deleted": name}


@router.get("/stations")
async def stations_inventory(source: Annotated[str, Query()] = "db") -> Any:
    """Danh sách trạm có dữ liệu theo giờ trong nguồn đã chọn (số giờ, thời gian, độ phủ CO, toạ độ)."""
    try:
        inv = await run_in_threadpool(ds.station_inventory, source)
    except Exception as e:
        raise HTTPException(400, str(e)) from e
    return _jsonable(inv.to_dict("records"))


# --------------------------------------------------------------------------
# VÙNG
# --------------------------------------------------------------------------
@router.get("/regions")
async def regions() -> Any:
    return await run_in_threadpool(list_presets)


@router.post("/regions/preview")
async def region_preview(spec: Annotated[dict[str, Any], Body()]) -> Any:
    """Trả về GeoJSON + khung bao của vùng để hiển thị trên bản đồ."""
    try:
        r = await run_in_threadpool(load_region, spec)
    except Exception as e:
        raise HTTPException(400, str(e)) from e
    if r is None:
        return {"region": None}
    # làm gọn hình (≈ 1/2000 khung bao) để truyền nhanh ra trình duyệt
    span = max(r.bbox[2] - r.bbox[0], r.bbox[3] - r.bbox[1])
    return {"region": r.describe(), "geojson": r.to_geojson(simplify=span / 2000)}


# --------------------------------------------------------------------------
# PHƯƠNG PHÁP
# --------------------------------------------------------------------------
@router.get("/methods")
async def methods() -> Any:
    return {
        "imputation": catalog.list_methods(),
        "scenarios": [s[0] for s in catalog.SCENARIOS],
        "xco2": catalog.list_xco2_methods(),
        "libraries": catalog.availability(),
        "job_types": jobs.JOB_TYPES,
    }


# --------------------------------------------------------------------------
# TÁC VỤ
# --------------------------------------------------------------------------
@router.post("/jobs/{job_type}")
async def submit_job(
    job_type: str, user: CurrentUserDep, params: Annotated[dict[str, Any] | None, Body()] = None
) -> Any:
    """Tạo tác vụ xử lý chạy nền. Trả về ngay; theo dõi tiến độ bằng GET /jobs/{id}."""
    params = params or {}
    if job_type not in jobs.JOB_TYPES:
        raise HTTPException(404, f"Loại tác vụ không hợp lệ: {job_type}")
    if job_type not in jobs.IMPLEMENTED_JOB_TYPES:
        raise HTTPException(
            501, f"Tác vụ '{jobs.JOB_TYPES[job_type]}' chưa được port sang nền tảng mới"
        )
    running = [
        j
        for j in await run_in_threadpool(jobs.list_jobs, 50)
        if j["status"] in ("queued", "running")
    ]
    limit = _max_concurrent()
    if len(running) >= limit:
        raise HTTPException(
            429, f"Đang có {len(running)} tác vụ chạy – chờ xong hoặc huỷ bớt (tối đa {limit})."
        )
    if params.get("region"):
        try:
            await run_in_threadpool(load_region, params["region"])
        except Exception as e:
            raise HTTPException(400, f"Vùng không hợp lệ: {e}") from e
    return await run_in_threadpool(jobs.create_job, job_type, params, user.username)


@router.get("/jobs")
async def jobs_list(job_type: str | None = None, limit: int = 100) -> Any:
    js = await run_in_threadpool(jobs.list_jobs, limit)
    if job_type:
        js = [j for j in js if j["type"] == job_type]
    return js


def _job_or_404(job_id: str) -> dict[str, Any]:
    try:
        j = jobs.get_job(job_id)
    except ValueError:
        j = None
    if not j:
        raise HTTPException(404, "Không tìm thấy tác vụ")
    return j


@router.get("/jobs/{job_id}")
async def job_get(job_id: str) -> Any:
    return await run_in_threadpool(_job_or_404, job_id)


@router.get("/jobs/{job_id}/log")
async def job_log(job_id: str, tail: int = 400) -> Any:
    return {"log": await run_in_threadpool(jobs.read_log, job_id, tail)}


@router.get("/jobs/{job_id}/files/{name}")
async def job_file(job_id: str, name: str) -> FileResponse:
    try:
        p = os.path.join(jobs.job_path(job_id), safe_name(name))
    except ValueError as e:
        raise HTTPException(404, "Không tìm thấy file") from e
    if not os.path.exists(p) or name == "job.json":
        raise HTTPException(404, "Không tìm thấy file")
    ext = name.rsplit(".", 1)[-1].lower()
    return FileResponse(
        p,
        media_type=MEDIA_TYPES.get(ext, "application/octet-stream"),
        filename=name,
        content_disposition_type="inline" if ext in ("png", "geojson", "json") else "attachment",
    )


@router.post("/jobs/{job_id}/cancel")
async def job_cancel(job_id: str) -> Any:
    try:
        return await run_in_threadpool(jobs.cancel_job, job_id)
    except (KeyError, ValueError) as e:
        raise HTTPException(404, "Không tìm thấy tác vụ") from e


@router.delete("/jobs/{job_id}")
async def job_delete(job_id: str) -> Any:
    try:
        await run_in_threadpool(jobs.delete_job, job_id)
    except ValueError as e:
        raise HTTPException(404, "Không tìm thấy tác vụ") from e
    return {"deleted": job_id}


# --------------------------------------------------------------------------
# MÔ HÌNH
# --------------------------------------------------------------------------
@router.get("/models")
async def models(task: str | None = None) -> Any:
    return _jsonable(await run_in_threadpool(model_registry.list_models, task))


@router.delete("/models/{model_id}")
async def model_delete(model_id: str) -> Any:
    try:
        exists = model_registry.get_meta(model_id)
    except ValueError:
        exists = None
    if not exists:
        raise HTTPException(404, "Không tìm thấy mô hình")
    await run_in_threadpool(model_registry.delete_model, model_id)
    return {"deleted": model_id}
