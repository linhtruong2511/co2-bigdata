"""Đánh giá nội suy bằng kiểm định chéo theo **khối không gian** (architecture.md M5.4).

Chia các ô quan trắc thành khối vuông ``block_deg`` độ rồi gán cả khối vào một fold: ô bị giấu luôn
nằm xa các ô huấn luyện hơn ``block_deg``, nên kết quả phản ánh việc nội suy vào vùng trống (quỹ đạo,
mây) chứ không phải nội suy giữa các ô sát nhau (kiểm định ngẫu nhiên sẽ lạc quan quá mức). Đây là
mốc để champion sau này phải vượt, trên cùng tập kiểm tra và cùng ``seed``.

Mỗi tháng nội suy độc lập (IDW không dùng thông tin thời gian) nên khối chỉ chia theo không gian;
khi có mô hình dùng nhiều tháng thì chia theo (khối, tháng).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from co2.ml.idw import IDWInterpolator, IDWParams


@dataclass
class Metrics:
    n: int  # số ô kiểm tra có dự đoán
    n_no_prediction: int  # số ô kiểm tra không có láng giềng trong max_distance_km (NaN)
    rmse: float
    mae: float
    bias: float  # trung bình (dự đoán − thực tế)
    r2: float
    rmse_mean_baseline: float  # dự đoán bằng trung bình tập huấn luyện: mốc kém nhất
    mean_unc: float  # độ bất định dự báo trung bình (ppm)
    coverage_1sigma: float  # tỉ lệ |sai số| <= độ bất định; hiệu chỉnh tốt ≈ 0,68

    def as_dict(self) -> dict[str, float | int]:
        return {
            k: (None if isinstance(v, float) and np.isnan(v) else v) for k, v in vars(self).items()
        }


@dataclass
class CVResult:
    y_true: np.ndarray = field(default_factory=lambda: np.empty(0))
    y_pred: np.ndarray = field(default_factory=lambda: np.empty(0))
    unc: np.ndarray = field(default_factory=lambda: np.empty(0))
    baseline: np.ndarray = field(default_factory=lambda: np.empty(0))  # trung bình tập huấn luyện

    def extend(self, other: CVResult) -> None:
        for name in ("y_true", "y_pred", "unc", "baseline"):
            setattr(self, name, np.concatenate([getattr(self, name), getattr(other, name)]))

    def metrics(self) -> Metrics:
        return compute_metrics(self.y_true, self.y_pred, self.unc, self.baseline)


def compute_metrics(
    y_true: np.ndarray, y_pred: np.ndarray, unc: np.ndarray, baseline: np.ndarray
) -> Metrics:
    ok = np.isfinite(y_pred)
    n_missing = int((~ok).sum())
    if not ok.any():
        nan = float("nan")
        return Metrics(0, n_missing, nan, nan, nan, nan, nan, nan, nan)
    t, p, u, b = y_true[ok], y_pred[ok], unc[ok], baseline[ok]
    err = p - t
    ss_tot = float(((t - t.mean()) ** 2).sum())
    return Metrics(
        n=int(ok.sum()),
        n_no_prediction=n_missing,
        rmse=float(np.sqrt((err**2).mean())),
        mae=float(np.abs(err).mean()),
        bias=float(err.mean()),
        r2=float(1 - (err**2).sum() / ss_tot) if ss_tot > 0 else float("nan"),
        rmse_mean_baseline=float(np.sqrt(((b - t) ** 2).mean())),
        mean_unc=float(u.mean()),
        coverage_1sigma=float((np.abs(err) <= u).mean()),
    )


def block_folds(
    lat: np.ndarray, lon: np.ndarray, *, block_deg: float, n_folds: int, seed: int
) -> np.ndarray:
    """Số fold (0..n_folds-1) của từng điểm; mọi điểm cùng khối thì cùng fold. Tất định theo ``seed``."""
    if block_deg <= 0:
        raise ValueError(f"block_deg phải > 0, nhận {block_deg!r}")
    if n_folds < 2:
        raise ValueError(f"n_folds phải >= 2, nhận {n_folds!r}")
    keys = np.stack([np.floor(lat / block_deg), np.floor(lon / block_deg)], axis=1)
    _, block_id = np.unique(keys, axis=0, return_inverse=True)
    block_id = block_id.ravel()
    n_blocks = int(block_id.max()) + 1
    order = np.random.default_rng(seed).permutation(n_blocks)
    fold_of_block = np.empty(n_blocks, dtype=int)
    fold_of_block[order] = np.arange(n_blocks) % n_folds
    return fold_of_block[block_id]


def block_cross_validate(
    lat: np.ndarray,
    lon: np.ndarray,
    values: np.ndarray,
    meas_unc: np.ndarray | None = None,
    *,
    params: IDWParams | None = None,
    block_deg: float = 2.0,
    n_folds: int = 5,
    seed: int = 0,
) -> CVResult:
    """Kiểm định chéo theo khối cho một tập ô quan trắc. Ít hơn 2 khối thì trả kết quả rỗng."""
    lat, lon, values = (np.asarray(a, dtype="float64") for a in (lat, lon, values))
    unc = None if meas_unc is None else np.asarray(meas_unc, dtype="float64")
    folds = block_folds(lat, lon, block_deg=block_deg, n_folds=n_folds, seed=seed)
    out = CVResult()
    for f in range(n_folds):
        test = folds == f
        train = ~test
        if not test.any() or not train.any():
            continue
        model = IDWInterpolator(params).fit(
            lat[train], lon[train], values[train], None if unc is None else unc[train]
        )
        pred, pred_unc = model.predict(lat[test], lon[test])
        out.extend(
            CVResult(
                y_true=values[test],
                y_pred=pred,
                unc=pred_unc,
                baseline=np.full(test.sum(), values[train].mean()),
            )
        )
    return out


def cross_validate_months(
    months: Sequence[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]],
    **kwargs,
) -> tuple[Metrics, list[Metrics]]:
    """Gộp sai số của nhiều tháng. Trả ``(chỉ số gộp, chỉ số từng tháng)`` theo thứ tự đầu vào."""
    pooled = CVResult()
    per_month: list[Metrics] = []
    for lat, lon, values, unc in months:
        r = block_cross_validate(lat, lon, values, unc, **kwargs)
        per_month.append(r.metrics())
        pooled.extend(r)
    return pooled.metrics(), per_month
