"""Kho dữ liệu cho trang quản trị: `GET /admin/overview`, `/admin/raw-files`, `/admin/processing-runs` (U2.1–U2.4).

Chỉ đọc Postgres (async). Truy vấn nằm ở `co2.api.repo`; ở đây chỉ kiểm tham số và định dạng phản hồi.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from co2.api import repo
from co2.api.auth import SessionDep

router = APIRouter(prefix="/admin", tags=["admin"])

RawStatus = Literal["REGISTERED", "REJECTED"]
ProcessingState = Literal["OK", "ERROR", "STALE", "PENDING"]
RunStatus = Literal["OK", "ERROR"]
MAX_PAGE = 500


class RawSummary(BaseModel):
    total: int
    by_status: dict[str, int]
    by_source: dict[str, int]
    total_size_bytes: int
    time_start: datetime | None
    time_end: datetime | None


class ProcessingSummary(BaseModel):
    stage: str
    params_hash: str  # băm tham số hiện hành (`Params()`); đổi tham số làm băm đổi
    by_state: dict[str, int]  # OK / ERROR / STALE / PENDING (tệp REGISTERED của nguồn sounding)


class Overview(BaseModel):
    raw: RawSummary
    processing: ProcessingSummary  # lưới XCO2 (công đoạn grid)
    processing_aux: ProcessingSummary  # lưới phụ trợ ERA5 (công đoạn aux, băm `AuxParams()`)


class RawFileOut(BaseModel):
    id: int
    source: str
    product: str
    version: str
    file_name: str
    object_key: str
    time_start: datetime | None
    time_end: datetime | None
    size_bytes: int | None
    status: str
    reject_reason: str | None
    ingested_at: datetime
    has_footprint: bool  # False: tệp không có sounding nào trong AOI
    processing: str | None  # OK/ERROR/STALE/PENDING; null nếu không áp dụng (REJECTED, nguồn khác)
    processing_error: str | None  # lỗi gần nhất khi processing=ERROR


class RawFilesPage(BaseModel):
    items: list[RawFileOut]
    total: int
    limit: int
    offset: int
    params_hash: str


class RunOut(BaseModel):
    id: int
    raw_file_id: int
    file_name: str
    stage: str
    params_hash: str
    is_current: bool  # đúng băm hiện hành của công đoạn (grid/aux); false = xử lý bằng tham số cũ
    status: str
    error: str | None
    n_total: int | None
    n_aoi: int | None
    n_qc: int | None
    n_cells: int | None
    elapsed_s: float | None
    processed_at: datetime


class RunsPage(BaseModel):
    items: list[RunOut]
    total: int
    limit: int
    offset: int
    params_hash: str


Limit = Annotated[int, Query(ge=1, le=MAX_PAGE)]
Offset = Annotated[int, Query(ge=0)]


@router.get("/overview", response_model=Overview, summary="Tổng quan kho dữ liệu")
async def get_overview(session: SessionDep) -> Any:
    return await repo.overview(session)


@router.get("/raw-files", response_model=RawFilesPage, summary="Tệp RAW và trạng thái xử lý")
async def get_raw_files(
    session: SessionDep,
    status: RawStatus | None = None,
    source: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
    start: Annotated[date | None, Query(description="ngày UTC, gồm cả hai đầu")] = None,
    end: Annotated[date | None, Query(description="ngày UTC, gồm cả hai đầu")] = None,
    processing: ProcessingState | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> RawFilesPage:
    """Mới nhất trước. `processing=PENDING|ERROR|STALE` để thấy tệp còn phải xử lý. Lọc ngày loại tệp thiếu
    thời gian (như `catalog.list_raw_files`)."""
    if start and end and start > end:
        raise HTTPException(422, f"start {start} sau end {end}")
    page = await repo.raw_files(
        session,
        status=status,
        source=source,
        start=start,
        end=end,
        processing=processing,
        limit=limit,
        offset=offset,
    )
    return RawFilesPage(
        items=[RawFileOut(**r) for r in page.rows],
        total=page.total,
        limit=limit,
        offset=offset,
        params_hash=repo.current_grid_hash(),
    )


@router.get("/processing-runs", response_model=RunsPage, summary="Lịch sử xử lý")
async def get_processing_runs(
    session: SessionDep,
    status: RunStatus | None = None,
    stage: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
    raw_file_id: Annotated[int | None, Query(ge=1)] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> RunsPage:
    rows, total, h = await repo.processing_runs(
        session, status=status, stage=stage, raw_file_id=raw_file_id, limit=limit, offset=offset
    )
    return RunsPage(
        items=[RunOut(**r) for r in rows], total=total, limit=limit, offset=offset, params_hash=h
    )
