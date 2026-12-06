"""Connector cho sản phẩm Lite trên NASA GES DISC (OCO-2, OCO-3, ACOS GOSAT)."""
from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path

import earthaccess

from base import RemoteFile, SourceConnector
from config import AOI


class EarthdataLiteConnector(SourceConnector):
    def _login(self):
        has_pw = os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD")
        if not has_pw and not os.getenv("EARTHDATA_TOKEN"):
            raise SystemExit("Thieu EARTHDATA_USERNAME/EARTHDATA_PASSWORD (hoac EARTHDATA_TOKEN) trong .env")
        auth = earthaccess.login(strategy="environment")
        if not auth.authenticated:
            # Sai thong tin xac thuc: dung ngay, khong thu lai (Bang 5, M1)
            raise SystemExit("Dang nhap Earthdata that bai - kiem tra .env")

    def search(self, start: date, end: date) -> list[RemoteFile]:
        self._login()
        granules = earthaccess.search_data(
            concept_id=self.cfg["concept_id"],
            temporal=(start.isoformat(), end.isoformat()),
            bounding_box=AOI,
        )
        out = []
        for g in granules:
            t0 = g["umm"]["TemporalExtent"]["RangeDateTime"]["BeginningDateTime"]
            day = datetime.fromisoformat(t0.replace("Z", "+00:00")).date()
            links = [x for x in g.data_links() if x.endswith((".nc4", ".nc", ".h5"))]
            if start <= day <= end:
                out.append(RemoteFile(name=links[0].rsplit("/", 1)[-1], day=day, ref=g))
        return out

    def download(self, files: list[RemoteFile], out_dir: Path) -> list[Path]:
        paths = []
        for f in files:
            tdir = self.target_dir(out_dir, f)
            tdir.mkdir(parents=True, exist_ok=True)
            dest = tdir / f.name
            if dest.exists() and dest.stat().st_size > 0:
                print(f"  bo qua (da co): {f.name}")
                paths.append(dest)
                continue
            got = earthaccess.download([f.ref], str(tdir))
            if not got:
                print(f"  LOI tai: {f.name}")
                continue
            paths.append(Path(got[0]))
        return paths
