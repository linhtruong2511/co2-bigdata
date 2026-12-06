"""Connector dữ liệu trạm (giả lập): "nguồn ở xa" là một thư mục cục bộ chứa CSV thô.

Hành vi mô phỏng một API trả dữ liệu theo (trạm, ngày), giống cách OCO-2 trả tệp theo ngày:
  search(start, end)  quét thư mục, trả về danh sách (trạm, ngày) có dữ liệu trong khoảng
  download(files)     "lấy" phần dữ liệu của từng (trạm, ngày) và ghi thành một tệp CSV riêng
                      vào vùng RAW: raw/station/<version>/YYYY/MM/DD/<mã trạm>_YYYYMMDD.csv

Nội dung ô dữ liệu được giữ nguyên chuỗi gốc (không đổi đơn vị, tên cột, múi giờ).
Ngày của một dòng là phần ngày của getTime theo đúng chuỗi trong tệp gốc.
"""
from __future__ import annotations

import csv
import os
import shutil
from collections import defaultdict
from datetime import date
from fnmatch import fnmatch
from pathlib import Path

from base import RemoteFile, SourceConnector
from config import STATION_CATALOG_GLOB
from validators import sha256


class StationLocalConnector(SourceConnector):
    def __init__(self, name: str, cfg: dict):
        super().__init__(name, cfg)
        self.src_dir = Path(cfg["source_dir"])
        self._header: dict[Path, list[str]] = {}
        self._rows: dict[tuple[str, date], list[list[str]]] = defaultdict(list)
        self._src_of: dict[tuple[str, date], Path] = {}
        self._scanned = False
        self.skipped_rows = 0

    # ---- quét thư mục nguồn (một lần cho mỗi phiên chạy) ----
    def _scan(self) -> None:
        if self._scanned:
            return
        if not self.src_dir.is_dir():
            raise SystemExit(f"Khong thay thu muc nguon du lieu tram: {self.src_dir} "
                             f"(dat STATION_SOURCE_DIR trong .env)")
        for path in sorted(self.src_dir.glob("*.csv")):
            if fnmatch(path.name, STATION_CATALOG_GLOB):
                continue                    # danh mục trạm, không phải dữ liệu đo (xem fetch_catalog)
            with open(path, newline="", encoding="utf-8-sig") as f:
                reader = csv.reader(f)
                header = next(reader, None)
                if not header or "getTime" not in header or "stationCode" not in header:
                    print(f"  bo qua tep nguon (thieu stationCode/getTime): {path.name}")
                    continue
                self._header[path] = header
                ti, ci = header.index("getTime"), header.index("stationCode")
                for row in reader:
                    if len(row) != len(header):
                        self.skipped_rows += 1
                        continue
                    try:
                        day = date.fromisoformat(row[ti][:10])
                    except ValueError:
                        self.skipped_rows += 1   # không xác định được ngày -> không thể chia theo ngày
                        continue
                    key = (row[ci], day)
                    if self._src_of.get(key, path) != path:   # cùng trạm, cùng ngày ở hai tệp nguồn
                        self.skipped_rows += 1
                        continue
                    self._rows[key].append(row)
                    self._src_of[key] = path
        self._scanned = True
        if self.skipped_rows:
            print(f"  canh bao: bo qua {self.skipped_rows} dong khong doc duoc ngay/so cot")

    def search(self, start: date, end: date) -> list[RemoteFile]:
        self._scan()
        keys = sorted((k for k in self._rows if start <= k[1] <= end), key=lambda k: (k[1], k[0]))
        return [RemoteFile(name=f"{code}_{day:%Y%m%d}.csv", day=day, ref=(code, day)) for code, day in keys]

    def download(self, files: list[RemoteFile], out_dir: Path) -> list[Path]:
        self._scan()
        paths = []
        for f in files:
            tdir = self.target_dir(out_dir, f)
            tdir.mkdir(parents=True, exist_ok=True)
            dest = tdir / f.name
            if dest.exists() and dest.stat().st_size > 0:
                paths.append(dest)          # đã có: bỏ qua (idempotent)
                continue
            key = f.ref
            tmp = dest.with_suffix(".csv.part")
            with open(tmp, "w", newline="", encoding="utf-8-sig") as out:
                w = csv.writer(out, lineterminator="\n")
                w.writerow(self._header[self._src_of[key]])
                w.writerows(self._rows[key])
            os.replace(tmp, dest)           # ghi tạm rồi đổi tên để tránh tệp dở dang
            paths.append(dest)
        return paths

    def fetch_catalog(self, out_dir: Path) -> Path | None:
        """Lấy danh mục trạm (tọa độ, trạng thái) vào raw/<nguồn>/catalog/.

        RAW bất biến: tệp mới (checksum khác) được lưu thành bản mới <tên>__<sha8>.csv,
        không ghi đè bản cũ. Trả về đường dẫn bản raw mới nhất, hoặc None nếu nguồn không có.
        """
        cands = sorted(p for p in self.src_dir.glob("*.csv") if fnmatch(p.name, STATION_CATALOG_GLOB))
        if not cands:
            return None
        src = max(cands, key=lambda p: p.stat().st_mtime)
        tdir = out_dir / self.name / "catalog"
        tdir.mkdir(parents=True, exist_ok=True)
        digest = sha256(src)
        dest = tdir / f"{src.stem}__{digest[:8]}{src.suffix}"
        if not dest.exists():
            tmp = dest.with_suffix(".csv.part")
            shutil.copyfile(src, tmp)
            os.replace(tmp, dest)
        return dest
