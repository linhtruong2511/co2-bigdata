"""Giao diện chung của connector (M1.1)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass
class RemoteFile:
    name: str
    day: date
    ref: object  # đối tượng gốc của nguồn (granule, đường dẫn SFTP...)


class SourceConnector(ABC):
    def __init__(self, name: str, cfg: dict):
        self.name = name
        self.cfg = cfg

    @abstractmethod
    def search(self, start: date, end: date) -> list[RemoteFile]: ...

    @abstractmethod
    def download(self, files: list[RemoteFile], out_dir: Path) -> list[Path]: ...

    def target_dir(self, out_dir: Path, f: RemoteFile) -> Path:
        """Quy ước Phụ lục B: raw/<source>/<version>/YYYY/MM/DD/"""
        v = self.cfg.get("version") or "unknown"
        return out_dir / self.name / str(v) / f"{f.day:%Y}" / f"{f.day:%m}" / f"{f.day:%d}"
