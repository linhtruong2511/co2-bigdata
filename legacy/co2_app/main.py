"""
CO2 Analytics Microservice & Telemetry Service.
FastAPI + DuckDB OLAP Engine + Apache Parquet Data Lake.
Integrated with GeoNode 4.x via Nginx Gateway and Same-Domain SSO.
"""
import os
import time
import glob
import platform
import psutil
from typing import Optional, List, Dict, Any, Union
import requests
import duckdb
import re
import pandas as pd
from fastapi import FastAPI, Request, Query, HTTPException, BackgroundTasks, APIRouter
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from contextlib import asynccontextmanager

from db.bootstrap import run_auto_bootstrap
from routes.stations import router as stations_router
from routes.admin import router as admin_router
from routes.processing import router as processing_router

from etl.batch_ingest import run_batch_ingestion, get_ingest_state
from publish.rasterizer import create_idw_geotiff
from publish.vectorizer import create_soundings_geojson
from publish.geonode_client import upload_to_geonode, check_execution_status

SERVICE_START_TIME = time.time()
GEONODE_INTERNAL_URL = os.getenv("GEONODE_INTERNAL_URL", "http://django:8000")
DATA_DIR = os.getenv("DATA_DIR", "/data")
PARQUET_DIR = os.path.join(DATA_DIR, "parquet")
TEMPLATES_DIR = os.path.join(os.path.dirname(__file__), "templates")
DASHBOARD_HTML_PATH = os.path.join(TEMPLATES_DIR, "dashboard.html")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Automatically bootstrap co2_db, PostGIS extension, Alembic migrations, and seed data
    run_auto_bootstrap()
    yield


app = FastAPI(
    title="CO2 Analytics & Spatiotemporal Service",
    lifespan=lifespan,
    description="Microservice phÃ¢n tÃ­ch dá»¯ liá»‡u lá»›n CO2 vá»‡ tinh (OCO-2, GOSAT-2) tÃ­ch há»£p GeoNode 4.x",
    version="1.2.0",
    docs_url="/api/co2/docs",
    openapi_url="/api/co2/openapi.json",
    redoc_url="/api/co2/redoc"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class IngestStartRequest(BaseModel):
    satellite: str = "OCO2"
    limit: Optional[int] = None
    force: bool = False


# ==========================================
# PYDANTIC SCHEMAS FOR ANALYTICS APIS
# ==========================================

class TimelineItem(BaseModel):
    satellite: str
    year: int
    months: List[str]


class DefaultSelection(BaseModel):
    satellite: str
    year: int
    month: str


class MetadataResponse(BaseModel):
    satellites: List[str]
    available_years: List[int]
    timeline: List[TimelineItem]
    default_selection: DefaultSelection


class Co2Stats(BaseModel):
    total_soundings: int
    mean_xco2: float
    stddev_xco2: float
    min_xco2: float
    max_xco2: float
    median_xco2: float


class TimeSeriesPoint(BaseModel):
    satellite: str
    year: int
    month: str
    mean_xco2: float
    count: int


class HistogramBin(BaseModel):
    bin_start: float
    bin_end: float
    count: int


class PointsResponse(BaseModel):
    count: int
    columns: List[str]
    data: List[List[Any]]


class RasterLayerItem(BaseModel):
    id: Union[str, int]
    name: str
    title: str
    alternate: str
    wms_url: str
    default_style: Optional[str] = None
    bbox: Optional[Dict[str, float]] = None
    thumbnail_url: Optional[str] = None


class PublishRequest(BaseModel):
    layer_type: str = "raster"  # "raster" or "vector"
    layer_name: str
    display_title: str
    min_lat: float
    max_lat: float
    min_lon: float
    max_lon: float
    year: Optional[int] = 2023
    month: Optional[Union[int, str]] = None
    satellites: List[str] = ["OCO2"]
    quality_flag: Optional[int] = 0
    resolution_km: float = 10.0
    interpolation_method: str = "idw"
    idw_power: float = 2.0
    idw_k_neighbors: int = 15
    max_features: int = 25000


# ==========================================
# 1. SYSTEM METRICS & HEALTH TELEMETRY
# ==========================================

@app.get("/api/co2/health")
def health_check():
    """Healthcheck endpoint cho Nginx vÃ  Docker."""
    con = duckdb.connect()
    duckdb_ver = con.execute("SELECT version()").fetchone()[0]
    con.close()

    gn_status = "unknown"
    try:
        r = requests.get(f"{GEONODE_INTERNAL_URL}/", timeout=2)
        gn_status = f"connected ({r.status_code})"
    except Exception as e:
        gn_status = f"unreachable ({str(e)})"

    return {
        "status": "healthy",
        "service": "co2_analytics_service",
        "timestamp": time.time(),
        "uptime_seconds": round(time.time() - SERVICE_START_TIME, 1),
        "duckdb_version": duckdb_ver,
        "geonode_status": gn_status,
        "data_dir": DATA_DIR
    }


@app.get("/api/co2/system/metrics")
def get_system_metrics():
    """
    Thu tháº­p thÃ´ng sá»‘ pháº§n cá»©ng cá»§a mÃ¡y Host vÃ  tÃ¬nh tráº¡ng tÃ i nguyÃªn CPU/RAM/á»” Ä‘Ä©a.
    """
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage(DATA_DIR)

    con = duckdb.connect()
    duckdb_ver = con.execute("SELECT version()").fetchone()[0]
    con.close()

    return {
        "host": {
            "os": platform.system(),
            "release": platform.release(),
            "architecture": platform.machine(),
            "processor": platform.processor() or "x86_64 Compatible",
            "python_version": platform.python_version()
        },
        "cpu": {
            "cores_logical": psutil.cpu_count(logical=True),
            "cores_physical": psutil.cpu_count(logical=False) or psutil.cpu_count(logical=True),
            "percent": psutil.cpu_percent(interval=None)
        },
        "memory": {
            "total_gb": round(mem.total / (1024 ** 3), 2),
            "used_gb": round(mem.used / (1024 ** 3), 2),
            "free_gb": round(mem.available / (1024 ** 3), 2),
            "percent": mem.percent
        },
        "disk": {
            "total_gb": round(disk.total / (1024 ** 3), 2),
            "used_gb": round(disk.used / (1024 ** 3), 2),
            "free_gb": round(disk.free / (1024 ** 3), 2),
            "percent": disk.percent,
            "path": DATA_DIR
        },
        "engine": {
            "duckdb_version": duckdb_ver,
            "mode": "Vectorized Columnar In-Memory"
        },
        "uptime_seconds": round(time.time() - SERVICE_START_TIME, 1)
    }


@app.get("/api/co2/user/me")
def get_current_user(request: Request):
    """
    SSO: Kiểm tra phiên đăng nhập với GeoNode qua sessionid cookie.
    Gọi endpoint chuẩn /api/v2/userinfo/ của GeoNode 4.x và chuẩn hóa hồ sơ người dùng.
    """
    sessionid = request.cookies.get("sessionid")
    if not sessionid:
        return {
            "authenticated": False,
            "message": "Không tìm thấy sessionid cookie. Vui lòng đăng nhập tại GeoNode."
        }

    try:
        cookies = {"sessionid": sessionid}
        geonode_base = GEONODE_INTERNAL_URL.rstrip("/")
        res = requests.get(
            f"{geonode_base}/api/v2/userinfo/",
            cookies=cookies,
            timeout=3
        )
        if res.status_code == 200:
            raw_data = res.json()
            groups = raw_data.get("groups", [])
            is_admin = "admin" in groups
            # Chuẩn hóa các trường thông tin người dùng cho React Frontend và Header
            user_profile = {
                "id": raw_data.get("sub"),
                "username": raw_data.get("preferred_username") or raw_data.get("name") or "GeoNode User",
                "name": raw_data.get("name"),
                "email": raw_data.get("email"),
                "groups": groups,
                "is_superuser": is_admin,
                "is_staff": is_admin,
                "perms": raw_data.get("perms", []),
                **raw_data
            }
            return {"authenticated": True, "user": user_profile}
        else:
            return {
                "authenticated": False,
                "status_code": res.status_code,
                "message": "Session cookie không hợp lệ hoặc đã hết hạn."
            }
    except Exception as e:
        return {"authenticated": False, "error": f"Lỗi kết nối tới GeoNode: {str(e)}"}


# ==========================================
# 2. DATA LAKE & INGESTION APIS
# ==========================================

@app.get("/api/co2/ingest/overview")
def get_ingestion_overview():
    """
    Thá»‘ng kÃª tá»•ng quan sá»‘ lÆ°á»£ng file gá»‘c vÃ  dung lÆ°á»£ng Data Lake Parquet.
    """
    oco2_raw = len(glob.glob(os.path.join(DATA_DIR, "raw", "OCO2", "**", "*.nc4"), recursive=True))
    gosat_raw = len(glob.glob(os.path.join(DATA_DIR, "raw", "GOSAT2", "**", "*.h5"), recursive=True))

    oco2_parquet = len(glob.glob(os.path.join(PARQUET_DIR, "satellite=OCO2", "**", "*.parquet"), recursive=True))
    gosat_parquet = len(glob.glob(os.path.join(PARQUET_DIR, "satellite=GOSAT2", "**", "*.parquet"), recursive=True))

    total_records = 0
    total_size_mb = 0.0

    all_parquets = glob.glob(os.path.join(PARQUET_DIR, "**", "*.parquet"), recursive=True)
    for p in all_parquets:
        try:
            total_size_mb += os.path.getsize(p) / (1024 * 1024)
        except OSError:
            pass

    if all_parquets:
        con = duckdb.connect()
        try:
            pattern = os.path.join(PARQUET_DIR, "satellite=*", "**", "*.parquet")
            matching = glob.glob(pattern, recursive=True)
            if matching:
                row = con.execute(f"SELECT count(*) FROM '{pattern}'").fetchone()
                total_records = row[0] if row else 0
        except Exception:
            total_records = 0
        finally:
            con.close()

    return {
        "raw_files": {
            "OCO2": oco2_raw,
            "GOSAT2": gosat_raw,
            "total": oco2_raw + gosat_raw
        },
        "parquet_files": {
            "OCO2": oco2_parquet,
            "GOSAT2": gosat_parquet,
            "total": oco2_parquet + gosat_parquet
        },
        "data_lake": {
            "total_soundings": total_records,
            "total_size_mb": round(total_size_mb, 2)
        }
    }


@app.post("/api/co2/ingest/start")
def start_ingestion(payload: IngestStartRequest, background_tasks: BackgroundTasks):
    """
    KÃ­ch hoáº¡t tiáº¿n trÃ¬nh import dá»¯ liá»‡u vá»‡ tinh cháº¡y ngáº§m (Background Task).
    """
    state = get_ingest_state()
    if state["status"] == "running":
        raise HTTPException(
            status_code=409,
            detail=f"Tiáº¿n trÃ¬nh Ingestion Ä‘ang cháº¡y cho vá»‡ tinh {state['satellite']}. Vui lÃ²ng Ä‘á»£i hoÃ n táº¥t."
        )

    background_tasks.add_task(
        run_batch_ingestion,
        satellite=payload.satellite,
        max_files=payload.limit,
        force=payload.force
    )

    return {
        "status": "started",
        "message": f"ÄÃ£ khá»Ÿi Ä‘á»™ng tiáº¿n trÃ¬nh import ngáº§m cho vá»‡ tinh {payload.satellite}.",
        "satellite": payload.satellite,
        "limit": payload.limit,
        "force": payload.force
    }


@app.get("/api/co2/ingest/status")
def get_ingestion_status():
    """Láº¥y tiáº¿n Ä‘á»™ thá»i gian thá»±c cá»§a tÃ¡c vá»¥ import."""
    return get_ingest_state()


# ==========================================
# 3. SPATIOTEMPORAL ANALYTICS APIS
# ==========================================

def extract_satellites(
    satellites: Optional[str] = None,
    satellite: Optional[str] = None,
    request: Optional[Request] = None
) -> List[str]:
    """
    TrÃ­ch xuáº¥t danh sÃ¡ch tÃªn vá»‡ tinh tá»« query params há»— trá»£ cáº£ 'satellites' vÃ  'satellite'.
    Há»— trá»£ danh sÃ¡ch nhiá»u tham sá»‘ (?satellites=A&satellites=B) hoáº·c phÃ¢n tÃ¡ch bá»Ÿi dáº¥u pháº©y (?satellites=A,B).
    """
    raw_list: List[str] = []
    if request:
        raw_list = request.query_params.getlist("satellites") or request.query_params.getlist("satellites[]")
    if not raw_list and satellites:
        raw_list = [satellites]
    if not raw_list and satellite:
        raw_list = [satellite]

    result: List[str] = []
    for item in raw_list:
        for s in str(item).split(","):
            s_clean = s.strip()
            if s_clean and s_clean not in result:
                result.append(s_clean)
    return result


QUARTER_MONTHS_MAP: Dict[str, List[str]] = {
    "Q1": ["01", "02", "03"],
    "Q2": ["04", "05", "06"],
    "Q3": ["07", "08", "09"],
    "Q4": ["10", "11", "12"],
}


def get_parquet_sources(
    satellites: Optional[List[str]] = None,
    year: Optional[int] = None,
    month: Optional[Union[str, int]] = None
) -> List[str]:
    """
    XÃ¡c Ä‘á»‹nh danh sÃ¡ch Ä‘Æ°á»ng dáº«n glob Parquet phÃ¢n vÃ¹ng Hive theo bá»™ lá»c vá»‡ tinh, nÄƒm vÃ  thÃ¡ng.
    Tráº£ vá» danh sÃ¡ch cÃ¡c máº«u Ä‘Æ°á»ng dáº«n POSIX há»£p lá»‡ cÃ³ dá»¯ liá»‡u thá»±c táº¿.
    """
    valid_sources: List[str] = []
    if satellites and len(satellites) > 0:
        sat_dirs = [s for s in satellites if s]
    else:
        sat_dirs = []
        if os.path.exists(PARQUET_DIR):
            for d in os.listdir(PARQUET_DIR):
                if d.startswith("satellite="):
                    sat_dirs.append(d.split("=", 1)[1])
        if not sat_dirs:
            sat_dirs = ["*"]

    target_months: Optional[List[str]] = None
    if month is not None:
        m_str = str(month).strip().upper()
        if m_str in QUARTER_MONTHS_MAP:
            target_months = QUARTER_MONTHS_MAP[m_str]
        elif m_str != "ALL":
            try:
                target_months = [f"{int(m_str):02d}"]
            except (ValueError, TypeError):
                target_months = [m_str.zfill(2)]

    for sat in sat_dirs:
        year_part = f"year={year}" if year is not None else "*"
        if target_months:
            for mo in target_months:
                pattern = os.path.join(PARQUET_DIR, f"satellite={sat}", year_part, f"month={mo}", "*.parquet")
                pattern_posix = pattern.replace("\\", "/")
                matching = glob.glob(pattern_posix)
                if matching:
                    valid_sources.append(pattern_posix)
        else:
            pattern = os.path.join(PARQUET_DIR, f"satellite={sat}", year_part, "*", "*.parquet")
            pattern_posix = pattern.replace("\\", "/")
            matching = glob.glob(pattern_posix)
            if matching:
                valid_sources.append(pattern_posix)

    return sorted(list(set(valid_sources)))


def parse_bbox_and_coords(
    bbox: Optional[str] = None,
    min_lat: Optional[float] = None,
    max_lat: Optional[float] = None,
    min_lon: Optional[float] = None,
    max_lon: Optional[float] = None,
) -> tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    """
    TrÃ­ch xuáº¥t vÃ  chuáº©n hÃ³a tá»a Ä‘á»™ há»™p bao (Bounding Box: min_lon, min_lat, max_lon, max_lat).
    """
    if bbox:
        try:
            parts = [float(p.strip()) for p in bbox.split(",")]
            if len(parts) == 4:
                return parts[1], parts[3], parts[0], parts[2]  # min_lat, max_lat, min_lon, max_lon
        except Exception:
            pass
    return min_lat, max_lat, min_lon, max_lon


def build_duckdb_filters(
    sources: List[str],
    quality_flag: Optional[int] = None,
    min_lat: Optional[float] = None,
    max_lat: Optional[float] = None,
    min_lon: Optional[float] = None,
    max_lon: Optional[float] = None,
    min_xco2: Optional[float] = None,
    max_xco2: Optional[float] = None,
) -> tuple[str, List[Any]]:
    """
    Táº¡o má»‡nh Ä‘á» WHERE chuáº©n hÃ³a vÃ  danh sÃ¡ch tham sá»‘ tÆ°Æ¡ng á»©ng cho DuckDB.
    """
    conditions: List[str] = []
    params: List[Any] = [sources]

    if quality_flag is not None and quality_flag >= 0:
        conditions.append("xco2_quality_flag = ?")
        params.append(int(quality_flag))

    if min_lat is not None and max_lat is not None:
        if min_lat > -90.0 or max_lat < 90.0:
            conditions.append("latitude BETWEEN ? AND ?")
            params.extend([float(min_lat), float(max_lat)])

    if min_lon is not None and max_lon is not None:
        if min_lon > -180.0 or max_lon < 180.0:
            conditions.append("longitude BETWEEN ? AND ?")
            params.extend([float(min_lon), float(max_lon)])

    if min_xco2 is not None:
        conditions.append("xco2 >= ?")
        params.append(float(min_xco2))

    if max_xco2 is not None:
        conditions.append("xco2 <= ?")
        params.append(float(max_xco2))

    where_clause = ""
    if conditions:
        where_clause = "WHERE " + " AND ".join(conditions)

    return where_clause, params


analytics_router = APIRouter(prefix="/api/co2", tags=["CO2 Analytics & Spatiotemporal Engine"])


@analytics_router.get("/metadata", response_model=MetadataResponse)
def get_metadata() -> MetadataResponse:
    """
    QuÃ©t cÃ¢y thÆ° má»¥c Data Lake Parquet tráº£ vá» danh sÃ¡ch vá»‡ tinh, cÃ¡c nÄƒm vÃ  thÃ¡ng cÃ³ sáºµn dá»¯ liá»‡u thá»±c táº¿.
    """
    sat_set: set[str] = set()
    year_set: set[int] = set()
    timeline_dict: Dict[tuple[str, int], set[str]] = {}

    if os.path.exists(PARQUET_DIR):
        for sat_entry in os.listdir(PARQUET_DIR):
            if not sat_entry.startswith("satellite="):
                continue
            sat_name = sat_entry.split("=", 1)[1]
            sat_dir = os.path.join(PARQUET_DIR, sat_entry)
            if not os.path.isdir(sat_dir):
                continue

            for yr_entry in os.listdir(sat_dir):
                if not yr_entry.startswith("year="):
                    continue
                try:
                    yr_val = int(yr_entry.split("=", 1)[1])
                except ValueError:
                    continue
                yr_dir = os.path.join(sat_dir, yr_entry)
                if not os.path.isdir(yr_dir):
                    continue

                for mo_entry in os.listdir(yr_dir):
                    if not mo_entry.startswith("month="):
                        continue
                    mo_val = mo_entry.split("=", 1)[1].zfill(2)
                    mo_dir = os.path.join(yr_dir, mo_entry)
                    if not os.path.isdir(mo_dir):
                        continue

                    has_parquet = any(f.endswith(".parquet") for f in os.listdir(mo_dir))
                    if has_parquet:
                        sat_set.add(sat_name)
                        year_set.add(yr_val)
                        key = (sat_name, yr_val)
                        if key not in timeline_dict:
                            timeline_dict[key] = set()
                        timeline_dict[key].add(mo_val)

    satellites = sorted(list(sat_set))
    available_years = sorted(list(year_set))
    timeline: List[TimelineItem] = []
    for (sat_name, yr_val), months in sorted(timeline_dict.items(), key=lambda x: (x[0][0], x[0][1])):
        timeline.append(TimelineItem(
            satellite=sat_name,
            year=yr_val,
            months=sorted(list(months))
        ))

    default_sel = DefaultSelection(satellite="OCO2", year=2023, month="02")
    if timeline:
        found_oco2 = False
        for item in timeline:
            if item.satellite == "OCO2" and item.year == 2023 and "02" in item.months:
                found_oco2 = True
                break
        if not found_oco2:
            last = timeline[-1]
            default_sel = DefaultSelection(
                satellite=last.satellite,
                year=last.year,
                month=last.months[-1]
            )

    return MetadataResponse(
        satellites=satellites,
        available_years=available_years,
        timeline=timeline,
        default_selection=default_sel
    )


@analytics_router.get("/geonode/raster-layers", response_model=List[RasterLayerItem])
def get_geonode_raster_layers(request: Request) -> List[RasterLayerItem]:
    """
    Lấy danh sách các dataset kiểu raster (.tif) từ GeoNode để làm lớp nền cho bản đồ.
    """
    sessionid = request.cookies.get("sessionid", "")
    csrftoken = request.cookies.get("csrftoken", "")
    headers = {
        "Referer": f"{GEONODE_INTERNAL_URL}/",
    }
    cookies = {
        "sessionid": sessionid,
        "csrftoken": csrftoken,
    }
    target_url = f"{GEONODE_INTERNAL_URL}/api/v2/datasets/?filter{{subtype}}=raster&page_size=100"
    try:
        resp = requests.get(target_url, headers=headers, cookies=cookies, timeout=10)
        if resp.status_code != 200:
            return []
        data = resp.json()
        datasets = data.get("datasets", [])
        result: List[RasterLayerItem] = []
        for d in datasets:
            name = d.get("name") or ""
            title = d.get("title") or name
            alternate = d.get("alternate") or f"geonode:{name}"
            pk = d.get("pk") or d.get("id") or name

            # Kiểm tra default style
            def_style_obj = d.get("default_style")
            def_style = (
                def_style_obj.get("name")
                if isinstance(def_style_obj, dict)
                else (str(def_style_obj) if def_style_obj else None)
            )

            # Kiểm tra bbox
            bbox_dict = None
            ll_bbox = d.get("ll_bbox_polygon")
            if isinstance(ll_bbox, dict) and "coordinates" in ll_bbox:
                coords = ll_bbox["coordinates"][0]
                lons = [c[0] for c in coords]
                lats = [c[1] for c in coords]
                bbox_dict = {
                    "min_lon": min(lons),
                    "max_lon": max(lons),
                    "min_lat": min(lats),
                    "max_lat": max(lats),
                }

            # Kiểm tra thumbnail
            thumb_url = None
            for link in d.get("links", []):
                if link.get("name") == "Thumbnail" and link.get("url"):
                    thumb_url = link.get("url")
                    break

            wms_url = f"/geoserver/ows?service=WMS&version=1.1.1&request=GetMap&layers={alternate}&format=image/png&transparent=true"

            result.append(
                RasterLayerItem(
                    id=pk,
                    name=name,
                    title=title,
                    alternate=alternate,
                    wms_url=wms_url,
                    default_style=def_style,
                    bbox=bbox_dict,
                    thumbnail_url=thumb_url,
                )
            )
        return result
    except Exception as e:
        print(f"Error fetching GeoNode raster layers: {e}")
        return []


@analytics_router.get("/stats", response_model=Co2Stats)
def get_stats(
    request: Request,
    satellites: Optional[str] = Query(None, description="TÃªn vá»‡ tinh (vd: OCO2)"),
    satellite: Optional[str] = Query(None, description="Alias cho satellites"),
    year: Optional[int] = Query(None, description="NÄƒm quan tráº¯c"),
    month: Optional[str] = Query(None, description="ThÃ¡ng quan tráº¯c (vd: 02)"),
    quality_flag: Optional[int] = Query(0, description="0 = Cháº¥t lÆ°á»£ng tá»‘t, 1 = KÃ©m, None = Táº¥t cáº£"),
    min_lat: Optional[float] = Query(None, description="VÄ© Ä‘á»™ cáº­n dÆ°á»›i (-90 Ä‘áº¿n 90)"),
    max_lat: Optional[float] = Query(None, description="VÄ© Ä‘á»™ cáº­n trÃªn (-90 Ä‘áº¿n 90)"),
    min_lon: Optional[float] = Query(None, description="Kinh Ä‘á»™ cáº­n dÆ°á»›i (-180 Ä‘áº¿n 180)"),
    max_lon: Optional[float] = Query(None, description="Kinh Ä‘á»™ cáº­n trÃªn (-180 Ä‘áº¿n 180)"),
    bbox: Optional[str] = Query(None, description="Bounding Box dáº¡ng min_lon,min_lat,max_lon,max_lat"),
    min_xco2: Optional[float] = Query(None, description="Ná»“ng Ä‘á»™ cáº­n dÆ°á»›i (ppm)"),
    max_xco2: Optional[float] = Query(None, description="Ná»“ng Ä‘á»™ cáº­n trÃªn (ppm)"),
) -> Co2Stats:
    """
    Truy váº¥n thá»‘ng kÃª tá»•ng há»£p (Count, Mean, StdDev, Min, Max, Median) báº±ng DuckDB vectorized OLAP.
    """
    sat_list = extract_satellites(satellites, satellite, request)
    c_min_lat, c_max_lat, c_min_lon, c_max_lon = parse_bbox_and_coords(bbox, min_lat, max_lat, min_lon, max_lon)

    sources = get_parquet_sources(sat_list, year, month)
    if not sources:
        return Co2Stats(
            total_soundings=0,
            mean_xco2=0.0,
            stddev_xco2=0.0,
            min_xco2=0.0,
            max_xco2=0.0,
            median_xco2=0.0
        )

    where_clause, params = build_duckdb_filters(
        sources, quality_flag, c_min_lat, c_max_lat, c_min_lon, c_max_lon, min_xco2, max_xco2
    )

    sql = f"""
        SELECT 
            COUNT(*) AS total_soundings,
            ROUND(COALESCE(AVG(xco2), 0.0), 2) AS mean_xco2,
            ROUND(COALESCE(STDDEV_SAMP(xco2), 0.0), 2) AS stddev_xco2,
            ROUND(COALESCE(MIN(xco2), 0.0), 2) AS min_xco2,
            ROUND(COALESCE(MAX(xco2), 0.0), 2) AS max_xco2,
            ROUND(COALESCE(MEDIAN(xco2), 0.0), 2) AS median_xco2
        FROM read_parquet(?, hive_partitioning=True)
        {where_clause}
    """

    con = duckdb.connect()
    try:
        row = con.execute(sql, params).fetchone()
        if not row or row[0] == 0:
            return Co2Stats(
                total_soundings=0,
                mean_xco2=0.0,
                stddev_xco2=0.0,
                min_xco2=0.0,
                max_xco2=0.0,
                median_xco2=0.0
            )

        return Co2Stats(
            total_soundings=int(row[0]),
            mean_xco2=round(float(row[1] or 0.0), 2),
            stddev_xco2=round(float(row[2] or 0.0), 2),
            min_xco2=round(float(row[3] or 0.0), 2),
            max_xco2=round(float(row[4] or 0.0), 2),
            median_xco2=round(float(row[5] or 0.0), 2)
        )
    finally:
        con.close()


@analytics_router.get("/timeseries", response_model=List[TimeSeriesPoint])
def get_timeseries(
    request: Request,
    satellites: Optional[str] = Query(None, description="TÃªn vá»‡ tinh (vd: OCO2)"),
    satellite: Optional[str] = Query(None, description="Alias cho satellites"),
    year: Optional[int] = Query(None, description="NÄƒm quan tráº¯c"),
    month: Optional[str] = Query(None, description="ThÃ¡ng quan tráº¯c"),
    quality_flag: Optional[int] = Query(0, description="0 = Cháº¥t lÆ°á»£ng tá»‘t, 1 = KÃ©m, None = Táº¥t cáº£"),
    min_lat: Optional[float] = Query(None),
    max_lat: Optional[float] = Query(None),
    min_lon: Optional[float] = Query(None),
    max_lon: Optional[float] = Query(None),
    bbox: Optional[str] = Query(None),
    min_xco2: Optional[float] = Query(None),
    max_xco2: Optional[float] = Query(None),
) -> List[TimeSeriesPoint]:
    """
    Truy váº¥n chuá»—i thá»i gian ná»“ng Ä‘á»™ CO2 trung bÃ¬nh theo vá»‡ tinh, nÄƒm vÃ  thÃ¡ng.
    """
    sat_list = extract_satellites(satellites, satellite, request)
    c_min_lat, c_max_lat, c_min_lon, c_max_lon = parse_bbox_and_coords(bbox, min_lat, max_lat, min_lon, max_lon)

    sources = get_parquet_sources(sat_list, year, month)
    if not sources:
        return []

    where_clause, params = build_duckdb_filters(
        sources, quality_flag, c_min_lat, c_max_lat, c_min_lon, c_max_lon, min_xco2, max_xco2
    )

    sql = f"""
        SELECT 
            satellite,
            CAST(year AS INTEGER) AS year,
            LPAD(CAST(month AS VARCHAR), 2, '0') AS month,
            ROUND(AVG(xco2), 2) AS mean_xco2,
            COUNT(*) AS count
        FROM read_parquet(?, hive_partitioning=True)
        {where_clause}
        GROUP BY satellite, year, month
        ORDER BY year ASC, month ASC, satellite ASC
    """

    con = duckdb.connect()
    try:
        rows = con.execute(sql, params).fetchall()
        return [
            TimeSeriesPoint(
                satellite=str(r[0]),
                year=int(r[1]),
                month=str(r[2]),
                mean_xco2=round(float(r[3] or 0.0), 2),
                count=int(r[4])
            )
            for r in rows
        ]
    finally:
        con.close()


@analytics_router.get("/histogram", response_model=List[HistogramBin])
def get_histogram(
    request: Request,
    satellites: Optional[str] = Query(None, description="TÃªn vá»‡ tinh (vd: OCO2)"),
    satellite: Optional[str] = Query(None, description="Alias cho satellites"),
    year: Optional[int] = Query(None, description="NÄƒm quan tráº¯c"),
    month: Optional[str] = Query(None, description="ThÃ¡ng quan tráº¯c"),
    quality_flag: Optional[int] = Query(0, description="0 = Cháº¥t lÆ°á»£ng tá»‘t, 1 = KÃ©m, None = Táº¥t cáº£"),
    min_lat: Optional[float] = Query(None),
    max_lat: Optional[float] = Query(None),
    min_lon: Optional[float] = Query(None),
    max_lon: Optional[float] = Query(None),
    bbox: Optional[str] = Query(None),
    min_xco2: Optional[float] = Query(None),
    max_xco2: Optional[float] = Query(None),
    min_ppm: float = Query(395.0, description="Cáº­n dÆ°á»›i dáº£i ná»“ng Ä‘á»™ phÃ¢n tÃ­ch"),
    max_ppm: float = Query(435.0, description="Cáº­n trÃªn dáº£i ná»“ng Ä‘á»™ phÃ¢n tÃ­ch"),
    bin_step: float = Query(2.0, gt=0, description="BÆ°á»›c nháº£y má»—i bin (ppm)"),
) -> List[HistogramBin]:
    """
    Truy váº¥n phÃ¢n phá»‘i táº§n suáº¥t (Histogram) ná»“ng Ä‘á»™ XCO2 theo cÃ¡c bin cáº¥u hÃ¬nh.
    """
    if min_ppm >= max_ppm:
        raise HTTPException(status_code=400, detail="min_ppm must be less than max_ppm")

    sat_list = extract_satellites(satellites, satellite, request)
    c_min_lat, c_max_lat, c_min_lon, c_max_lon = parse_bbox_and_coords(bbox, min_lat, max_lat, min_lon, max_lon)

    sources = get_parquet_sources(sat_list, year, month)
    counts: Dict[float, int] = {}

    if sources:
        where_clause, params = build_duckdb_filters(
            sources, quality_flag, c_min_lat, c_max_lat, c_min_lon, c_max_lon, min_xco2, max_xco2
        )

        hist_condition = "xco2 >= ? AND xco2 < ?"
        if where_clause:
            where_clause += f" AND {hist_condition}"
        else:
            where_clause = f"WHERE {hist_condition}"
        params.extend([float(min_ppm), float(max_ppm)])

        sql = f"""
            SELECT 
                CAST(FLOOR((xco2 - ?) / ?) * ? + ? AS DOUBLE) AS bin_start,
                COUNT(*) AS count
            FROM read_parquet(?, hive_partitioning=True)
            {where_clause}
            GROUP BY bin_start
            ORDER BY bin_start ASC
        """
        full_params = [float(min_ppm), float(bin_step), float(bin_step), float(min_ppm)] + params

        con = duckdb.connect()
        try:
            rows = con.execute(sql, full_params).fetchall()
            counts = {round(r[0], 2): int(r[1]) for r in rows}
        finally:
            con.close()

    bins: List[HistogramBin] = []
    curr = min_ppm
    while curr < max_ppm:
        b_start = round(curr, 2)
        b_end = round(curr + bin_step, 2)
        bins.append(HistogramBin(
            bin_start=b_start,
            bin_end=b_end,
            count=counts.get(b_start, 0)
        ))
        curr += bin_step

    return bins


@analytics_router.get("/points", response_model=PointsResponse)
def get_points(
    request: Request,
    satellites: Optional[str] = Query(None, description="TÃªn vá»‡ tinh (vd: OCO2)"),
    satellite: Optional[str] = Query(None, description="Alias cho satellites"),
    year: Optional[int] = Query(None, description="NÄƒm quan tráº¯c"),
    month: Optional[str] = Query(None, description="ThÃ¡ng quan tráº¯c"),
    quality_flag: Optional[int] = Query(0, description="0 = Cháº¥t lÆ°á»£ng tá»‘t, 1 = KÃ©m, None = Táº¥t cáº£"),
    min_lat: Optional[float] = Query(None),
    max_lat: Optional[float] = Query(None),
    min_lon: Optional[float] = Query(None),
    max_lon: Optional[float] = Query(None),
    bbox: Optional[str] = Query(None),
    min_xco2: Optional[float] = Query(None),
    max_xco2: Optional[float] = Query(None),
    limit: int = Query(25000, ge=1, le=100000, description="Giá»›i háº¡n sá»‘ Ä‘iá»ƒm tráº£ vá» (máº·c Ä‘á»‹nh 25000)"),
    offset: int = Query(0, ge=0, description="Offset phÃ¢n trang"),
) -> PointsResponse:
    """
    Truy váº¥n máº£ng Compact cÃ¡c Ä‘iá»ƒm Ä‘o viá»…n thÃ¡m phá»¥c vá»¥ render GPU WebGL (Deck.gl / MapLibre).
    Äá»‹nh dáº¡ng: [latitude, longitude, xco2, sounding_id, time, satellite]
    """
    columns = ["latitude", "longitude", "xco2", "sounding_id", "time", "satellite"]
    sat_list = extract_satellites(satellites, satellite, request)
    c_min_lat, c_max_lat, c_min_lon, c_max_lon = parse_bbox_and_coords(bbox, min_lat, max_lat, min_lon, max_lon)

    sources = get_parquet_sources(sat_list, year, month)
    if not sources:
        return PointsResponse(count=0, columns=columns, data=[])

    where_clause, params = build_duckdb_filters(
        sources, quality_flag, c_min_lat, c_max_lat, c_min_lon, c_max_lon, min_xco2, max_xco2
    )

    sql = f"""
        SELECT 
            ROUND(latitude, 5) AS latitude,
            ROUND(longitude, 5) AS longitude,
            ROUND(xco2, 2) AS xco2,
            sounding_id,
            strftime(time, '%Y-%m-%d %H:%M:%S') AS time,
            satellite
        FROM read_parquet(?, hive_partitioning=True)
        {where_clause}
        ORDER BY time ASC
        LIMIT ? OFFSET ?
    """
    params.extend([limit, offset])

    con = duckdb.connect()
    try:
        rows = con.execute(sql, params).fetchall()
        data = [
            [
                round(float(r[0]), 5),
                round(float(r[1]), 5),
                round(float(r[2]), 2),
                r[3],
                str(r[4]),
                str(r[5])
            ]
            for r in rows
        ]
        return PointsResponse(count=len(data), columns=columns, data=data)
    finally:
        con.close()


app.include_router(analytics_router)
app.include_router(stations_router, prefix="/api/co2/stations", tags=["Ground Stations"])
app.include_router(admin_router)
app.include_router(processing_router)


# ==========================================
# 3. SELECTIVE PUBLISHING APIS (GEONODE INTEGRATION)
# ==========================================

def fetch_publish_soundings(
    satellites: List[str],
    year: Optional[int],
    month: Optional[Union[int, str]],
    quality_flag: Optional[int],
    min_lat: float,
    max_lat: float,
    min_lon: float,
    max_lon: float,
    limit: int = 25000,
) -> pd.DataFrame:
    """Queries DuckDB Parquet data lake for sounding points within the specified filters."""
    sources = get_parquet_sources(satellites, year, month)
    if not sources:
        return pd.DataFrame()

    where_clause, params = build_duckdb_filters(
        sources, quality_flag, min_lat, max_lat, min_lon, max_lon
    )

    sql = f"""
        SELECT 
            latitude,
            longitude,
            xco2,
            strftime(time, '%Y-%m-%d %H:%M:%S') AS timestamp,
            source,
            xco2_quality_flag AS quality_flag
        FROM read_parquet(?, hive_partitioning=True)
        {where_clause}
        ORDER BY time ASC
        LIMIT ?
    """
    params.append(limit)

    con = duckdb.connect()
    try:
        df = con.execute(sql, params).df()
        return df
    finally:
        con.close()


@app.post("/api/co2/publish")
def publish_dataset(req: PublishRequest, request: Request):
    """
    Publishes a spatial dataset (interpolated Raster or bounded Vector) to GeoNode Spatial CMS.
    Forwards user's sessionid and csrftoken for SSO layer ownership.
    """
    sessionid = request.cookies.get("sessionid")
    csrftoken = request.cookies.get("csrftoken") or ""
    if not sessionid:
        raise HTTPException(
            status_code=401,
            detail="Yêu cầu sessionid cookie từ GeoNode. Vui lòng đăng nhập tại GeoNode trước khi xuất bản."
        )

    # Sanitize layer name for GeoNode / PostGIS / GeoServer table/store compliance
    clean_layer_name = re.sub(r"[^a-z0-9_]", "_", req.layer_name.lower().strip())
    if not clean_layer_name:
        clean_layer_name = f"co2_{req.layer_type}_{int(time.time())}"

    # Fetch points from Parquet Data Lake
    fetch_limit = min(req.max_features, 50000) if req.layer_type == "vector" else 100000
    df = fetch_publish_soundings(
        satellites=req.satellites,
        year=req.year,
        month=req.month,
        quality_flag=req.quality_flag,
        min_lat=req.min_lat,
        max_lat=req.max_lat,
        min_lon=req.min_lon,
        max_lon=req.max_lon,
        limit=fetch_limit,
    )

    if df.empty or len(df) == 0:
        raise HTTPException(
            status_code=400,
            detail="Không tìm thấy điểm đo nào phù hợp với bộ lọc không gian và thời gian đã chọn."
        )

    temp_file = None
    try:
        if req.layer_type == "raster":
            temp_file, crs_str, width, height = create_idw_geotiff(
                points_df=df,
                min_lat=req.min_lat,
                max_lat=req.max_lat,
                min_lon=req.min_lon,
                max_lon=req.max_lon,
                resolution_km=req.resolution_km,
                power=req.idw_power,
                k_neighbors=req.idw_k_neighbors,
            )
        elif req.layer_type == "vector":
            temp_file, count = create_soundings_geojson(
                points_df=df,
                max_features=req.max_features,
            )
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Loại layer không hợp lệ: '{req.layer_type}'. Chỉ hỗ trợ 'raster' hoặc 'vector'."
            )

        # Upload generated file to GeoNode Importer API
        result = upload_to_geonode(
            file_path=temp_file,
            layer_name=clean_layer_name,
            sessionid=sessionid,
            csrftoken=csrftoken,
            display_title=req.display_title,
        )
        result["layer_type"] = req.layer_type
        result["points_processed"] = len(df)
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=f"Lỗi khi xuất bản lên GeoNode: {str(e)}"
        )
    finally:
        if temp_file and os.path.exists(temp_file):
            try:
                os.remove(temp_file)
            except Exception:
                pass


@app.get("/api/co2/publish/status/{execution_id}")
def get_publish_status(
    execution_id: str,
    request: Request,
    layer_name: Optional[str] = Query(None, description="Tên layer để xây dựng URL đích"),
    display_title: Optional[str] = Query(None, description="Tiêu đề hiển thị cho layer"),
):
    """
    Polls GeoNode execution request status for an asynchronous upload job.
    """
    sessionid = request.cookies.get("sessionid") or ""
    csrftoken = request.cookies.get("csrftoken") or ""
    return check_execution_status(
        execution_id=execution_id,
        sessionid=sessionid,
        csrftoken=csrftoken,
        layer_name=layer_name,
        display_title=display_title,
    )


# ==========================================
# 4. LEGACY ANALYTICS APIS
# ==========================================

@app.get("/api/co2/analytics/stats")
def get_co2_statistics(
    min_lat: float = Query(-90.0, description="VÄ© Ä‘á»™ cáº­n dÆ°á»›i (-90 Ä‘áº¿n 90)"),
    max_lat: float = Query(90.0, description="VÄ© Ä‘á»™ cáº­n trÃªn (-90 Ä‘áº¿n 90)"),
    min_lon: float = Query(-180.0, description="Kinh Ä‘á»™ cáº­n dÆ°á»›i (-180 Ä‘áº¿n 180)"),
    max_lon: float = Query(180.0, description="Kinh Ä‘á»™ cáº­n trÃªn (-180 Ä‘áº¿n 180)"),
    satellite: Optional[str] = Query(None, description="Lá»c theo vá»‡ tinh: OCO2 hoáº·c GOSAT2 (None = táº¥t cáº£)"),
    quality_flag: Optional[int] = Query(0, description="0 = Cháº¥t lÆ°á»£ng tá»‘t (Good), 1 = KÃ©m, None = Táº¥t cáº£")
):
    """
    Truy váº¥n thá»‘ng kÃª tá»•ng há»£p (Count, Mean, Min, Max, StdDev) qua DuckDB OLAP Engine.
    Tá»‘c Ä‘á»™ pháº£n há»“i Ä‘áº¡t má»©c mili-giÃ¢y nhá» tÃ­nh toÃ¡n vÃ©c-tÆ¡ hoÃ¡ (Vectorized execution).
    """
    if satellite:
        target_pattern = os.path.join(PARQUET_DIR, f"satellite={satellite}", "**", "*.parquet")
    else:
        target_pattern = os.path.join(PARQUET_DIR, "satellite=*", "**", "*.parquet")

    matching = glob.glob(target_pattern, recursive=True)
    if not matching:
        # Fallback to any parquet
        all_parquets = glob.glob(os.path.join(PARQUET_DIR, "**", "*.parquet"), recursive=True)
        if not all_parquets:
            raise HTTPException(status_code=404, detail="ChÆ°a cÃ³ dá»¯ liá»‡u Parquet nÃ o trong Data Lake. Vui lÃ²ng import dá»¯ liá»‡u trÆ°á»›c.")
        target_pattern = os.path.join(PARQUET_DIR, "**", "*.parquet")

    t0 = time.time()
    con = duckdb.connect()
    try:
        sql = f"""
            SELECT 
                count(*) as total_soundings,
                round(avg(xco2), 2) as avg_xco2,
                round(min(xco2), 2) as min_xco2,
                round(max(xco2), 2) as max_xco2,
                round(stddev_pop(xco2), 2) as std_xco2
            FROM '{target_pattern}'
            WHERE latitude BETWEEN ? AND ?
              AND longitude BETWEEN ? AND ?
              AND (? IS NULL OR xco2_quality_flag = ?)
        """
        row = con.execute(sql, [min_lat, max_lat, min_lon, max_lon, quality_flag, quality_flag]).fetchone()
        elapsed_ms = round((time.time() - t0) * 1000, 2)

        return {
            "engine": "DuckDB OLAP (Vectorized In-Memory)",
            "execution_time_ms": elapsed_ms,
            "filters": {
                "bbox": [min_lon, min_lat, max_lon, max_lat],
                "satellite": satellite or "ALL",
                "quality_flag": quality_flag
            },
            "statistics": {
                "total_soundings": row[0] if row else 0,
                "avg_xco2_ppm": row[1] if row else 0,
                "min_xco2_ppm": row[2] if row else 0,
                "max_xco2_ppm": row[3] if row else 0,
                "std_xco2_ppm": row[4] if row else 0
            }
        }
    finally:
        con.close()


@app.get("/api/co2/analytics/points")
def get_sounding_points(
    min_lat: float = Query(-90.0),
    max_lat: float = Query(90.0),
    min_lon: float = Query(-180.0),
    max_lon: float = Query(180.0),
    satellite: Optional[str] = Query(None),
    quality_flag: Optional[int] = Query(0),
    limit: int = Query(100, le=5000),
    offset: int = Query(0)
):
    """
    Truy váº¥n danh sÃ¡ch Ä‘iá»ƒm Ä‘o chi tiáº¿t phá»¥c vá»¥ render báº£n Ä‘á»“ WebGL (Deck.gl / MapLibre).
    """
    target_pattern = os.path.join(PARQUET_DIR, f"satellite={satellite}" if satellite else "satellite=*", "**", "*.parquet")
    matching = glob.glob(target_pattern, recursive=True)
    if not matching:
        raise HTTPException(status_code=404, detail="ChÆ°a cÃ³ dá»¯ liá»‡u Parquet nÃ o trong Data Lake.")

    t0 = time.time()
    con = duckdb.connect()
    try:
        sql = f"""
            SELECT 
                sounding_id,
                round(latitude, 4) as latitude,
                round(longitude, 4) as longitude,
                strftime(time, '%Y-%m-%d %H:%M:%S') as timestamp,
                round(xco2, 2) as xco2,
                xco2_quality_flag,
                source
            FROM '{target_pattern}'
            WHERE latitude BETWEEN ? AND ?
              AND longitude BETWEEN ? AND ?
              AND (? IS NULL OR xco2_quality_flag = ?)
            ORDER BY time ASC
            LIMIT ? OFFSET ?
        """
        rows = con.execute(sql, [min_lat, max_lat, min_lon, max_lon, quality_flag, quality_flag, limit, offset]).fetchall()
        elapsed_ms = round((time.time() - t0) * 1000, 2)

        points = [
            {
                "sounding_id": r[0],
                "latitude": r[1],
                "longitude": r[2],
                "timestamp": r[3],
                "xco2": r[4],
                "quality_flag": r[5],
                "source": r[6]
            }
            for r in rows
        ]

        return {
            "execution_time_ms": elapsed_ms,
            "count": len(points),
            "limit": limit,
            "offset": offset,
            "points": points
        }
    finally:
        con.close()


# ==========================================
# 4. DASHBOARD WEB USER INTERFACE
# ==========================================

@app.get("/admin/co2/", response_class=FileResponse)
@app.get("/admin/co2", response_class=FileResponse)
def serve_dashboard():
    """
    Phá»¥c vá»¥ giao diá»‡n Dashboard Telemetry & Quáº£n lÃ½ Data Lake tá»« file HTML riÃªng biá»‡t.
    """
    if not os.path.exists(DASHBOARD_HTML_PATH):
        raise HTTPException(status_code=404, detail="KhÃ´ng tÃ¬m tháº¥y file dashboard.html")
    return FileResponse(DASHBOARD_HTML_PATH)
