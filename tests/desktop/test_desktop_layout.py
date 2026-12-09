"""Ràng buộc kiến trúc của `desktop.core`: thuần Python, không GUI, không kéo package `co2` nặng."""

from __future__ import annotations

import importlib
import pkgutil
import subprocess
import sys
from pathlib import Path

import desktop.core

ROOT = Path(__file__).resolve().parents[2]
MODULES = sorted(m.name for m in pkgutil.iter_modules(desktop.core.__path__))


def test_every_core_module_is_covered_by_a_test_file():
    names = {p.name for p in Path(__file__).parent.glob("test_desktop_*.py")}
    for module in MODULES:
        if module.startswith("_"):
            continue
        short = module.replace("_", "")
        assert any(short in n.replace("_", "") for n in names), f"thiếu test cho {module}"


def test_all_core_modules_import():
    for module in MODULES:
        importlib.import_module(f"desktop.core.{module}")
    assert {
        "preflight",
        "env_config",
        "backup_inspect",
        "compose",
        "init_flow",
        "user_setup",
    } <= set(MODULES)


def test_core_does_not_import_tkinter_or_co2():
    code = (
        "import importlib, sys\n"
        f"for m in {MODULES!r}: importlib.import_module('desktop.core.' + m)\n"
        "bad = [m for m in sys.modules if m == 'tkinter' or m == 'co2' or m.startswith(('tkinter.', 'co2.'))]\n"
        "sys.exit(','.join(bad) if bad else 0)\n"
    )
    # Không dùng -I: cần cwd (gốc repo) trong sys.path để import `desktop`
    r = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, check=False, capture_output=True, text=True
    )
    assert r.returncode == 0, f"desktop.core kéo theo: {r.stderr.strip() or r.stdout.strip()}"


def test_co2_package_never_imports_desktop():
    offenders = []
    for path in (ROOT / "src" / "co2").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "import desktop" in text or "from desktop" in text:
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []
