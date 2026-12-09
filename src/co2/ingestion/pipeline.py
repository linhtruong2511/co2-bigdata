"""Thu nhận tăng dần + backfill: search → bỏ tệp đã có → tải → kiểm tra → RAW + ``raw_files``.

Một đường code cho mọi nguồn (``source``: oco2, gosat2, acos, oco3, era5) và cả hai chế độ; khác nhau
ở khoảng ngày. Watermark và danh sách "đã có" tính riêng theo khóa ``(source, product, version)``:

- **tăng dần** (không truyền ``start``): ``[watermark − lookback_days, hôm nay]`` với
  ``watermark = max(time_end)`` của các dòng ``REGISTERED``. Lùi ``lookback_days`` để bắt tệp
  NASA đăng muộn hoặc tải lỗi lần trước; phần chồng lấp không tốn tải vì tệp đã có bị bỏ qua.
- **backfill** (truyền ``start``): ``[start, end]``, ``end`` mặc định hôm nay.

Danh mục rỗng mà không có ``start`` → ``NoWatermarkError`` (không tự tải từ 2014).

Cách ly lỗi: một tệp lỗi (hết retry, ``FileExistsError``…) được ghi vào ``failed`` rồi chạy tiếp;
``AuthenticationError`` dừng cả lượt (``auth_error``). Tệp ``REJECTED`` sẵn có mặc định bị bỏ qua
(không tải lại tệp hỏng thật); ``retry_rejected=True`` để thử lại.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from co2 import domain
from co2.ingestion.base import RemoteFile, SourceConnector
from co2.ingestion.downloader import DEFAULT_DELAYS, download_with_retry, with_retry
from co2.ingestion.errors import AuthenticationError, NoWatermarkError
from co2.ingestion.registrar import ingest_local_file
from co2.storage.catalog import list_raw_files

log = logging.getLogger(__name__)

DEFAULT_LOOKBACK_DAYS = 7


@dataclass
class IngestSummary:
    """Kết quả một lượt thu nhận."""

    start: date
    end: date
    mode: str  # "incremental" | "backfill"
    source: str = domain.OCO2_SOURCE
    found: int = 0  # số tệp nguồn có trong khoảng ngày
    skipped: int = 0  # đã có trong danh mục (không tải)
    pending: list[str] = field(default_factory=list)  # (dry-run) tệp sẽ tải
    registered: int = 0  # tệp mới/được nâng lên REGISTERED
    unchanged: int = 0  # tải rồi nhưng danh mục không đổi (hiếm)
    rejected: list[tuple[str, str]] = field(default_factory=list)  # (tên, lý do)
    failed: list[tuple[str, str]] = field(default_factory=list)  # (tên, lỗi)
    auth_error: str | None = None
    dry_run: bool = False

    @property
    def exit_code(self) -> int:
        """0: ổn; 1: có tệp REJECTED/lỗi; 2: lỗi xác thực."""
        if self.auth_error:
            return 2
        return 1 if (self.rejected or self.failed) else 0

    def format(self) -> str:
        lines = [
            f"[{self.source} {self.mode}] {self.start} → {self.end}"
            + (" (dry-run)" if self.dry_run else ""),
            f"  tìm thấy {self.found}, đã có {self.skipped}, "
            + (
                f"sẽ tải {len(self.pending)}"
                if self.dry_run
                else f"đăng ký mới {self.registered}, REJECTED {len(self.rejected)}, "
                f"lỗi {len(self.failed)}"
            ),
        ]
        lines += [f"  sẽ tải: {n}" for n in self.pending]
        lines += [f"  REJECTED {n}: {why}" for n, why in self.rejected]
        lines += [f"  LỖI {n}: {why}" for n, why in self.failed]
        if self.auth_error:
            lines.append(f"  LỖI XÁC THỰC (đã dừng): {self.auth_error}")
        return "\n".join(lines)


def resolve_window(
    *,
    start: date | None,
    end: date | None,
    watermark: datetime | None,
    lookback_days: int,
    today: date,
) -> tuple[date, date, str]:
    """Khoảng ngày cần tìm và chế độ. Hàm thuần.

    ``end`` mặc định ``today``. Có ``start`` → backfill. Không có → tăng dần từ
    ``watermark.date() − lookback_days`` (``NoWatermarkError`` nếu chưa có watermark).
    """
    end = end or today
    if start is not None:
        mode = "backfill"
    elif watermark is None:
        raise NoWatermarkError(
            "danh mục chưa có tệp REGISTERED nào để làm mốc: truyền start (backfill) để thu nhận "
            "lần đầu"
        )
    else:
        mode = "incremental"
        start = watermark.astimezone(UTC).date() - timedelta(days=lookback_days)
    if start > end:
        raise ValueError(f"start {start} sau end {end}")
    return start, end, mode


def get_watermark(*, source: str, product: str, version: str, engine=None) -> datetime | None:
    """``max(time_end)`` của các tệp REGISTERED (None nếu chưa có)."""
    rows = list_raw_files(
        source=source, product=product, version=version, status="REGISTERED", engine=engine
    )
    ends = [r.time_end for r in rows if r.time_end is not None]
    return max(ends) if ends else None


def run_ingest(
    *,
    start: date | None = None,
    end: date | None = None,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    dry_run: bool = False,
    retry_rejected: bool = False,
    connector: SourceConnector | None = None,
    source: str = domain.OCO2_SOURCE,
    product: str | None = None,
    version: str | None = None,
    engine=None,
    fs=None,
    tmp_root: str | Path | None = None,
    delays: tuple[float, ...] = DEFAULT_DELAYS,
    sleep: Callable[[float], None] = time.sleep,
    today: date | None = None,
) -> IngestSummary:
    """Một lượt thu nhận của ``source`` (xem docstring module). Không ném lỗi vì một tệp hỏng/lỗi.

    ``product``/``version`` mặc định lấy từ ``SourceSpec`` của nguồn; ``connector`` mặc định theo
    ``SourceSpec.transport`` (test truyền connector giả).
    """
    spec = domain.source_spec(source)
    product = product or spec.product
    if connector is None:
        from co2.ingestion.connectors import make_connector

        connector = make_connector(source, version=version)
    version = version or spec.version

    today = today or datetime.now(UTC).date()
    watermark = (
        None
        if start is not None
        else get_watermark(source=source, product=product, version=version, engine=engine)
    )
    start, end, mode = resolve_window(
        start=start, end=end, watermark=watermark, lookback_days=lookback_days, today=today
    )
    summary = IngestSummary(start, end, mode, source=source, dry_run=dry_run)

    try:
        # Lỗi tạm thời khi tìm kiếm cũng được retry; hết lượt hoặc lỗi vĩnh viễn → ném ra
        # (không có tệp nào để ghi nhận), CLI/DAG xử lý như một lượt chạy thất bại.
        remote = with_retry(
            lambda: connector.search(start, end), delays=delays, sleep=sleep, describe="tìm kiếm"
        )
    except AuthenticationError as e:
        summary.auth_error = str(e)
        return summary
    summary.found = len(remote)

    known = {
        r.file_name: r.status
        for r in list_raw_files(source=source, product=product, version=version, engine=engine)
    }
    todo: list[RemoteFile] = []
    for f in remote:
        status = known.get(f.name)
        if status == "REGISTERED" or (status == "REJECTED" and not retry_rejected):
            summary.skipped += 1
        else:
            todo.append(f)

    if dry_run:
        summary.pending = [f.name for f in todo]
        return summary

    workdir = Path(tempfile.mkdtemp(prefix="co2_ingest_", dir=tmp_root))
    try:
        try:
            connector.prefetch(todo, workdir)  # nguồn tải theo lô (ERA5); mặc định không làm gì
        except AuthenticationError as e:
            summary.auth_error = str(e)
            return summary
        except Exception as e:  # noqa: BLE001 - tải lô hỏng thì `download` tải từng tệp
            log.warning("prefetch lỗi (%s: %s); tải từng tệp", type(e).__name__, e)
        for i, f in enumerate(todo, 1):
            log.info("[%d/%d] %s", i, len(todo), f.name)
            path = None
            try:
                path = download_with_retry(connector, f, workdir, delays=delays, sleep=sleep)
                r = ingest_local_file(
                    path,
                    source=source,
                    product=product,
                    version=version,
                    expected_checksum=f.checksum,
                    engine=engine,
                    fs=fs,
                )
            except AuthenticationError as e:
                summary.auth_error = str(e)
                break
            except Exception as e:  # noqa: BLE001 - một tệp lỗi không được chặn các tệp khác
                log.error("%s: %s: %s", f.name, type(e).__name__, e)
                summary.failed.append((f.name, f"{type(e).__name__}: {e}"))
                continue
            finally:
                if path is not None:
                    path.unlink(missing_ok=True)
            if r.status == "REJECTED":
                summary.rejected.append((f.name, r.reject_reason or ""))
            elif r.created:
                summary.registered += 1
            else:
                summary.unchanged += 1
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return summary
