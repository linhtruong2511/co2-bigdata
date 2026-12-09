/**
 * Thang màu và dựng ô cho lớp lưới (U-3).
 *
 * `xco2_mean` dùng thang XCO₂ cố định (395–435 ppm) như lớp sounding để hai chế độ so sánh được.
 * Các biến còn lại dùng thang tuần tự (vàng nhạt → xanh đậm) theo khoảng giá trị của lát cắt đang xem.
 */
import type { GridKind, GridVar, IGridCell, IGridSlice } from '../types/grid.ts';
import { XCO2_MAX, XCO2_MIN, getXco2Color } from './colorScale.ts';

export interface GridVarSpec {
  key: GridVar;
  label: string;
  unit: string;
  digits: number;
  /** `log`: số quan trắc lệch phải, thang tuyến tính làm gần như mọi ô cùng một màu. */
  scale: 'linear' | 'log';
  /** Thang XCO₂ cố định thay vì theo dữ liệu. */
  fixedXco2?: boolean;
  only?: GridKind | 'interpolated';
}

export const GRID_VARS: GridVarSpec[] = [
  { key: 'xco2_mean', label: 'XCO₂ trung bình', unit: 'ppm', digits: 2, scale: 'linear', fixedXco2: true },
  { key: 'xco2_std', label: 'Độ lệch chuẩn trong ô', unit: 'ppm', digits: 2, scale: 'linear' },
  { key: 'n_obs', label: 'Số quan trắc (n_obs)', unit: '', digits: 0, scale: 'log' },
  { key: 'xco2_unc_mean', label: 'Độ bất định trung bình', unit: 'ppm', digits: 2, scale: 'linear' },
  { key: 'n_days', label: 'Số ngày có dữ liệu', unit: 'ngày', digits: 0, scale: 'linear', only: 'monthly' },
  {
    key: 'xco2_interp',
    label: 'XCO₂ nội suy (IDW)',
    unit: 'ppm',
    digits: 2,
    // Theo khoảng giá trị của tháng đang xem: thang cố định 395–435 ppm làm cả tháng chỉ còn một màu
    // (XCO₂ tháng thường chỉ lệch vài ppm). Đổi lại, màu không so sánh được giữa các tháng.
    scale: 'linear',
    only: 'interpolated',
  },
  {
    key: 'xco2_interp_unc',
    label: 'Độ bất định của bản đồ nội suy',
    unit: 'ppm',
    digits: 2,
    scale: 'linear',
    only: 'interpolated',
  },
];

export const gridVarSpec = (key: GridVar): GridVarSpec =>
  GRID_VARS.find((v) => v.key === key) ?? GRID_VARS[0];

/** Các biến chọn được cho một lát cắt (n_days chỉ có ở lưới tháng). */
export const availableGridVars = (slice: IGridSlice | null): GridVarSpec[] =>
  slice ? GRID_VARS.filter((v) => slice.vars.includes(v.key)) : GRID_VARS.filter((v) => !v.only);

// Vàng nhạt → xanh đậm (ColorBrewer YlGnBu, 5 mốc)
const RAMP: [number, number, number][] = [
  [255, 255, 204],
  [161, 218, 180],
  [65, 182, 196],
  [44, 127, 184],
  [37, 52, 148],
];

export const GRID_ALPHA = 225;

const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

function rampColor(t: number): [number, number, number, number] {
  const x = Math.max(0, Math.min(1, t)) * (RAMP.length - 1);
  const k = Math.min(RAMP.length - 2, Math.floor(x));
  const f = x - k;
  return [
    Math.round(lerp(RAMP[k][0], RAMP[k + 1][0], f)),
    Math.round(lerp(RAMP[k][1], RAMP[k + 1][1], f)),
    Math.round(lerp(RAMP[k][2], RAMP[k + 1][2], f)),
    GRID_ALPHA,
  ];
}

/** Khoảng giá trị của thang: cố định cho XCO₂, còn lại lấy min/max của các ô hữu hạn. */
export function gridDomain(variable: GridVar, slice: IGridSlice | null): [number, number] {
  const spec = gridVarSpec(variable);
  if (spec.fixedXco2) return [XCO2_MIN, XCO2_MAX];
  const col = slice?.cells[variable] ?? [];
  let lo = Infinity;
  let hi = -Infinity;
  for (const v of col) {
    if (v === null || !Number.isFinite(v)) continue;
    if (v < lo) lo = v;
    if (v > hi) hi = v;
  }
  if (!Number.isFinite(lo)) return [0, 1];
  if (spec.scale === 'log') lo = Math.max(lo, 1);
  // Mọi ô cùng giá trị: mở khoảng để thang không chia cho 0
  return hi > lo ? [lo, hi] : [lo, lo + 1];
}

/** Vị trí 0..1 của `value` trên thang (cho cả màu lẫn thanh chú giải). */
export function gridFraction(variable: GridVar, value: number, domain: [number, number]): number {
  const [lo, hi] = domain;
  if (gridVarSpec(variable).scale === 'log') {
    return (Math.log(Math.max(value, 1)) - Math.log(lo)) / (Math.log(hi) - Math.log(lo));
  }
  return (value - lo) / (hi - lo);
}

export function gridColor(
  variable: GridVar,
  value: number | null | undefined,
  domain: [number, number],
): [number, number, number, number] {
  if (value === null || value === undefined || !Number.isFinite(value)) return [156, 163, 175, 120];
  if (gridVarSpec(variable).fixedXco2) return getXco2Color(value, GRID_ALPHA);
  return rampColor(gridFraction(variable, value, domain));
}

/** CSS linear-gradient của thanh chú giải cho một biến. */
export function gridGradientCss(variable: GridVar): string {
  if (gridVarSpec(variable).fixedXco2) {
    const stops = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const [r, g, b] = getXco2Color(XCO2_MIN + f * (XCO2_MAX - XCO2_MIN));
      return `rgb(${r}, ${g}, ${b}) ${Math.round(f * 100)}%`;
    });
    return `linear-gradient(to right, ${stops.join(', ')})`;
  }
  const stops = RAMP.map((c, k) => `rgb(${c[0]}, ${c[1]}, ${c[2]}) ${(k / (RAMP.length - 1)) * 100}%`);
  return `linear-gradient(to right, ${stops.join(', ')})`;
}

/** Dựng hình vuông cho từng ô có dữ liệu. Ô (i, j) phủ [lat_min + i·res, +res) × [lon_min + j·res, +res). */
export function buildGridCells(slice: IGridSlice | null): IGridCell[] {
  if (!slice) return [];
  const { i, j } = slice.cells;
  const cells: IGridCell[] = [];
  for (let k = 0; k < i.length; k++) {
    const south = slice.lat_min + i[k] * slice.res;
    const west = slice.lon_min + j[k] * slice.res;
    const north = south + slice.res;
    const east = west + slice.res;
    const values: IGridCell['values'] = {};
    for (const name of slice.vars) values[name] = slice.cells[name]?.[k] ?? null;
    cells.push({
      i: i[k],
      j: j[k],
      polygon: [
        [west, south],
        [east, south],
        [east, north],
        [west, north],
        [west, south],
      ],
      lat: south + slice.res / 2,
      lon: west + slice.res / 2,
      values,
    });
  }
  return cells;
}

export function formatGridTime(kind: GridKind | 'interpolated', time: string): string {
  const [y, m, d] = time.split('-');
  return kind !== 'daily' ? `Tháng ${m}/${y}` : `${d}/${m}/${y}`;
}

export function formatGridValue(variable: GridVar, value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  const spec = gridVarSpec(variable);
  return `${value.toLocaleString('vi-VN', { minimumFractionDigits: spec.digits, maximumFractionDigits: spec.digits })}${spec.unit ? ` ${spec.unit}` : ''}`;
}
