# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec cho CO2Launcher.exe (Windows, không kèm dữ liệu và không kéo thư viện khoa học của `co2`).
# Chạy từ gốc repo: pyinstaller --clean --noconfirm desktop/co2_launcher.spec

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent

a = Analysis(
    [str(ROOT / "desktop" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "co2",
        "numpy",
        "pandas",
        "scipy",
        "pyarrow",
        "geopandas",
        "shapely",
        "rasterio",
        "xarray",
        "zarr",
        "dask",
        "distributed",
        "duckdb",
        "fastapi",
        "uvicorn",
        "sqlalchemy",
        "alembic",
        "torch",
        "xgboost",
        "sklearn",
        "matplotlib",
        "h5py",
        "earthaccess",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="CO2Launcher",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
