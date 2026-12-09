"""Siêu dữ liệu nhẹ: không được kéo thư viện học máy vào tiến trình API."""

from __future__ import annotations

import subprocess
import sys

from co2.analysis import catalog


def test_methods_have_availability_and_missing():
    ms = {m["id"]: m for m in catalog.list_methods()}
    assert set(ms) == set(catalog.IMPUTATION_ORDER)
    # phương pháp thống kê không cần thư viện nào
    assert ms["Mean"]["available"] is True and ms["Mean"]["missing"] == []
    for m in ms.values():
        assert m["available"] == (not m["missing"])


def test_dl_methods_need_torch_and_pypots(monkeypatch):
    monkeypatch.setattr(
        catalog, "availability", lambda: {"xgboost": True, "torch": False, "pypots": False}
    )
    ms = {m["id"]: m for m in catalog.list_methods()}
    assert ms["SAITS"]["missing"] == ["torch", "pypots"]
    assert ms["XGBoost"]["available"] is True
    xs = {m["id"]: m["available"] for m in catalog.list_xco2_methods()}
    assert xs == {"RF": True, "LR": True, "MLP": True, "ResMLP": False, "FT": False}


def test_scenarios_match_report():
    assert [s[0] for s in catalog.SCENARIOS] == [
        "MCAR 10%",
        "MCAR 20%",
        "MCAR 30%",
        "Block 3h",
        "Block 6h",
        "Block 12h",
        "Block 24h",
    ]


def test_import_does_not_pull_heavy_libs():
    code = (
        "import sys; import co2.analysis.catalog as c; c.availability(); "
        "bad=[m for m in ('sklearn','torch','xgboost','pypots','matplotlib') if m in sys.modules]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
