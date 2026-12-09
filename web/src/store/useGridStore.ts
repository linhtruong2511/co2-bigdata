import { create } from 'zustand';
import { gridService } from '../services/gridApi.ts';
import type { GridKind, GridMode, GridSource, GridVar, IGridPoint, IGridSlice } from '../types/grid.ts';

// Chuỗi tại ô chỉ đọc tối đa ngần này thời điểm gần nhất (API giới hạn 366 mốc có dữ liệu mỗi lần).
const SERIES_MAX_STEPS = 300;

export interface IGridStore {
  mode: GridMode;
  /** Nguồn lưới đang xem (mỗi nguồn một store Zarr riêng). */
  source: GridSource;
  /** Danh sách ngày/tháng có dữ liệu, tải một lần cho mỗi (nguồn, loại); khóa `<nguồn>/<loại>`. */
  times: Record<string, string[]>;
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

const timesKey = (source: GridSource, kind: GridKind): string => `${source}/${kind}`;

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
        times = (await gridService.getTimes(mode, get().source)).times;
        if (requestId !== sliceRequestId) return;
        set((s) => ({ times: { ...s.times, [key]: times } }));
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
      const slice = await gridService.getSlice(mode, time, get().source);
      if (requestId !== sliceRequestId) return;
      const { variable } = get();
      set({
        slice,
        isLoading: false,
        // n_days chỉ có ở lưới tháng: đổi sang lưới ngày thì quay về XCO₂ trung bình
        variable: slice.vars.includes(variable) ? variable : 'xco2_mean',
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
    if (!cell || mode === 'sounding' || !slice) {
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
