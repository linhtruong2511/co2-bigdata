"""Nội suy IDW (nghịch đảo khoảng cách) cho lưới XCO2: baseline của M5.

Hàm thuần numpy, không đụng S3/Postgres. Đầu vào là các ô **có quan trắc** (tâm ô + giá trị), đầu ra
là giá trị nội suy và **độ bất định** tại các điểm cần dự đoán.

Độ bất định (ppm) gộp hai nguồn, coi như độc lập::

    unc² = spread² + meas² + dist²
    spread² = phương sai có trọng số của các ô láng giềng quanh điểm   (sai số nội suy)
    meas²   = Σ w_i² · σ_i²  (w_i = trọng số chuẩn hóa, σ_i = xco2_unc_mean của ô)  (sai số đo)
    dist    = distance_unc_ppm_per_km · khoảng cách tới ô quan trắc gần nhất  (xa dữ liệu thì kém chắc)

Điểm cách ô quan trắc gần nhất quá ``max_distance_km`` thì trả ``NaN`` (không ngoại suy ra vùng
không có dữ liệu). Khi chỉ có một láng giềng thì không ước lượng được độ phân tán, dùng độ lệch
chuẩn của toàn bộ giá trị huấn luyện làm giá trị dự phòng (thận trọng, không báo nhỏ hơn thực tế).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

KM_PER_DEG_LAT = 110.57
KM_PER_DEG_LON_EQ = 111.32
_MIN_DIST_KM = 1e-3  # sàn khoảng cách: điểm trùng ô quan trắc ≈ trả đúng giá trị ô đó
_CHUNK_ELEMS = 4_000_000  # số phần tử ma trận khoảng cách mỗi lượt (~16 MB float32)


@dataclass(frozen=True)
class IDWParams:
    """Tham số IDW; ghi vào ``stats``/tag COG để truy vết."""

    power: float = 2.0  # số mũ khoảng cách
    k: int = 12  # số láng giềng gần nhất
    max_distance_km: float = 300.0  # xa hơn thì NaN
    # Độ bất định cộng thêm theo khoảng cách tới ô gần nhất. Chỉ có spread thì điểm giữa hai ô cùng
    # giá trị báo bất định thấp dù cách dữ liệu rất xa. 0,005 hiệu chỉnh bằng kiểm định chéo khối 2°
    # trên lưới tháng OCO-2 2025 (coverage 1σ từ 0,56 lên ~0,68); đo lại khi đổi nguồn/tham số.
    distance_unc_ppm_per_km: float = 0.005

    def __post_init__(self) -> None:
        if self.power <= 0:
            raise ValueError(f"power phải > 0, nhận {self.power!r}")
        if self.k < 1:
            raise ValueError(f"k phải >= 1, nhận {self.k!r}")
        if self.max_distance_km <= 0:
            raise ValueError(f"max_distance_km phải > 0, nhận {self.max_distance_km!r}")
        if self.distance_unc_ppm_per_km < 0:
            raise ValueError(
                f"distance_unc_ppm_per_km phải >= 0, nhận {self.distance_unc_ppm_per_km!r}"
            )

    def as_dict(self) -> dict[str, float | int]:
        return asdict(self)


class IDWInterpolator:
    """Giao diện ``fit()/predict()`` chung của Model Zoo (architecture.md M5.2)."""

    def __init__(self, params: IDWParams | None = None) -> None:
        self.params = params or IDWParams()
        self._fitted = False

    def fit(
        self,
        lat: np.ndarray,
        lon: np.ndarray,
        values: np.ndarray,
        meas_unc: np.ndarray | None = None,
    ) -> IDWInterpolator:
        """Nạp các ô quan trắc. ``meas_unc``: sai số đo mỗi ô (ppm); bỏ trống = coi bằng 0.

        Bỏ qua điểm có giá trị/tọa độ NaN. Cần ít nhất một điểm hợp lệ.
        """
        lat = np.asarray(lat, dtype="float64")
        lon = np.asarray(lon, dtype="float64")
        values = np.asarray(values, dtype="float64")
        if not (lat.shape == lon.shape == values.shape) or lat.ndim != 1:
            raise ValueError("lat, lon, values phải cùng là mảng 1 chiều cùng độ dài")
        unc = np.zeros_like(values) if meas_unc is None else np.asarray(meas_unc, dtype="float64")
        if unc.shape != values.shape:
            raise ValueError("meas_unc phải cùng độ dài với values")
        ok = np.isfinite(lat) & np.isfinite(lon) & np.isfinite(values)
        if not ok.any():
            raise ValueError("không có điểm quan trắc hợp lệ để nội suy")
        self._lat, self._lon, self._val = lat[ok], lon[ok], values[ok]
        self._unc = np.where(np.isfinite(unc[ok]), unc[ok], 0.0)
        self._fallback_spread = float(self._val.std()) if len(self._val) > 1 else 0.0
        self._fitted = True
        return self

    @property
    def n_train(self) -> int:
        return len(self._val) if self._fitted else 0

    def predict(self, lat: np.ndarray, lon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Trả ``(giá trị, độ bất định)`` cùng hình dạng với ``lat``/``lon`` (1 chiều)."""
        if not self._fitted:
            raise RuntimeError("gọi fit() trước predict()")
        lat = np.asarray(lat, dtype="float64")
        lon = np.asarray(lon, dtype="float64")
        if lat.shape != lon.shape or lat.ndim != 1:
            raise ValueError("lat, lon phải là mảng 1 chiều cùng độ dài")
        mean = np.full(lat.shape, np.nan)
        unc = np.full(lat.shape, np.nan)
        n_obs = len(self._val)
        chunk = max(1, _CHUNK_ELEMS // n_obs)
        for s in range(0, len(lat), chunk):
            sl = slice(s, s + chunk)
            mean[sl], unc[sl] = self._predict_chunk(lat[sl], lon[sl])
        return mean, unc

    def _distances_km(self, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
        """Ma trận khoảng cách (điểm dự đoán × ô quan trắc), xấp xỉ phẳng cục bộ (đủ cho AOI)."""
        dy = (lat[:, None] - self._lat[None, :]) * KM_PER_DEG_LAT
        cos_mid = np.cos(np.radians((lat[:, None] + self._lat[None, :]) / 2))
        dx = (lon[:, None] - self._lon[None, :]) * KM_PER_DEG_LON_EQ * cos_mid
        return np.hypot(dx, dy)

    def _predict_chunk(self, lat: np.ndarray, lon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        p = self.params
        dist = self._distances_km(lat, lon)
        k = min(p.k, dist.shape[1])
        if k < dist.shape[1]:
            idx = np.argpartition(dist, k - 1, axis=1)[:, :k]
        else:
            idx = np.broadcast_to(np.arange(k), (dist.shape[0], k))
        d = np.take_along_axis(dist, idx, axis=1)
        v = self._val[idx]
        s = self._unc[idx]

        near = d.min(axis=1)
        within = d <= p.max_distance_km  # chỉ dùng láng giềng trong bán kính
        w = np.where(within, 1.0 / np.maximum(d, _MIN_DIST_KM) ** p.power, 0.0)
        wsum = w.sum(axis=1)
        valid = (near <= p.max_distance_km) & (wsum > 0)
        wn = np.divide(w, wsum[:, None], out=np.zeros_like(w), where=wsum[:, None] > 0)

        mean = (wn * v).sum(axis=1)
        n_used = within.sum(axis=1)
        spread2 = (wn * (v - mean[:, None]) ** 2).sum(axis=1)
        spread2 = np.where(n_used >= 2, spread2, self._fallback_spread**2)
        meas2 = (wn**2 * s**2).sum(axis=1)
        unc = np.sqrt(spread2 + meas2 + (p.distance_unc_ppm_per_km * near) ** 2)
        return np.where(valid, mean, np.nan), np.where(valid, unc, np.nan)
