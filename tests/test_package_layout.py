"""Khung package: import được, và hai module không phụ thuộc nhau (architecture.md mục 7)."""

import importlib
import subprocess
import sys

import pytest


def test_import_ingestion_and_processing():
    for name in ("co2.ingestion", "co2.processing", "co2.orchestration", "co2.api", "co2.stations"):
        importlib.import_module(name)


@pytest.mark.parametrize(
    ("module", "forbidden"),
    [
        ("co2.ingestion", ["co2.processing", "co2.orchestration", "co2.api"]),
        ("co2.processing", ["co2.ingestion", "co2.orchestration", "co2.api"]),
        ("co2.orchestration", ["co2.api"]),
        ("co2.stations", ["co2.ingestion", "co2.processing", "co2.orchestration", "co2.api"]),
        ("co2.storage", ["co2.api", "co2.ingestion", "co2.processing", "co2.orchestration"]),
        ("co2.domain", ["co2.ingestion", "co2.processing", "co2.storage", "co2.api"]),
    ],
)
def test_modules_do_not_import_each_other(module, forbidden):
    # Interpreter mới để sys.modules sạch (các test khác có thể đã import cả hai)
    code = (
        "import sys; "
        f"import {module}; "
        f"bad = [m for m in {forbidden!r} if m in sys.modules]; "
        "sys.exit(','.join(bad) if bad else 0)"
    )
    r = subprocess.run(
        [sys.executable, "-I", "-c", code], check=False, capture_output=True, text=True
    )
    assert r.returncode == 0, f"{module} kéo theo: {r.stderr.strip()}"


@pytest.mark.parametrize(
    "module",
    [
        "co2.ingestion",
        "co2.processing",
        "co2.orchestration",
        "co2.api",
        "co2.api.app",
        "co2.stations",
    ],
)
def test_import_does_not_pull_heavy_libraries(module):
    # Import chậm: chưa cài extra vẫn import được package
    code = (
        "import sys; "
        f"import {module}; "
        "bad = [m for m in ('earthaccess', 'h5py', 'distributed') if m in sys.modules]; "
        "sys.exit(','.join(bad) if bad else 0)"
    )
    r = subprocess.run(
        [sys.executable, "-I", "-c", code], check=False, capture_output=True, text=True
    )
    assert r.returncode == 0, f"{module} import sớm: {r.stderr.strip()}"
