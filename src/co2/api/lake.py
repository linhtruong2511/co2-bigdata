"""Đọc sounding GeoParquet bằng DuckDB (U1.9): tạo kết nối đã cấu hình sẵn.

Chọn DuckDB + extension ``spatial`` (``ST_X``/``ST_Y`` lấy lat/lon từ cột ``geometry``) thay vì
thêm cột lat/lon vào Parquet: xem kết quả spike U1.7 ở ``docs/session.md``.

Quy ước:
- **Không tải extension lúc chạy.** ``autoinstall_known_extensions`` và ``autoload_known_extensions``
  bị tắt; ``open_connection`` chỉ ``LOAD`` nên thiếu extension thì báo lỗi rõ thay vì âm thầm tải
  từ mạng (lần đầu mất ~36 s và hỏng khi container không ra Internet). Cài sẵn bằng
  :func:`install_extensions` lúc build image.
- **Múi giờ phiên là UTC**: nếu không, DuckDB trả ``time`` theo múi giờ của máy (đã gặp Asia/Bangkok
  lệch 7 giờ).
- **Một kết nối DuckDB không an toàn khi nhiều luồng dùng chung.** Endpoint ``def`` chạy trong
  threadpool của FastAPI, nên mỗi request phải dùng ``con.cursor()`` (cùng CSDL, trạng thái riêng
  cho luồng đó), không dùng thẳng kết nối gốc. Cursor kế thừa secret S3 nhưng **không** kế thừa
  ``TimeZone`` (xem ``Lake._cursor``).
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import duckdb

from co2.storage import paths
from co2.storage.config import ConfigError, S3Settings, Settings

log = logging.getLogger(__name__)

# Extension luôn cần (ST_X/ST_Y) và extension chỉ cần khi đọc S3.
_SPATIAL = "spatial"
_HTTPFS = "httpfs"
EXTENSIONS: tuple[str, ...] = (_HTTPFS, _SPATIAL)

_INSTALL_HINT = (
    'Cài sẵn bằng: python -c "from co2.api.lake import install_extensions; install_extensions()" '
    "(cần Internet một lần; trong Docker thì chạy ở bước build image)"
)


class LakeError(RuntimeError):
    """Không dựng được kết nối đọc dữ liệu (thiếu extension, cấu hình S3 sai)."""


def install_extensions() -> None:
    """Tải và cài các extension DuckDB vào thư mục người dùng (cần Internet). Chạy lúc build/cài
    đặt, **không** gọi lúc phục vụ request."""
    con = duckdb.connect(":memory:")
    try:
        for name in EXTENSIONS:
            con.execute(f"INSTALL {name}")
    finally:
        con.close()


def _sql_literal(value: str) -> str:
    """Chuỗi SQL trong dấu nháy đơn (``CREATE SECRET`` không nhận tham số ràng buộc)."""
    return "'" + value.replace("'", "''") + "'"


def _parse_endpoint(endpoint_url: str) -> tuple[str, bool]:
    """``http://host:port`` → (``host:port``, use_ssl). Đòi có scheme để không đoán nhầm."""
    u = urlparse(endpoint_url)
    if u.scheme not in ("http", "https") or not u.netloc or u.path not in ("", "/"):
        raise LakeError(
            "S3_ENDPOINT_URL phải dạng http(s)://host[:port] (không kèm đường dẫn), "
            f"nhận được {endpoint_url!r}"
        )
    return u.netloc, u.scheme == "https"


def _load(con: duckdb.DuckDBPyConnection, name: str) -> None:
    try:
        con.execute(f"LOAD {name}")
    except duckdb.Error as exc:
        raise LakeError(f"Không nạp được extension DuckDB '{name}'. {_INSTALL_HINT}") from exc


def open_connection(s3: S3Settings | None = None) -> duckdb.DuckDBPyConnection:
    """Kết nối DuckDB trong bộ nhớ, sẵn sàng đọc Parquet.

    ``s3=None``: chỉ đọc đường dẫn cục bộ (test). Có ``s3``: thêm một secret S3 trỏ vào object
    storage nội bộ (URL kiểu path, TLS theo scheme của endpoint). Thông tin xác thực không bao giờ
    xuất hiện trong thông báo lỗi.
    """
    endpoint = _parse_endpoint(s3.endpoint_url) if s3 is not None else None

    con = duckdb.connect(":memory:")
    try:
        con.execute("SET autoinstall_known_extensions = false")
        con.execute("SET autoload_known_extensions = false")
        con.execute("SET TimeZone = 'UTC'")
        _load(con, _SPATIAL)
        if s3 is not None and endpoint is not None:
            _load(con, _HTTPFS)
            host, use_ssl = endpoint
            con.execute(
                "CREATE SECRET co2_s3 ("
                f"TYPE s3, KEY_ID {_sql_literal(s3.access_key)}, "
                f"SECRET {_sql_literal(s3.secret_key)}, REGION {_sql_literal(s3.region)}, "
                f"ENDPOINT {_sql_literal(host)}, URL_STYLE 'path', "
                f"USE_SSL {'true' if use_ssl else 'false'})"
            )
    except BaseException:
        con.close()
        raise
    return con


# ---------------------------------------------------------------- nguồn dữ liệu (U1.10)
S3_PREFIX = "s3://"
PART_GLOB = "part-*.parquet"
QUARTERS: dict[str, tuple[int, ...]] = {
    "Q1": (1, 2, 3),
    "Q2": (4, 5, 6),
    "Q3": (7, 8, 9),
    "Q4": (10, 11, 12),
}
ALL_MONTHS: tuple[int, ...] = tuple(range(1, 13))


class FilterError(ValueError):
    """Tham số lọc không hợp lệ (API đổi thành HTTP 422)."""


def parse_month(month: int | str | None) -> tuple[int, ...]:
    """``None``/``"all"`` → cả 12 tháng; ``"Q1".."Q4"`` → 3 tháng của quý; ``9``/``"09"`` → một tháng.
    Sai → :class:`FilterError`."""
    if month is None:
        return ALL_MONTHS
    if isinstance(month, bool):
        raise FilterError(f"month không hợp lệ: {month!r}")
    if isinstance(month, int):
        value = month
    else:
        text = str(month).strip().upper()
        if text in ("", "ALL"):
            return ALL_MONTHS
        if text in QUARTERS:
            return QUARTERS[text]
        try:
            value = int(text)
        except ValueError:
            raise FilterError(
                f"month phải là 1..12, Q1..Q4 hoặc all, nhận được {month!r}"
            ) from None
    if not 1 <= value <= 12:
        raise FilterError(f"month phải trong 1..12, nhận được {month!r}")
    return (value,)


def _month_pattern(prefix: str, source: str, year: int, month: int) -> str:
    return f"{prefix}{paths.soundings_month_dir(source, year, month)}/{PART_GLOB}"


def sources(
    source: str, year: int, month: int | str | None = None, *, prefix: str = S3_PREFIX
) -> list[str]:
    """Mẫu đường dẫn (glob) các tệp sounding của ``source`` trong ``year`` và ``month``
    (một tháng, quý ``Q1..Q4`` hoặc cả năm khi ``None``/``"all"``), đã dựng từ
    ``paths.soundings_month_dir``. **Không** kiểm tra tháng nào có dữ liệu; muốn chỉ lấy tháng
    tồn tại thì dùng :meth:`Lake.resolve`. ``prefix`` là ``s3://`` hoặc thư mục gốc cục bộ
    (kết thúc bằng ``/``)."""
    return [_month_pattern(prefix, source, year, m) for m in parse_month(month)]


# ---------------------------------------------------------------- bộ lọc (U1.11)
# Cột lat/lon không có trong Parquet (xem U1.7): lấy từ geometry nhờ extension `spatial`.
_LAT = "ST_Y(geometry)"
_LON = "ST_X(geometry)"

BBox = tuple[float, float, float, float]  # (min_lon, min_lat, max_lon, max_lat)


def parse_bbox(text: str) -> BBox:
    """``"min_lon,min_lat,max_lon,max_lat"`` → bộ bốn số; sai định dạng → :class:`FilterError`."""
    parts = [p.strip() for p in text.split(",")]
    try:
        values = tuple(float(p) for p in parts)
    except ValueError:
        values = ()
    if len(values) != 4:
        raise FilterError(f"bbox phải dạng min_lon,min_lat,max_lon,max_lat, nhận được {text!r}")
    return values  # type: ignore[return-value]


def _finite(value: float, name: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool) or not math.isfinite(value):
        raise FilterError(f"{name} phải là số hữu hạn, nhận được {value!r}")
    return float(value)


def validate_bbox(bbox: BBox) -> BBox:
    min_lon, min_lat, max_lon, max_lat = (
        _finite(v, n)
        for v, n in zip(bbox, ("min_lon", "min_lat", "max_lon", "max_lat"), strict=True)
    )
    if not (-90.0 <= min_lat < max_lat <= 90.0):
        raise FilterError(
            f"vĩ độ phải thỏa -90 <= min_lat < max_lat <= 90, nhận được {min_lat}, {max_lat}"
        )
    if not (-180.0 <= min_lon < max_lon <= 180.0):
        raise FilterError(
            f"kinh độ phải thỏa -180 <= min_lon < max_lon <= 180, nhận được {min_lon}, {max_lon}"
        )
    return min_lon, min_lat, max_lon, max_lat


def build_filters(
    bbox: BBox | None = None,
    min_xco2: float | None = None,
    max_xco2: float | None = None,
    region_wkt: str | None = None,
) -> tuple[str, list[float | str]]:
    """Mệnh đề ``WHERE`` (rỗng nếu không lọc gì) và danh sách tham số ``?`` tương ứng.

    ``bbox`` = (min_lon, min_lat, max_lon, max_lat). ``region_wkt`` (đa giác WKT, WGS84) giữ các điểm nằm
    TRONG đa giác; nên đi kèm ``bbox`` của nó để loại sớm phần lớn dòng. Không lọc theo chất lượng: pipeline chỉ giữ
    ``quality_flag = 0`` nên bộ lọc đó vô nghĩa. Giá trị luôn đi qua tham số ràng buộc, không nối
    vào câu SQL. Điều kiện phủ trọn trục (vĩ độ -90..90, kinh độ -180..180) được bỏ để đỡ tốn
    ``ST_Y``/``ST_X`` trên mọi dòng.
    """
    conditions: list[str] = []
    params: list[float | str] = []

    if bbox is not None:
        min_lon, min_lat, max_lon, max_lat = validate_bbox(bbox)
        if min_lat > -90.0 or max_lat < 90.0:
            conditions.append(f"{_LAT} BETWEEN ? AND ?")
            params += [min_lat, max_lat]
        if min_lon > -180.0 or max_lon < 180.0:
            conditions.append(f"{_LON} BETWEEN ? AND ?")
            params += [min_lon, max_lon]

    if region_wkt is not None:
        # Đa giác phải là đối số ĐẦU và hằng: DuckDB spatial mới "prepare" nó một lần. `ST_Within(geometry, ...)`
        # (đối số đảo) chậm gấp ~25 lần với đa giác phức tạp như Quảng Ninh (10,8 s so với 0,4 s, đo trên kho thật).
        conditions.append("ST_Contains(ST_GeomFromText(?), geometry)")
        params.append(region_wkt)

    lo = None if min_xco2 is None else _finite(min_xco2, "min_xco2")
    hi = None if max_xco2 is None else _finite(max_xco2, "max_xco2")
    if lo is not None and hi is not None and not lo < hi:
        raise FilterError(f"min_xco2 phải nhỏ hơn max_xco2, nhận được {lo} và {hi}")
    if lo is not None:
        conditions.append("xco2 >= ?")
        params.append(lo)
    if hi is not None:
        conditions.append("xco2 <= ?")
        params.append(hi)

    return ("WHERE " + " AND ".join(conditions) if conditions else ""), params


# ---------------------------------------------------------------- danh mục + kết nối dùng chung
_PART_RE = re.compile(r"source=([^/]+)/year=(\d{4})/month=(\d{2})/part-[^/]*\.parquet$")


@dataclass(frozen=True)
class Catalog:
    """Các phân vùng (nguồn, năm, tháng) đang có tệp sounding."""

    months: frozenset[tuple[str, int, int]] = frozenset()

    def sources(self) -> list[str]:
        return sorted({s for s, _, _ in self.months})

    def years(self) -> list[int]:
        return sorted({y for _, y, _ in self.months})

    def timeline(self) -> list[tuple[str, int, list[int]]]:
        """[(nguồn, năm, [tháng...])] theo thứ tự nguồn rồi năm."""
        grouped: dict[tuple[str, int], list[int]] = {}
        for s, y, m in sorted(self.months):
            grouped.setdefault((s, y), []).append(m)
        return [(s, y, ms) for (s, y), ms in grouped.items()]

    def latest(self) -> tuple[str, int, int] | None:
        """Tháng mới nhất có dữ liệu (hòa thì lấy nguồn đứng sau theo thứ tự chữ cái)."""
        if not self.months:
            return None
        s, y, m = max(self.months, key=lambda t: (t[1], t[2], t[0]))
        return s, y, m


class Lake:
    """Điểm đọc sounding của API: một kết nối DuckDB dùng chung + danh mục phân vùng có cache.

    Không kết nối gì khi khởi tạo (S3/Postgres tắt không làm API không khởi động được); kết nối
    DuckDB tạo ở lần dùng đầu. ``s3`` có giá trị → đọc ``s3://``; ``root`` → đọc thư mục cục bộ
    cùng bố cục (cho test). Mọi truy vấn qua :meth:`query` (mỗi lần một ``cursor`` riêng, an toàn
    với threadpool của FastAPI).
    """

    def __init__(
        self,
        s3: S3Settings | None = None,
        *,
        root: str | Path | None = None,
        catalog_ttl_s: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if (s3 is None) == (root is None):
            raise ValueError("Lake cần đúng một trong hai: s3 hoặc root")
        self._s3 = s3
        self.prefix = (
            S3_PREFIX if root is None else Path(root).resolve().as_posix().rstrip("/") + "/"
        )
        self._ttl = catalog_ttl_s
        self._clock = clock
        self._con: duckdb.DuckDBPyConnection | None = None
        self._con_lock = threading.Lock()
        self._catalog: Catalog | None = None
        self._catalog_at = 0.0
        self._catalog_lock = threading.Lock()

    @classmethod
    def from_env(cls) -> Lake:
        try:
            return cls(Settings.from_env().s3)
        except ConfigError as exc:
            raise LakeError(f"Thiếu cấu hình object storage: {exc}") from exc

    def close(self) -> None:
        with self._con_lock:
            if self._con is not None:
                self._con.close()
                self._con = None

    def _cursor(self) -> duckdb.DuckDBPyConnection:
        with self._con_lock:
            if self._con is None:
                self._con = open_connection(self._s3)
            cur = self._con.cursor()
        # TimeZone là cài đặt của từng kết nối: cursor KHÔNG kế thừa từ kết nối gốc (đã gặp: `time`
        # lệch +7 giờ theo múi giờ máy). Secret S3 và tắt autoload thì có kế thừa.
        cur.execute("SET TimeZone = 'UTC'")
        return cur

    def _io_error(self, exc: duckdb.IOException) -> LakeError:
        if "No files found" in str(exc):
            self.invalidate_catalog()  # danh mục cũ: tháng vừa biến mất
            return LakeError("Danh mục dữ liệu đã đổi, hãy thử lại")
        log.warning("lake: không đọc được object storage", exc_info=exc)
        return LakeError("Không đọc được kho dữ liệu (object storage không truy cập được)")

    def query(self, sql: str, params: Sequence[object] = ()) -> list[tuple]:
        """Chạy một câu SQL, trả mọi dòng. Lỗi đọc object storage → :class:`LakeError`."""
        cur = self._cursor()
        try:
            return cur.execute(sql, list(params)).fetchall()
        except duckdb.IOException as exc:
            raise self._io_error(exc) from exc
        finally:
            cur.close()

    def stream(
        self, sql: str, params: Sequence[object] = (), batch_size: int = 5_000
    ) -> Iterator[list[tuple]]:
        """Chạy câu SQL ngay (lỗi → :class:`LakeError` **tại đây**, để endpoint trả 503 trước khi
        bắt đầu gửi thân phản hồi) rồi trả bộ lặp các lô dòng, không nạp cả kết quả vào bộ nhớ.
        Con trỏ đóng khi lặp hết hoặc khi bộ lặp bị đóng."""
        cur = self._cursor()
        try:
            cur.execute(sql, list(params))
        except duckdb.IOException as exc:
            cur.close()
            raise self._io_error(exc) from exc
        except BaseException:
            cur.close()
            raise

        def batches() -> Iterator[list[tuple]]:
            try:
                while rows := cur.fetchmany(batch_size):
                    yield rows
            except duckdb.IOException as exc:
                raise self._io_error(exc) from exc
            finally:
                cur.close()

        return batches()

    # -- danh mục
    def invalidate_catalog(self) -> None:
        with self._catalog_lock:
            self._catalog = None

    def catalog(self) -> Catalog:
        """Danh mục phân vùng, làm mới sau ``catalog_ttl_s`` giây (mặc định 60)."""
        with self._catalog_lock:
            now = self._clock()
            if self._catalog is None or now - self._catalog_at >= self._ttl:
                self._catalog = self._scan()
                self._catalog_at = now
            return self._catalog

    def _scan(self) -> Catalog:
        pattern = f"{self.prefix}{paths.soundings_root()}/source=*/year=*/month=*/{PART_GLOB}"
        found: set[tuple[str, int, int]] = set()
        for (file,) in self.query("SELECT file FROM glob(?)", [pattern]):
            if m := _PART_RE.search(file.replace("\\", "/")):
                found.add((m.group(1), int(m.group(2)), int(m.group(3))))
        return Catalog(frozenset(found))

    def resolve(
        self,
        satellites: Sequence[str] = (),
        year: int | None = None,
        month: int | str | None = None,
    ) -> list[str]:
        """Mẫu đường dẫn của các tháng **có dữ liệu** khớp bộ lọc (rỗng nếu không có tháng nào).

        ``satellites`` rỗng = mọi nguồn; ``year=None`` = mọi năm; ``month`` như :func:`parse_month`.
        Chỉ trả tháng tồn tại vì DuckDB báo lỗi nếu một mẫu trong danh sách không khớp tệp nào.
        """
        wanted_sources = set(satellites)
        wanted_months = set(parse_month(month))
        return [
            _month_pattern(self.prefix, s, y, m)
            for s, y, m in sorted(self.catalog().months)
            if (not wanted_sources or s in wanted_sources)
            and (year is None or y == year)
            and m in wanted_months
        ]
