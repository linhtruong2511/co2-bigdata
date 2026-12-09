"""Khung package: import được, và hai module không phụ thuộc nhau (architecture.md mục 7)."""

import importlib
import subprocess
import sys

import pytest


def test_import_ingestion_and_processing():
    for name in (
        "co2.ingestion",
        "co2.ingestion.connectors",
        "co2.ingestion.connectors.cds_era5",
        "co2.ingestion.connectors.gosat2_sftp",
        "co2.processing",
        "co2.processing.auxiliary",
        "co2.orchestration",
        "co2.api",
        "co2.stations",
        "co2.ml",
        "co2.ml.__main__",
        "co2.analysis",
        "co2.backup",
        "co2.backup.__main__",
    ):
        importlib.import_module(name)


@pytest.mark.parametrize(
    ("module", "forbidden"),
    [
        ("co2.ingestion", ["co2.processing", "co2.orchestration", "co2.api"]),
        ("co2.processing", ["co2.ingestion", "co2.orchestration", "co2.api"]),
        ("co2.ingestion.connectors.cds_era5", ["co2.processing", "co2.orchestration", "co2.api"]),
        (
            "co2.ingestion.connectors.gosat2_sftp",
            ["co2.processing", "co2.orchestration", "co2.api"],
        ),
        ("co2.processing.auxiliary", ["co2.ingestion", "co2.orchestration", "co2.api"]),
        ("co2.orchestration", ["co2.api"]),
        ("co2.stations", ["co2.ingestion", "co2.processing", "co2.orchestration", "co2.api"]),
        ("co2.ml", ["co2.ingestion", "co2.processing", "co2.orchestration", "co2.api"]),
        ("co2.ml.product", ["co2.ingestion", "co2.processing", "co2.orchestration", "co2.api"]),
        ("co2.storage", ["co2.api", "co2.ingestion", "co2.processing", "co2.orchestration"]),
        # Phân hệ Xử lý dữ liệu CO2 (port từ legacy): chỉ dùng storage/domain, API mới được gọi nó
        (
            "co2.analysis.datasources",
            ["co2.ingestion", "co2.processing", "co2.orchestration", "co2.api"],
        ),
        (
            "co2.analysis.jobs",
            ["co2.ingestion", "co2.processing", "co2.orchestration", "co2.api"],
        ),
        # Sao lưu chỉ dùng co2.storage (cấu hình Postgres/S3); `co2.api.backups` mới được gọi nó
        (
            "co2.backup.__main__",
            ["co2.ingestion", "co2.processing", "co2.orchestration", "co2.api"],
        ),
        (
            "co2.backup.jobs",
            ["co2.ingestion", "co2.processing", "co2.orchestration", "co2.api"],
        ),
        ("co2.domain", ["co2.ingestion", "co2.processing", "co2.storage", "co2.api"]),
        # API không được kéo pipeline: luật tham số của DAG đến từ co2.run_params, không từ orchestration.
        # `co2.processing` được phép (chỉ `Params` để biết params_hash hiện hành, xem co2.api.repo); thư viện
        # nặng của nó (h5py, distributed) vẫn bị chặn bởi test_import_does_not_pull_heavy_libraries.
        ("co2.api.app", ["co2.ingestion", "co2.orchestration"]),
        # luật tham số dùng chung cho DAG và API: phải nhẹ, không kéo pipeline nặng vào API
        (
            "co2.run_params",
            ["co2.ingestion", "co2.processing", "co2.orchestration", "co2.storage", "co2.api"],
        ),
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
        "co2.ingestion.connectors",
        "co2.ingestion.connectors.cds_era5",
        "co2.ingestion.connectors.gosat2_sftp",
        "co2.processing",
        "co2.processing.auxiliary",
        "co2.orchestration",
        "co2.api",
        "co2.api.app",
        "co2.api.pipelines",
        "co2.api.processing",
        "co2.api.backups",
        "co2.backup",
        "co2.backup.__main__",
        "co2.run_params",
        "co2.stations",
        "co2.ml",
        "co2.ml.idw",
        "co2.ml.evaluate",
        "co2.analysis",
        "co2.analysis.datasources",
        "co2.analysis.catalog",
        "co2.analysis.jobs",
        "co2.analysis.regions",
    ],
)
def test_import_does_not_pull_heavy_libraries(module):
    # Import chậm: chưa cài extra vẫn import được package
    code = (
        "import sys; "
        f"import {module}; "
        "bad = [m for m in ('earthaccess', 'h5py', 'paramiko', 'cdsapi', 'h5netcdf', 'distributed', 'sklearn', 'torch', 'xgboost', "
        "'matplotlib') if m in sys.modules]; "
        "sys.exit(','.join(bad) if bad else 0)"
    )
    r = subprocess.run(
        [sys.executable, "-I", "-c", code], check=False, capture_output=True, text=True
    )
    assert r.returncode == 0, f"{module} import sớm: {r.stderr.strip()}"
