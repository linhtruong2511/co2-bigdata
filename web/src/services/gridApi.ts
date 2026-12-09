import axios from 'axios';
import type { GridKind, GridSource, GridVar, IGridPoint, IGridSlice, IGridTimes } from '../types/grid.ts';
import { API_BASE } from './apiBase.ts';
import { attachAuth } from './http.ts';

const api = attachAuth(axios.create({ baseURL: API_BASE, timeout: 30000 }));

export const gridService = {
  /** Các ngày/tháng có dữ liệu lưới (tăng dần). */
  async getTimes(kind: GridKind, source: GridSource): Promise<IGridTimes> {
    const { data } = await api.get<IGridTimes>('/grid/times', { params: { kind, source } });
    return data;
  },

  /** Lát cắt tại một ngày (`YYYY-MM-DD`) hoặc tháng (`YYYY-MM-01`); mặc định mọi biến. */
  async getSlice(kind: GridKind, time: string, source: GridSource, vars?: GridVar[]): Promise<IGridSlice> {
    const { data } = await api.get<IGridSlice>(`/grid/${kind}/${time}`, {
      params: { source, ...(vars && vars.length > 0 ? { vars: vars.join(',') } : {}) },
    });
    return data;
  },

  /** Chuỗi thời gian tại ô chứa (lat, lon); chỉ gồm các thời điểm ô có quan trắc. */
  async getPoint(
    kind: GridKind,
    lat: number,
    lon: number,
    source: GridSource,
    range?: { start?: string; end?: string },
  ): Promise<IGridPoint> {
    const { data } = await api.get<IGridPoint>(`/grid/${kind}/point`, {
      params: { lat, lon, source, ...range },
    });
    return data;
  },
};
