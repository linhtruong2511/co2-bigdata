"""
Siêu dữ liệu nhẹ của phân hệ Xử lý: danh sách phương pháp, kịch bản, kiểm tra thư viện tuỳ chọn.

Tách khỏi `imputation`/`conversion` (hai module đó import scikit-learn ngay đầu tệp) để API trả
`/methods` và `/overview` mà không phải tải thư viện học máy. Không import thư viện nặng ở đây.
"""

import importlib.util
from typing import Any

# (nhãn, kiểu che, tham số): MCAR theo tỷ lệ, Block theo số giờ liên tiếp
SCENARIOS = [
    ("MCAR 10%", "mcar", 0.10),
    ("MCAR 20%", "mcar", 0.20),
    ("MCAR 30%", "mcar", 0.30),
    ("Block 3h", "block", 3),
    ("Block 6h", "block", 6),
    ("Block 12h", "block", 12),
    ("Block 24h", "block", 24),
]

META1, META2 = "Meta-Ensemble", "Meta-Ensemble+SAITS"
IMPUTATION_METHODS = [
    {"id": "Mean", "group": "Thống kê", "label": "Trung bình (Mean)"},
    {"id": "FFill", "group": "Thống kê", "label": "Lấy giá trị trước (FFill)"},
    {"id": "Rolling", "group": "Thống kê", "label": "Trung bình trượt 6 giờ (Rolling)"},
    {"id": "Interp", "group": "Thống kê", "label": "Nội suy theo thời gian (Interp)"},
    {"id": "KNN", "group": "Học máy", "label": "K láng giềng gần nhất (KNN, k=5)"},
    {"id": "MissForest", "group": "Học máy", "label": "MissForest (Random Forest lặp)"},
    {"id": "XGBoost", "group": "Học máy", "label": "XGBoost theo biến tương quan"},
    {"id": "BRITS", "group": "Học sâu", "label": "BRITS (RNN hai chiều)"},
    {"id": "SAITS", "group": "Học sâu", "label": "SAITS (Self-Attention)"},
    {"id": META1, "group": "Đề xuất", "label": "Meta-Ensemble Stacking (đề xuất)"},
    {"id": META2, "group": "Đề xuất", "label": "Meta-Ensemble + SAITS (đề xuất)"},
]
IMPUTATION_ORDER = [m["id"] for m in IMPUTATION_METHODS]
DL_METHODS = ("BRITS", "SAITS")

XCO2_METHODS = [
    {"id": "RF", "label": "Random Forest (bài báo)", "group": "Học máy"},
    {"id": "LR", "label": "Hồi quy tuyến tính", "group": "Thống kê"},
    {"id": "MLP", "label": "MLP 64-32-16", "group": "Học sâu"},
    {"id": "ResMLP", "label": "ResMLP (khối dư + LayerNorm)", "group": "Học sâu"},
    {"id": "FT", "label": "FT-Transformer", "group": "Học sâu"},
]

_OPTIONAL_LIBS = ("xgboost", "torch", "pypots")


def availability() -> dict[str, bool]:
    """Thư viện tuỳ chọn có cài không. Dùng `find_spec` (không import) nên không tải PyTorch lên API."""
    out = {}
    for mod in _OPTIONAL_LIBS:
        try:
            out[mod] = importlib.util.find_spec(mod) is not None
        except (ImportError, ValueError):
            out[mod] = False
    return out


def list_methods() -> list[dict[str, Any]]:
    av = availability()
    out = []
    for m in IMPUTATION_METHODS:
        need = {
            "XGBoost": ["xgboost"],
            "BRITS": ["torch", "pypots"],
            "SAITS": ["torch", "pypots"],
            META2: ["torch", "pypots", "xgboost"],
            META1: ["xgboost"],
        }.get(m["id"], [])
        miss = [n for n in need if not av.get(n)]
        out.append({**m, "available": not miss, "missing": miss})
    return out


def list_xco2_methods() -> list[dict[str, Any]]:
    av = availability()
    return [
        {**m, "available": m["id"] in ("RF", "LR", "MLP") or av.get("torch", False)}
        for m in XCO2_METHODS
    ]
