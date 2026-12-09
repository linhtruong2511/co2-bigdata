import { create } from 'zustand';
import { gridService } from '../services/gridApi.ts';
import { productService } from '../services/productApi.ts';
import type { GridMode, GridSource, GridVar, IGridPoint, IGridSlice } from '../types/grid.ts';
import type { IProductMap } from '../types/product.ts';

// Chuỗi tại ô chỉ đọc tối đa ngần này thời điểm gần nhất (API giới hạn 366 mốc có dữ liệu mỗi lần).
const SERIES_MAX_STEPS = 300;

export interface IGridStore {
  mode: GridMode;
  /** Nguồn lưới đang xem (mỗi nguồn một store Zarr riêng). */
  source: GridSource;
  /** Danh sách ngày/tháng có dữ liệu, tải một lần cho mỗi (nguồn, loại); khóa `<nguồn>/<loại>`. */
  times: Record<string, string[]>;
  /** Chế độ `interpolated`: mã sản phẩm XCO₂ của từng tháng, khóa `<nguồn>/<thời điểm>`. */
  productIds: Record<string, number>;
  selectedTime: string | null;
  variable: GridVar;
  slice: IGridSlice | null;
  selectedCell: { i: number; j: number } | null;
  series: IGridPoint | null;
  isLoading: boolean;
  isSeriesLoading: boolean;
  error: string | null;
  seriesError: string | null;

  setMode: (mode: GridMode) => Promise<void>;
  setSource: (source: GridSource) => Promise<void>;
  selectTime: (time: string) => Promise<void>;
  /** Dịch `delta` mốc trong danh sách (âm = lùi). Không vượt biên. */
  stepTime: (delta: number) => Promise<void>;
  setVariable: (variable: GridVar) => void;
  selectCell: (cell: { i: number; j: number } | null) => Promise<void>;
}

// Số thứ tự request mới nhất: bỏ kết quả của request cũ khi người dùng bấm nhanh
let sliceRequestId = 0;
let seriesRequestId = 0;

const timesKey = (source: GridSource, kind: Exclude<GridMode, 'sounding'>): string => `${source}/${kind}`;

/** Bản đồ nội suy → cùng dạng lát cắt với lưới M4 để dùng chung lớp vẽ, chú giải, tooltip. */
function sliceOfProductMap(m: IProductMap): IGridSlice {
  const cells: IGridSlice['cells'] = { i: m.cells.i, j: m.cells.j, xco2_interp: m.cells.xco2 };
  if (m.cells.xco2_unc) cells.xco2_interp_unc = m.cells.xco2_unc;
  return {
    kind: 'interpolated',
    time: m.product.time,
    source: m.product.source,
    product_version: `${m.product.model_name} ${m.product.model_version}`,
    resolution_deg: m.res,
    lat_min: m.lat_min,
    lon_min: m.lon_min,
    res: m.res,
    n_lat: m.n_lat,
    n_lon: m.n_lon,
    vars: m.unc_product_id !== null ? ['xco2_interp', 'xco2_interp_unc'] : ['xco2_interp'],
    n_cells: m.n_cells,
    cells,
  };
}

const defaultVar = (mode: GridMode): GridVar => (mode === 'interpolated' ? 'xco2_interp' : 'xco2_mean');

function messageOf(err: unknown): string {
  const e = err as { response?: { status?: number; data?: { detail?: unknown } }; message?: string };
  const detail = e?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (e?.response?.status) return `Lỗi ${e.response.status} từ máy chủ`;
  return e?.message ?? 'Không tải được dữ liệu lưới';
}

export const useGridStore = create<IGridStore>((set, get) => ({
  mode: 'sounding',
  source: 'oco2',
  times: {},
  productIds: {},
  selectedTime: null,
  variable: 'xco2_mean',
  slice: null,
  selectedCell: null,
  series: null,
  isLoading: false,
  isSeriesLoading: false,
  error: null,
  seriesError: null,

  setSource: async (source) => {
    if (source === get().source) return;
    set({ source });
    // Nạp lại ở chế độ lưới hiện tại với nguồn mới (setMode đặt lại lát cắt, ô chọn và chuỗi thời gian)
    await get().setMode(get().mode);
  },

  setMode: async (mode) => {
    sliceRequestId++;
    seriesRequestId++;
    set({
      mode,
      variable: defaultVar(mode),
      slice: null,
      selectedTime: null,
      selectedCell: null,
      series: null,
      error: null,
      seriesError: null,
      isLoading: false,
      isSeriesLoading: false,
    });
    if (mode === 'sounding') return;

    const requestId = sliceRequestId;
    set({ isLoading: true });
    try {
      const key = timesKey(get().source, mode);
      let times = get().times[key];
      if (!times) {
        if (mode === 'interpolated') {
          // Danh mục sản phẩm M5: mỗi tháng một sản phẩm XCO₂ (cùng thời điểm thì lấy bản mới nhất)
          const page = await productService.list({
            product_type: 'xco2_monthly',
            source: get().source,
            limit: 500,
          });
          if (requestId !== sliceRequestId) return;
          const ids: Record<string, number> = {};
          for (const p of page.items) ids[`${get().source}/${p.time}`] = p.id;
          times = [...new Set(page.items.map((p) => p.time))];
          set((s) => ({ productIds: { ...s.productIds, ...ids } }));
        } else {
          times = (await gridService.getTimes(mode, get().source)).times;
          if (requestId !== sliceRequestId) return;
        }
        const loaded = times;
        set((s) => ({ times: { ...s.times, [key]: loaded } }));
      }
      if (times.length === 0) {
        set({ isLoading: false });
        return;
      }
      await get().selectTime(times[times.length - 1]); // mặc định: thời điểm mới nhất
    } catch (err) {
      if (requestId !== sliceRequestId) return;
      set({ isLoading: false, error: messageOf(err) });
    }
  },

  selectTime: async (time) => {
    const { mode } = get();
    if (mode === 'sounding') return;
    const requestId = ++sliceRequestId;
    const previousCell = get().selectedCell;
    set({ isLoading: true, error: null, selectedTime: time });
    try {
      let slice: IGridSlice;
      if (mode === 'interpolated') {
        const id = get().productIds[`${get().source}/${time}`];
        if (id === undefined) throw new Error(`Không có sản phẩm nội suy ở ${time}`);
        slice = sliceOfProductMap(await productService.getMap(id));
      } else {
        slice = await gridService.getSlice(mode, time, get().source);
      }
      if (requestId !== sliceRequestId) return;
      const { variable } = get();
      set({
        slice,
        isLoading: false,
        // n_days chỉ có ở lưới tháng: đổi sang lưới ngày thì quay về XCO₂ trung bình
        variable: slice.vars.includes(variable) ? variable : defaultVar(mode),
      });
      // Giữ ô đang chọn khi đổi thời điểm (biểu đồ chuỗi không phụ thuộc thời điểm) – không cần tải lại
      if (previousCell && !get().series && !get().isSeriesLoading) void get().selectCell(previousCell);
    } catch (err) {
      if (requestId !== sliceRequestId) return;
      set({ isLoading: false, slice: null, error: messageOf(err) });
    }
  },

  stepTime: async (delta) => {
    const { mode, selectedTime, times, source } = get();
    if (mode === 'sounding' || !selectedTime) return;
    const list = times[timesKey(source, mode)] ?? [];
    const at = list.indexOf(selectedTime);
    const next = list[at + delta];
    if (at >= 0 && next !== undefined) await get().selectTime(next);
  },

  setVariable: (variable) => set({ variable }),

  selectCell: async (cell) => {
    const requestId = ++seriesRequestId;
    const { mode, slice, times, source } = get();
    // Bản đồ nội suy không có chuỗi theo thời gian của một ô (mỗi tháng nội suy độc lập)
    if (!cell || mode === 'sounding' || mode === 'interpolated' || !slice) {
      set({ selectedCell: null, series: null, seriesError: null, isSeriesLoading: false });
      return;
    }
    set({ selectedCell: cell, isSeriesLoading: true, seriesError: null, series: null });
    const lat = slice.lat_min + (cell.i + 0.5) * slice.res; // tâm ô
    const lon = slice.lon_min + (cell.j + 0.5) * slice.res;
    const list = times[timesKey(source, mode)] ?? [];
    const start = list.length > SERIES_MAX_STEPS ? list[list.length - SERIES_MAX_STEPS] : undefined;
    try {
      const series = await gridService.getPoint(mode, lat, lon, source, { start });
      if (requestId !== seriesRequestId) return;
      set({ series, isSeriesLoading: false });
    } catch (err) {
      if (requestId !== seriesRequestId) return;
      set({ isSeriesLoading: false, seriesError: messageOf(err) });
    }
  },
}));
