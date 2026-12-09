// Kiểu dữ liệu lưới ngày/tháng (U-3), khớp phản hồi của `co2/api/grid.py`.

export type GridKind = 'daily' | 'monthly';
/** Nguồn lưới (chữ thường, khớp tham số `source` của API): `oco2`, `gosat2`. Mỗi nguồn có store Zarr riêng. */
export type GridSource = string;
/** `interpolated`: bản đồ nội suy liên tục của M5 (`/products`), không phải lưới thưa của M4. */
export type GridMode = 'sounding' | GridKind | 'interpolated';

export type GridVar =
  | 'xco2_mean'
  | 'xco2_std'
  | 'n_obs'
  | 'xco2_unc_mean'
  | 'n_days'
  // chỉ có ở bản đồ nội suy (M5)
  | 'xco2_interp'
  | 'xco2_interp_unc';

export interface IGridTimes {
  kind: GridKind;
  times: string[]; // YYYY-MM-DD (tháng: ngày đầu tháng)
  first: string | null;
  last: string | null;
}

/**
 * Lát cắt dạng cột chỉ gồm các ô có quan trắc (n_obs > 0). Ô (i, j) phủ
 * [lat_min + i·res, lat_min + (i+1)·res) × [lon_min + j·res, lon_min + (j+1)·res):
 * i đếm từ NAM lên bắc, j từ TÂY sang đông, và lat_min/lon_min là CẠNH của ô (0, 0), không phải tâm.
 */
export interface IGridSlice {
  /** `interpolated` khi dựng từ `/products/{id}/map`. */
  kind: GridKind | 'interpolated';
  time: string;
  source: string | null;
  product_version: string | null;
  resolution_deg: number;
  lat_min: number;
  lon_min: number;
  res: number;
  n_lat: number;
  n_lon: number;
  vars: GridVar[];
  n_cells: number;
  cells: { i: number[]; j: number[] } & Partial<Record<GridVar, (number | null)[]>>;
}

export interface IGridPoint {
  kind: GridKind;
  lat: number; // tâm ô
  lon: number;
  i: number;
  j: number;
  vars: GridVar[];
  n_scanned: number;
  n_points: number;
  time: string[];
  series: Partial<Record<GridVar, (number | null)[]>>;
}

/** Một ô đã dựng sẵn cho deck.gl. */
export interface IGridCell {
  i: number;
  j: number;
  /** Vòng đóng [lon, lat] của hình vuông. */
  polygon: [number, number][];
  lat: number; // tâm ô
  lon: number;
  values: Partial<Record<GridVar, number | null>>;
}
