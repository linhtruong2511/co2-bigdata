import os
import glob
import io
import csv
from datetime import datetime, timezone
from typing import List, Optional

import requests
import duckdb
import pandas as pd
from pydantic import BaseModel
from fastapi import APIRouter, Request, HTTPException, Depends, UploadFile, File, BackgroundTasks
from fastapi.responses import StreamingResponse, FileResponse
from sqlalchemy import select, update, insert
from sqlalchemy.ext.asyncio import AsyncSession
from geoalchemy2.functions import ST_SetSRID, ST_MakePoint

from db.session import get_db_session
from db.models import GroundStation, StationMeasurement
from schemas.station import StationItem

GEONODE_INTERNAL_URL = os.getenv("GEONODE_INTERNAL_URL", "http://django:8000")
DATA_DIR = os.getenv("DATA_DIR", "/data")
PARQUET_DIR = os.path.join(DATA_DIR, "parquet")

router = APIRouter(prefix="/api/co2/admin", tags=["Admin"])


def require_admin_user(request: Request) -> dict:
    """
    Xác thực phiên đăng nhập GeoNode và kiểm tra quyền Quản trị viên (Admin/Staff/Superuser).
    Trả về dict user_profile nếu hợp lệ; ném HTTPException 403 nếu không đủ quyền.
    """
    sessionid = request.cookies.get("sessionid")
    if not sessionid:
        raise HTTPException(
            status_code=403,
            detail="Quyền truy cập bị từ chối: Yêu cầu quyền quản trị viên."
        )

    try:
        geonode_base = GEONODE_INTERNAL_URL.rstrip("/")
        res = requests.get(
            f"{geonode_base}/api/v2/userinfo/",
            cookies={"sessionid": sessionid},
            timeout=3.0
        )
        if res.status_code == 200:
            raw_data = res.json()
            groups = raw_data.get("groups", [])
            is_admin = (
                "admin" in groups or
                raw_data.get("is_superuser", False) or
                raw_data.get("is_staff", False)
            )
            if is_admin:
                return {
                    "username": raw_data.get("preferred_username") or raw_data.get("username") or raw_data.get("name") or "admin",
                    "email": raw_data.get("email"),
                    "is_superuser": True,
                    "is_staff": True,
                    "groups": groups,
                }
    except Exception:
        pass

    raise HTTPException(
        status_code=403,
        detail="Quyền truy cập bị từ chối: Yêu cầu quyền quản trị viên."
    )


@router.get("/check-access")
def check_admin_access(admin: dict = Depends(require_admin_user)):
    """Endpoint kiểm tra nhanh quyền Admin."""
    return {"status": "ok", "admin": admin}


# ==============================================================
# 1. SATELLITE DATA LAKE MANAGEMENT ENDPOINTS
# ==============================================================

class PartitionSummary(BaseModel):
    satellite: str
    year: int
    month: str
    file_count: int
    size_mb: float
    soundings: int
    path: str


@router.get("/satellite/partitions", response_model=List[PartitionSummary])
def list_satellite_partitions(admin: dict = Depends(require_admin_user)):
    """Quét và thống kê danh sách phân vùng Parquet trong Data Lake."""
    results = []
    if not os.path.exists(PARQUET_DIR):
        return results

    con = duckdb.connect()
    try:
        for root, dirs, files in os.walk(PARQUET_DIR):
            parquet_files = [f for f in files if f.endswith(".parquet")]
            if parquet_files:
                parts = root.replace("\\", "/").split("/")
                year_part = next((p for p in parts if p.startswith("year=")), None)
                month_part = next((p for p in parts if p.startswith("month=")), None)
                sat_part = "OCO2"
                for p in parts:
                    if p.upper() in ["OCO2", "GOSAT2"]:
                        sat_part = p.upper()
                        break

                year_val = int(year_part.split("=")[1]) if year_part else 0
                month_val = month_part.split("=")[1] if month_part else "01"

                total_size = sum(os.path.getsize(os.path.join(root, f)) for f in parquet_files)
                size_mb = round(total_size / (1024 * 1024), 2)

                try:
                    parquet_glob = os.path.join(root, "*.parquet").replace("\\", "/")
                    cnt = con.execute(f"SELECT count(*) FROM read_parquet('{parquet_glob}')").fetchone()[0]
                except Exception:
                    cnt = 0

                results.append(PartitionSummary(
                    satellite=sat_part,
                    year=year_val,
                    month=month_val,
                    file_count=len(parquet_files),
                    size_mb=size_mb,
                    soundings=cnt,
                    path=root
                ))
    finally:
        con.close()

    results.sort(key=lambda x: (x.satellite, x.year, x.month), reverse=True)
    return results


@router.post("/satellite/verify")
def verify_satellite_lake(admin: dict = Depends(require_admin_user)):
    """Kiểm tra tính toàn vẹn của tất cả các file Parquet bằng DuckDB scan."""
    parquet_glob = os.path.join(PARQUET_DIR, "**", "*.parquet").replace("\\", "/")
    files = glob.glob(parquet_glob, recursive=True)
    if not files:
        return {"status": "ok", "total_files": 0, "message": "Chưa có file Parquet nào trong kho."}

    con = duckdb.connect()
    errors = []
    try:
        for f in files:
            f_posix = f.replace("\\", "/")
            try:
                con.execute(f"SELECT count(*) FROM read_parquet('{f_posix}')").fetchone()
            except Exception as e:
                errors.append({"file": f, "error": str(e)})
    finally:
        con.close()

    return {
        "status": "ok" if not errors else "has_errors",
        "total_files": len(files),
        "errors": errors
    }


class IngestSelectedRequest(BaseModel):
    satellite: str = "OCO2"
    file_paths: List[str]
    force: bool = False


@router.get("/satellite/raw-files")
def list_raw_satellite_files(
    satellite: str = "OCO2",
    status: Optional[str] = "all",
    admin: dict = Depends(require_admin_user)
):
    from etl.batch_ingest import find_raw_files, parse_granule_partition
    raw_files = find_raw_files(satellite)

    # Quét tập hợp các tệp Parquet đã tồn tại
    existing_parquets = set()
    if os.path.exists(PARQUET_DIR):
        for root, _, files in os.walk(PARQUET_DIR):
            for f in files:
                if f.endswith(".parquet"):
                    existing_parquets.add(os.path.splitext(f)[0])

    results = []
    unprocessed_count = 0
    imported_count = 0

    for fpath in raw_files:
        basename = os.path.splitext(os.path.basename(fpath))[0]
        is_imported = basename in existing_parquets
        if is_imported:
            imported_count += 1
            file_status = "imported"
        else:
            unprocessed_count += 1
            file_status = "unprocessed"

        if status != "all" and status != file_status:
            continue

        stat = os.stat(fpath)
        year, month = parse_granule_partition(fpath, satellite)
        results.append({
            "filename": os.path.basename(fpath),
            "full_path": fpath.replace("\\", "/"),
            "size_mb": round(stat.st_size / (1024 * 1024), 2),
            "year": int(year) if year.isdigit() else 0,
            "month": month,
            "status": file_status,
            "modified_time": datetime.fromtimestamp(stat.st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        })

    return {
        "satellite": satellite,
        "total_raw": len(raw_files),
        "unprocessed_count": unprocessed_count,
        "imported_count": imported_count,
        "files": results
    }


@router.post("/satellite/ingest-selected")
def start_ingest_selected(
    payload: IngestSelectedRequest,
    background_tasks: BackgroundTasks,
    admin: dict = Depends(require_admin_user)
):
    from etl.batch_ingest import run_batch_ingestion, get_ingest_state
    state = get_ingest_state()
    if state["status"] == "running":
        raise HTTPException(status_code=400, detail="Một tác vụ nạp dữ liệu khác đang được xử lý.")

    if not payload.file_paths:
        raise HTTPException(status_code=400, detail="Danh sách tệp nạp không được để trống.")

    background_tasks.add_task(
        run_batch_ingestion,
        satellite=payload.satellite,
        force=payload.force,
        specific_files=payload.file_paths
    )

    return {
        "status": "started",
        "message": f"Đã bắt đầu nạp ngầm {len(payload.file_paths)} tệp dữ liệu.",
        "total_queued": len(payload.file_paths)
    }


@router.get("/satellite/partitions-tree")
def get_satellite_partitions_tree(
    satellite: Optional[str] = None,
    admin: dict = Depends(require_admin_user)
):
    """Quét và gom nhóm phân vùng Parquet thành cây 3 tầng: Năm -> Tháng -> Tệp."""
    if not os.path.exists(PARQUET_DIR):
        return []

    con = duckdb.connect()
    tree = {}

    try:
        for root, dirs, files in os.walk(PARQUET_DIR):
            parquet_files = [f for f in files if f.endswith(".parquet")]
            if not parquet_files:
                continue

            parts = root.replace("\\", "/").split("/")
            sat_part = "OCO2"
            for p in parts:
                if "OCO2" in p.upper():
                    sat_part = "OCO2"
                    break
                elif "GOSAT2" in p.upper():
                    sat_part = "GOSAT2"
                    break

            if satellite and satellite != "all" and sat_part != satellite:
                continue

            year_part = next((p for p in parts if p.startswith("year=")), None)
            month_part = next((p for p in parts if p.startswith("month=")), None)
            if not year_part or not month_part:
                continue

            year_val = int(year_part.split("=")[1])
            month_val = month_part.split("=")[1]

            if year_val not in tree:
                tree[year_val] = {}
            if month_val not in tree[year_val]:
                tree[year_val][month_val] = []

            for pf in parquet_files:
                full_p = os.path.join(root, pf).replace("\\", "/")
                fsize = round(os.path.getsize(full_p) / (1024 * 1024), 2)
                try:
                    cnt = con.execute(f"SELECT count(*) FROM read_parquet('{full_p}')").fetchone()[0]
                except Exception:
                    cnt = 0
                tree[year_val][month_val].append({
                    "filename": pf,
                    "satellite": sat_part,
                    "size_mb": fsize,
                    "soundings": cnt,
                    "path": full_p
                })
    finally:
        con.close()

    result = []
    for y in sorted(tree.keys(), reverse=True):
        months_list = []
        year_files_count = 0
        year_size_mb = 0.0
        year_soundings = 0

        for m in sorted(tree[y].keys(), reverse=True):
            m_files = tree[y][m]
            m_size = round(sum(f["size_mb"] for f in m_files), 2)
            m_soundings = sum(f["soundings"] for f in m_files)
            year_files_count += len(m_files)
            year_size_mb += m_size
            year_soundings += m_soundings

            months_list.append({
                "month": m,
                "file_count": len(m_files),
                "size_mb": m_size,
                "soundings": m_soundings,
                "files": m_files
            })

        result.append({
            "year": y,
            "total_files": year_files_count,
            "total_size_mb": round(year_size_mb, 2),
            "total_soundings": year_soundings,
            "months": months_list
        })

    return result


@router.get("/satellite/export")
def export_satellite_partition(
    satellite: str = "OCO2",
    year: int = 2023,
    month: Optional[str] = None,
    file_name: Optional[str] = None,
    format: str = "csv",
    limit: int = 10000,
    admin: dict = Depends(require_admin_user)
):
    """Xuất tập dữ liệu Parquet đã làm sạch theo Năm, Tháng, hoặc File đơn lẻ."""
    if not os.path.exists(PARQUET_DIR):
        raise HTTPException(status_code=404, detail="Thư mục Parquet Lake chưa được khởi tạo.")

    # 1. Tìm các tệp thực tế trên đĩa
    if file_name:
        target_files = glob.glob(os.path.join(PARQUET_DIR, "**", file_name).replace("\\", "/"), recursive=True)
        if not target_files:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy file: {file_name}")
        if format.lower() == "parquet":
            return FileResponse(target_files[0], filename=file_name, media_type="application/octet-stream")
    elif month:
        mm = str(month).zfill(2)
        pattern = os.path.join(PARQUET_DIR, f"satellite={satellite}", f"year={year}", f"month={mm}", "*.parquet").replace("\\", "/")
        target_files = glob.glob(pattern)
        if not target_files:
            pattern2 = os.path.join(PARQUET_DIR, f"year={year}", f"month={mm}", "*.parquet").replace("\\", "/")
            target_files = glob.glob(pattern2)
        if not target_files:
            target_files = [
                f.replace("\\", "/") for f in glob.glob(os.path.join(PARQUET_DIR, "**", f"year={year}", f"month={mm}", "*.parquet"), recursive=True)
                if satellite.upper() in f.upper()
            ]
    else:
        pattern = os.path.join(PARQUET_DIR, f"satellite={satellite}", f"year={year}", "**", "*.parquet").replace("\\", "/")
        target_files = glob.glob(pattern, recursive=True)
        if not target_files:
            pattern2 = os.path.join(PARQUET_DIR, f"year={year}", "**", "*.parquet").replace("\\", "/")
            target_files = glob.glob(pattern2, recursive=True)

    if not target_files:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy dữ liệu Parquet cho tiêu chí: Vệ tinh {satellite}, Năm {year}, Tháng {month or 'tất cả'}")

    posix_files = [f.replace("\\", "/") for f in target_files]
    file_list_str = ", ".join(f"'{f}'" for f in posix_files)
    limit_clause = f"LIMIT {limit}" if limit and limit > 0 else ""

    con = duckdb.connect()
    try:
        sample_file = posix_files[0]
        col_tuples = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{sample_file}')").fetchall()
        col_names = {c[0] for c in col_tuples}

        time_col = "time AS timestamp" if "time" in col_names else ("timestamp" if "timestamp" in col_names else "NOW() AS timestamp")
        lat_col = "latitude" if "latitude" in col_names else "0.0 AS latitude"
        lon_col = "longitude" if "longitude" in col_names else "0.0 AS longitude"
        xco2_col = "xco2" if "xco2" in col_names else "0.0 AS xco2"
        flag_col = "xco2_quality_flag" if "xco2_quality_flag" in col_names else "0 AS xco2_quality_flag"
        source_col = "source" if "source" in col_names else f"'{satellite}' AS source"

        query = f"""
            SELECT {time_col}, {lat_col}, {lon_col}, {xco2_col}, {flag_col}, {source_col}
            FROM read_parquet([{file_list_str}])
            {limit_clause}
        """
        df = con.execute(query).fetchdf()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Lỗi truy vấn Parquet: {str(e)}")
    finally:
        con.close()

    stream = io.StringIO()
    df.to_csv(stream, index=False)
    stream.seek(0)

    export_name = file_name.replace(".parquet", ".csv") if file_name else f"export_{satellite}_{year}_{month or 'all'}.csv"
    return StreamingResponse(
        iter([stream.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={export_name}"}
    )


# ==============================================================
# 2. GROUND STATIONS MANAGEMENT ENDPOINTS
# ==============================================================

class StationCreate(BaseModel):
    station_code: str
    station_name: str
    latitude: float
    longitude: float
    address: Optional[str] = None
    station_id: Optional[str] = None
    status: int = 0


class StationUpdate(BaseModel):
    station_name: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    address: Optional[str] = None
    status: Optional[int] = None


@router.post("/stations", response_model=StationItem)
async def create_ground_station(
    payload: StationCreate,
    admin: dict = Depends(require_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """Tạo mới trạm quan trắc mặt đất kèm tọa độ PostGIS."""
    code = payload.station_code.strip()
    existing = await db.execute(select(GroundStation).where(GroundStation.station_code == code))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail=f"Mã trạm '{code}' đã tồn tại.")

    geom_point = ST_SetSRID(ST_MakePoint(payload.longitude, payload.latitude), 4326)
    new_station = GroundStation(
        station_code=code,
        station_id=payload.station_id or code,
        station_name=payload.station_name.strip(),
        latitude=payload.latitude,
        longitude=payload.longitude,
        address=payload.address,
        status=payload.status,
        has_data=False,
        created_at=datetime.now(timezone.utc),
        geom=geom_point
    )
    db.add(new_station)
    await db.commit()
    await db.refresh(new_station)
    return StationItem(
        station_code=new_station.station_code,
        station_id=new_station.station_id,
        station_name=new_station.station_name,
        latitude=new_station.latitude,
        longitude=new_station.longitude,
        address=new_station.address,
        status=new_station.status,
        has_data=new_station.has_data,
        created_at=new_station.created_at.isoformat() if new_station.created_at else None
    )


@router.put("/stations/{station_code}", response_model=StationItem)
async def update_ground_station(
    station_code: str,
    payload: StationUpdate,
    admin: dict = Depends(require_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """Cập nhật thông tin trạm quan trắc mặt đất."""
    stmt = select(GroundStation).where(GroundStation.station_code == station_code.strip())
    res = await db.execute(stmt)
    station = res.scalar_one_or_none()
    if not station:
        raise HTTPException(status_code=404, detail="Không tìm thấy trạm quan trắc.")

    if payload.station_name is not None:
        station.station_name = payload.station_name.strip()
    if payload.address is not None:
        station.address = payload.address
    if payload.status is not None:
        station.status = payload.status
    if payload.latitude is not None and payload.longitude is not None:
        station.latitude = payload.latitude
        station.longitude = payload.longitude
        station.geom = ST_SetSRID(ST_MakePoint(payload.longitude, payload.latitude), 4326)

    await db.commit()
    await db.refresh(station)
    return StationItem(
        station_code=station.station_code,
        station_id=station.station_id,
        station_name=station.station_name,
        latitude=station.latitude,
        longitude=station.longitude,
        address=station.address,
        status=station.status,
        has_data=station.has_data,
        created_at=station.created_at.isoformat() if station.created_at else None
    )


@router.get("/stations/template-csv")
async def download_station_template(admin: dict = Depends(require_admin_user)):
    """Trả về file CSV mẫu chuẩn để nạp dữ liệu đo đạc."""
    columns = [
        "station_code", "time", "co", "no", "no2", "nox", "o3", "so2",
        "pm2_5", "pm10", "temperature", "humidity", "pressure",
        "wind_speed", "wind_direction", "radiation", "rainfall"
    ]
    sample_row = [
        "HAN_MYDINH", "2026-10-25 08:00:00", "0.85", "12.4", "24.1", "36.5",
        "45.2", "8.1", "28.4", "55.0", "26.5", "72.0", "1012.3", "2.4", "135.0", "450.0", "0.0"
    ]
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(columns)
    writer.writerow(sample_row)
    stream.seek(0)

    return StreamingResponse(
        iter([stream.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=measurements_template.csv"}
    )


@router.post("/stations/measurements/import-csv")
async def import_station_measurements_csv(
    file: UploadFile = File(...),
    admin: dict = Depends(require_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """Nhận và xử lý file CSV nạp dữ liệu đo đạc của trạm vào PostgreSQL."""
    if not file.filename.endswith(".csv"):
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ file định dạng .csv")

    content = await file.read()
    try:
        df = pd.read_csv(io.BytesIO(content))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Không thể đọc file CSV: {str(e)}")

    required_cols = {"station_code", "time"}
    if not required_cols.issubset(df.columns):
        raise HTTPException(status_code=400, detail="File CSV phải có tối thiểu 2 cột: 'station_code' và 'time'")

    station_codes_in_file = df["station_code"].dropna().unique().tolist()
    stmt = select(GroundStation.station_code).where(GroundStation.station_code.in_(station_codes_in_file))
    existing_codes = set((await db.execute(stmt)).scalars().all())

    invalid_codes = set(station_codes_in_file) - existing_codes
    if invalid_codes:
        raise HTTPException(
            status_code=400,
            detail=f"Các mã trạm sau không tồn tại trong hệ thống: {', '.join(invalid_codes)}"
        )

    records_to_insert = []
    affected_stations = set()

    for idx, row in df.iterrows():
        try:
            time_val = pd.to_datetime(row["time"]).to_pydatetime()
            if time_val.tzinfo is None:
                time_val = time_val.replace(tzinfo=timezone.utc)
        except Exception:
            raise HTTPException(status_code=400, detail=f"Dòng {idx + 2}: Định dạng cột 'time' không hợp lệ ({row['time']})")

        st_code = str(row["station_code"]).strip()
        affected_stations.add(st_code)

        rec = {
            "station_code": st_code,
            "time": time_val,
            "co": float(row["co"]) if pd.notnull(row.get("co")) else None,
            "no": float(row["no"]) if pd.notnull(row.get("no")) else None,
            "no2": float(row["no2"]) if pd.notnull(row.get("no2")) else None,
            "nox": float(row["nox"]) if pd.notnull(row.get("nox")) else None,
            "o3": float(row["o3"]) if pd.notnull(row.get("o3")) else None,
            "so2": float(row["so2"]) if pd.notnull(row.get("so2")) else None,
            "pm1": float(row["pm1"]) if pd.notnull(row.get("pm1")) else None,
            "pm2_5": float(row["pm2_5"]) if pd.notnull(row.get("pm2_5")) else None,
            "pm10": float(row["pm10"]) if pd.notnull(row.get("pm10")) else None,
            "tsp": float(row["tsp"]) if pd.notnull(row.get("tsp")) else None,
            "temperature": float(row["temperature"]) if pd.notnull(row.get("temperature")) else None,
            "humidity": float(row["humidity"]) if pd.notnull(row.get("humidity")) else None,
            "pressure": float(row["pressure"]) if pd.notnull(row.get("pressure")) else None,
            "wind_speed": float(row["wind_speed"]) if pd.notnull(row.get("wind_speed")) else None,
            "wind_direction": float(row["wind_direction"]) if pd.notnull(row.get("wind_direction")) else None,
            "radiation": float(row["radiation"]) if pd.notnull(row.get("radiation")) else None,
            "rainfall": float(row["rainfall"]) if pd.notnull(row.get("rainfall")) else None,
        }
        records_to_insert.append(rec)

    if records_to_insert:
        await db.execute(insert(StationMeasurement), records_to_insert)
        await db.execute(
            update(GroundStation)
            .where(GroundStation.station_code.in_(list(affected_stations)))
            .values(has_data=True)
        )
        await db.commit()

    return {
        "status": "success",
        "imported_records": len(records_to_insert),
        "affected_stations": list(affected_stations)
    }


@router.get("/stations/export")
async def export_station_measurements(
    station_code: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    admin: dict = Depends(require_admin_user),
    db: AsyncSession = Depends(get_db_session)
):
    """Xuất chuỗi dữ liệu đo đạc của trạm ra file CSV."""
    stmt = (
        select(StationMeasurement)
        .where(StationMeasurement.station_code == station_code.strip())
        .order_by(StationMeasurement.time.asc())
    )
    res = await db.execute(stmt)
    records = res.scalars().all()

    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow([
        "station_code", "time", "co", "no2", "o3", "pm2_5", "pm10",
        "temperature", "humidity", "wind_speed", "wind_direction"
    ])
    for r in records:
        writer.writerow([
            r.station_code, r.time.isoformat(), r.co, r.no2, r.o3,
            r.pm2_5, r.pm10, r.temperature, r.humidity, r.wind_speed, r.wind_direction
        ])
    stream.seek(0)

    return StreamingResponse(
        iter([stream.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={station_code}_measurements.csv"}
    )
