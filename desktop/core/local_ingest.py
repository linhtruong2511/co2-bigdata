"""Nạp dữ liệu vệ tinh từ thư mục cục bộ (OCO-2 `.nc4`, GOSAT-2 `.h5`) bằng giao diện Desktop.

Giao diện chỉ dựng lệnh `python -m co2.ingestion local ...` rồi chạy trong một container tạm của stack
(`docker compose run`), gắn thư mục máy host vào container ở chế độ chỉ đọc. Mọi nhận diện tên tệp, khử trùng,
bỏ tệp đã có, kiểm tra nội dung và đăng ký đều do `co2.ingestion.local` làm (một đường mã cho CLI và GUI);
module này không import `co2` nên bộ cài `.exe` vẫn độc lập.

Chạy trong service `dask-worker` vì image của nó (`co2-airflow`) có `h5py` và `co2.processing`; image `api` thì
không có `h5py` nên không kiểm tra được tệp NetCDF/HDF5.

Mã thoát của lệnh `local`: 0 xong; 1 xong nhưng có xung đột tên tệp / tệp `REJECTED` / lỗi từng tệp;
2 tham số sai (ví dụ thư mục không tồn tại). Nạp lại cùng thư mục là an toàn (tệp đã đăng ký bị bỏ qua).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from desktop.core._util import tail_text
from desktop.core.compose import ComposeError
from desktop.core.init_flow import FlowCancelled, FlowError, InitResult, StepCallback, _Flow

if TYPE_CHECKING:
    from desktop.core.compose import ComposeRunner

INGEST_SERVICE = "dask-worker"
LOCAL_MOUNT = "/tmp/local-ingest"  # nơi thư mục host được gắn (chỉ đọc) trong container
DASK_ADDRESS = "tcp://dask-scheduler:8786"
BASE_SERVICES = ("postgres", "seaweedfs")
DASK_SERVICES = ("dask-scheduler", "dask-worker")

EXIT_OK = 0
EXIT_PROBLEMS = 1
EXIT_BAD_ARGS = 2

# (giá trị CLI, nhãn hiển thị)
SOURCE_CHOICES: tuple[tuple[str, str], ...] = (
    ("all", "Tất cả (OCO-2 + GOSAT-2 + ACOS + OCO-3)"),
    ("oco2", "OCO-2 (.nc4)"),
    ("gosat2", "GOSAT-2 (.h5)"),
    ("acos", "ACOS GOSAT (.nc4)"),
    ("oco3", "OCO-3 (.nc4)"),
)
# (nguồn, đuôi, nhãn) theo thứ tự hiển thị; ERA5 không nạp từ thư mục cục bộ ở màn này
_SOURCE_INFO = (
    ("oco2", ".nc4", "OCO-2"),
    ("gosat2", ".h5", "GOSAT-2"),
    ("acos", ".nc4", "ACOS GOSAT"),
    ("oco3", ".nc4", "OCO-3"),
)
# `.nc4` dùng chung cho ba nguồn Lite: phân biệt bằng tiền tố tên tệp (`acos_`, `oco3_`, `oco2_`);
# tên lạ giữ hành vi cũ (OCO-2), giống `co2.domain.detect_sounding_source`
_NC4_PREFIX = {"acos_": "acos", "oco3_": "oco3", "oco2_": "oco2"}


def _source_of(name: str) -> str | None:
    """Nguồn của một tệp theo tên/đuôi; None nếu không phải dữ liệu vệ tinh."""
    lower = name.lower()
    if lower.endswith(".h5"):
        return "gosat2"
    if lower.endswith(".nc4"):
        return next(
            (src for prefix, src in _NC4_PREFIX.items() if lower.startswith(prefix)), "oco2"
        )
    return None


DEFAULT_MAX_COUNT = 200_000


class LocalIngestError(ValueError):
    """Tùy chọn nhập không hợp lệ (thông báo tiếng Việt cho người dùng)."""


@dataclass(frozen=True)
class LocalIngestOptions:
    src_dir: Path
    source: str = "all"
    start: date | None = None
    end: date | None = None
    limit: int | None = None
    version: str | None = None
    retry_rejected: bool = False
    dry_run: bool = False
    process: bool = False  # sau khi nạp: chạy M4 (lưới ngày + tháng) cho khoảng ngày đã quét
    use_dask: bool = (
        True  # (process) dùng dịch vụ Dask trong Compose; tắt thì chạy tuần tự trong container
    )


@dataclass
class LocalIngestResult(InitResult):
    exit_code: int | None = None  # mã thoát của `co2.ingestion local` (None: chưa chạy tới)
    output_tail: str = ""  # vài dòng cuối của đầu ra, để hiện trong thông báo

    @property
    def has_problems(self) -> bool:
        """Lệnh chạy xong nhưng có xung đột / REJECTED / lỗi từng tệp."""
        return self.exit_code == EXIT_PROBLEMS


@dataclass(frozen=True)
class FolderCount:
    """Số tệp theo đuôi trong một thư mục (đếm đệ quy, chỉ nhìn đuôi tệp, không đọc nội dung)."""

    oco2: int = 0  # oco2_*.nc4 (và .nc4 tên lạ)
    gosat2: int = 0  # *.h5
    truncated: bool = False  # dừng sớm vì quá `max_files`
    acos: int = 0  # acos_*.nc4
    oco3: int = 0  # oco3_*.nc4

    @property
    def total(self) -> int:
        return self.oco2 + self.gosat2 + self.acos + self.oco3

    def for_source(self, source: str) -> int:
        return {"oco2": self.oco2, "gosat2": self.gosat2, "acos": self.acos, "oco3": self.oco3}.get(
            source, self.total
        )

    def describe(self) -> str:
        more = "+" if self.truncated else ""
        parts = [
            f"{self.for_source(src)}{more} tệp {suffix} ({label})"
            for src, suffix, label in _SOURCE_INFO
            # OCO-2 và GOSAT-2 luôn hiện (kể cả 0) để người dùng thấy rõ thiếu gì; nguồn mới chỉ khi có
            if src in ("oco2", "gosat2") or self.for_source(src)
        ]
        return ", ".join(parts)


# ---------------------------------------------------------------- tiện ích cho GUI
def parse_day(text: str, label: str) -> date | None:
    """`YYYY-MM-DD` -> `date`; chuỗi rỗng -> None. Sai định dạng thì ném `LocalIngestError`."""
    value = text.strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise LocalIngestError(
            f"{label}: cần dạng YYYY-MM-DD (ví dụ 2026-09-01), nhận {value!r}"
        ) from None


def parse_limit(text: str) -> int | None:
    """Số nguyên dương; rỗng -> None (không giới hạn)."""
    value = text.strip()
    if not value:
        return None
    try:
        number = int(value)
    except ValueError:
        raise LocalIngestError(f"Số tệp tối đa phải là số nguyên, nhận {value!r}") from None
    if number <= 0:
        raise LocalIngestError("Số tệp tối đa phải lớn hơn 0 (để trống nếu không giới hạn)")
    return number


def count_local_files(src_dir: Path | str, *, max_files: int = DEFAULT_MAX_COUNT) -> FolderCount:
    """Đếm tệp `.nc4`/`.h5` trong thư mục (đệ quy) để báo trước cho người dùng."""
    root = Path(src_dir)
    if not root.is_dir():
        raise LocalIngestError(f"Không phải thư mục: {root}")
    counts = {"oco2": 0, "gosat2": 0, "acos": 0, "oco3": 0}
    seen = 0
    for _dirpath, _dirs, names in os.walk(root):
        for name in names:
            source = _source_of(name)
            if source is None:
                continue
            counts[source] += 1
            seen += 1
            if seen >= max_files:
                return FolderCount(**counts, truncated=True)
    return FolderCount(**counts)


def validate_options(opts: LocalIngestOptions) -> None:
    """Kiểm tra tùy chọn trước khi gọi Docker. Ném `LocalIngestError`."""
    if not str(opts.src_dir).strip():
        raise LocalIngestError("Chưa chọn thư mục chứa tệp vệ tinh")
    if not Path(opts.src_dir).is_dir():
        raise LocalIngestError(f"Không phải thư mục: {opts.src_dir}")
    if opts.source not in {key for key, _ in SOURCE_CHOICES}:
        raise LocalIngestError(f"Nguồn không hợp lệ: {opts.source!r}")
    if opts.version and opts.source == "all":
        raise LocalIngestError(
            "Chỉ ghi đè phiên bản được khi chọn một nguồn cụ thể (OCO-2 hoặc GOSAT-2)"
        )
    if opts.start and opts.end and opts.start > opts.end:
        raise LocalIngestError("Ngày bắt đầu phải trước hoặc bằng ngày kết thúc")
    if opts.limit is not None and opts.limit <= 0:
        raise LocalIngestError("Số tệp tối đa phải lớn hơn 0")


def _docker_path(path: Path) -> str:
    """Đường dẫn host cho `-v` (`D:/a/b`: dấu `/` tránh nhầm `\\` là ký tự thoát)."""
    return Path(path).resolve().as_posix()


def build_command(opts: LocalIngestOptions) -> list[str]:
    """Lệnh chạy trong container (thư mục host đã gắn ở `LOCAL_MOUNT`)."""
    cmd = ["python", "-m", "co2.ingestion", "local", "--src", LOCAL_MOUNT, "--source", opts.source]
    if opts.start:
        cmd += ["--start", opts.start.isoformat()]
    if opts.end:
        cmd += ["--end", opts.end.isoformat()]
    if opts.limit is not None:
        cmd += ["--limit", str(opts.limit)]
    if opts.version:
        cmd += ["--version", opts.version.strip()]
    if opts.retry_rejected:
        cmd.append("--retry-rejected")
    if opts.dry_run:
        cmd.append("--dry-run")
    elif opts.process:
        cmd.append("--process")
        if opts.use_dask:
            cmd += ["--dask-address", DASK_ADDRESS]
    return cmd


def required_services(opts: LocalIngestOptions) -> tuple[str, ...]:
    needs_dask = opts.process and opts.use_dask and not opts.dry_run
    return BASE_SERVICES + (DASK_SERVICES if needs_dask else ())


# ---------------------------------------------------------------- luồng chạy
def run_local_ingest(
    runner: ComposeRunner,
    opts: LocalIngestOptions,
    *,
    on_step: StepCallback | None = None,
    on_line: Callable[[str], None] | None = None,
) -> LocalIngestResult:
    """Kiểm tra tùy chọn và stack, rồi chạy `co2.ingestion local` trong container tạm.

    Trả `LocalIngestResult` thay vì ném lỗi. `ok` chỉ đúng khi mã thoát là 0; mã 1 (xong nhưng có tệp lỗi)
    vẫn được báo qua `exit_code`/`has_problems` với `error` mô tả để GUI hiện cảnh báo.
    """
    flow = _Flow(runner, on_step)
    flow.result = result = LocalIngestResult()
    run_step = "quét thử" if opts.dry_run else "nạp tệp"

    def body() -> None:
        flow.begin("kiểm tra", "Kiểm tra tùy chọn và dịch vụ")
        try:
            validate_options(opts)
        except LocalIngestError as exc:
            raise FlowError("kiểm tra", str(exc)) from exc
        needed = required_services(opts)
        try:
            running = {s.service for s in runner.ps() if s.running}
        except ComposeError as exc:
            raise FlowError("kiểm tra", str(exc)) from exc
        if runner.cancelled:
            raise FlowCancelled("kiểm tra")
        missing = [s for s in needed if s not in running]
        if missing:
            raise FlowError(
                "kiểm tra",
                f"Dịch vụ chưa chạy: {', '.join(missing)}. Hãy bật hệ thống ở Bước 4 (Dịch vụ Docker) trước.",
            )
        flow.done("kiểm tra", f"Dịch vụ sẵn sàng: {', '.join(needed)}")

        flow.begin(run_step, f"Thư mục {opts.src_dir}")
        res = runner.run_once(
            INGEST_SERVICE,
            build_command(opts),
            volumes=[f"{_docker_path(opts.src_dir)}:{LOCAL_MOUNT}:ro"],
            on_line=on_line,
        )
        if res.cancelled:
            raise FlowCancelled(run_step)
        result.exit_code = res.returncode
        result.output_tail = tail_text(res.stdout, max_lines=8, max_chars=900)
        if res.timed_out or res.returncode not in (EXIT_OK, EXIT_PROBLEMS):
            reason = "quá thời gian" if res.timed_out else f"mã thoát {res.returncode}"
            tail = res.error_tail()
            if res.returncode == EXIT_BAD_ARGS:
                what = "Tham số không hợp lệ"
            else:
                what = "Chạy lệnh nạp cục bộ thất bại"
            raise FlowError(run_step, f"{what} ({reason})" + (f": {tail}" if tail else ""))
        if res.returncode == EXIT_PROBLEMS:
            flow.warn(
                "Có xung đột tên tệp, tệp bị REJECTED hoặc tệp lỗi: xem chi tiết trong nhật ký "
                "(các tệp còn lại vẫn được nạp)."
            )
            flow.done(run_step, "Xong nhưng có tệp lỗi/REJECTED/xung đột")
        else:
            flow.done(run_step, "Quét thử xong (chưa ghi gì)" if opts.dry_run else "Nạp xong")

    flow.finish(body)
    # `finish` đặt ok=True khi không có lỗi; mã 1 vẫn là "chưa hoàn toàn thành công"
    if result.ok and result.exit_code == EXIT_PROBLEMS:
        result.ok = False
        result.error = "Xong nhưng có tệp lỗi, REJECTED hoặc xung đột tên (xem nhật ký)"
    return result


__all__ = [
    "BASE_SERVICES",
    "DASK_ADDRESS",
    "DASK_SERVICES",
    "EXIT_BAD_ARGS",
    "EXIT_OK",
    "EXIT_PROBLEMS",
    "INGEST_SERVICE",
    "LOCAL_MOUNT",
    "SOURCE_CHOICES",
    "FolderCount",
    "LocalIngestError",
    "LocalIngestOptions",
    "LocalIngestResult",
    "build_command",
    "count_local_files",
    "parse_day",
    "parse_limit",
    "required_services",
    "run_local_ingest",
    "validate_options",
]
