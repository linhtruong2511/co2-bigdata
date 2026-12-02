"""Connector GOSAT-2 (NIES) qua SFTP. Can tai khoan GOSAT-2."""
from __future__ import annotations

import os
import re
from datetime import date, datetime
from pathlib import Path

import paramiko

from base import RemoteFile, SourceConnector


class Gosat2SftpConnector(SourceConnector):
    def _connect(self):
        user, pw = os.getenv("GOSAT2_USER"), os.getenv("GOSAT2_PASSWORD")
        if not (user and pw):
            raise SystemExit("Thieu GOSAT2_USER/GOSAT2_PASSWORD trong .env")
        t = paramiko.Transport((self.cfg["host"], 22))
        t.connect(username=user, password=pw)
        return t, paramiko.SFTPClient.from_transport(t)

    def list_versions(self) -> list[str]:
        t, sftp = self._connect()
        try:
            return sorted(sftp.listdir(self.cfg["root"]))
        finally:
            sftp.close()
            t.close()

    def search(self, start: date, end: date) -> list[RemoteFile]:
        version = self.cfg.get("version")
        if not version:
            raise SystemExit(f"Chua chon version. Co san: {self.list_versions()} - dat vao config.py")
        t, sftp = self._connect()
        out = []
        try:
            for year in range(start.year, end.year + 1):
                d = f"{self.cfg['root']}/{version}/{year}"
                try:
                    names = sftp.listdir(d)
                except FileNotFoundError:
                    continue
                for n in names:
                    m = re.search(r"(20\d{6})", n)  # ngay dang YYYYMMDD trong ten tep
                    if not m:
                        continue
                    day = datetime.strptime(m.group(1), "%Y%m%d").date()
                    if start <= day <= end:
                        out.append(RemoteFile(name=n, day=day, ref=f"{d}/{n}"))
        finally:
            sftp.close()
            t.close()
        return out

    def download(self, files: list[RemoteFile], out_dir: Path) -> list[Path]:
        t, sftp = self._connect()
        paths = []
        try:
            for f in files:
                tdir = self.target_dir(out_dir, f)
                tdir.mkdir(parents=True, exist_ok=True)
                dest = tdir / f.name
                if dest.exists() and dest.stat().st_size == sftp.stat(f.ref).st_size:
                    print(f"  bo qua (da co): {f.name}")
                else:
                    tmp = dest.with_suffix(dest.suffix + ".part")
                    sftp.get(f.ref, str(tmp))
                    tmp.replace(dest)
                paths.append(dest)
        finally:
            sftp.close()
            t.close()
        return paths
