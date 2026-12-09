import axios from 'axios';
import type {
  IMetadataResponse,
  ICo2Stats,
  ITimeSeriesPoint,
  IHistogramBin,
  ISoundingCompactData,
  ICo2FilterState,
  IGroundStationItem,
  IStationDetail,
  IStationMeasurementResponse,
  IGroundStationQueryParams,
  IStationMeasurementQueryParams,
  IPublishRequest,
  IPublishResponse,
  IPublishStatusResponse,
  IStationCreatePayload,
  IStationUpdatePayload,
  IRasterLayerItem,
  IProvinceCollection,
} from '../types/co2.ts';

import { API_BASE } from './apiBase.ts';
import { saveResponseBlob, unwrapBlobError } from './download.ts';
import { attachAuth } from './http.ts';

const api = attachAuth(
  axios.create({
    baseURL: API_BASE,
    timeout: 30000,
  }),
);

export function formatParams(filters: Partial<ICo2FilterState>): Record<string, any> {
  const params: Record<string, any> = {};
  if (filters.satellites && filters.satellites.length > 0) {
    params.satellites = filters.satellites.join(',');
  }
  if (filters.year !== undefined) params.year = filters.year;
  if (filters.month !== undefined && filters.month !== 'all') params.month = filters.month;
  if (filters.quality_flag !== undefined) params.quality_flag = filters.quality_flag;
  if (filters.min_xco2 !== undefined) params.min_xco2 = filters.min_xco2;
  if (filters.max_xco2 !== undefined) params.max_xco2 = filters.max_xco2;
  if (filters.min_lat !== undefined) params.min_lat = filters.min_lat;
  if (filters.max_lat !== undefined) params.max_lat = filters.max_lat;
  if (filters.min_lon !== undefined) params.min_lon = filters.min_lon;
  if (filters.max_lon !== undefined) params.max_lon = filters.max_lon;
  if (filters.province) params.province = filters.province;
  return params;
}

export const co2Service = {
  getMetadata: (): Promise<IMetadataResponse> =>
    api.get<IMetadataResponse>('/metadata').then((r) => r.data),

  /** Ranh giới 34 tỉnh/thành (GeoJSON, ~0,5 MB): tải một lần. */
  getProvinces: (): Promise<IProvinceCollection> =>
    api.get<IProvinceCollection>('/boundaries/provinces').then((r) => r.data),

  getStats: (filters: Partial<ICo2FilterState>): Promise<ICo2Stats> =>
    api.get<ICo2Stats>('/stats', { params: formatParams(filters) }).then((r) => r.data),

  getTimeseries: (filters: Partial<ICo2FilterState>): Promise<ITimeSeriesPoint[]> =>
    api.get<ITimeSeriesPoint[]>('/timeseries', { params: formatParams(filters) }).then((r) => r.data),

  getHistogram: (filters: Partial<ICo2FilterState>): Promise<IHistogramBin[]> =>
    api.get<IHistogramBin[]>('/histogram', { params: formatParams(filters) }).then((r) => r.data),

  getPoints: (filters: Partial<ICo2FilterState>, limit = 25000): Promise<ISoundingCompactData> =>
    api.get<ISoundingCompactData>('/points', { params: { ...formatParams(filters), limit } }).then((r) => r.data),

  getGroundStations: (params?: IGroundStationQueryParams): Promise<IGroundStationItem[]> =>
    api.get<IGroundStationItem[]>('/stations', { params }).then((r) => r.data),

  getGroundStationDetail: (stationCode: string): Promise<IStationDetail> =>
    api.get<IStationDetail>(`/stations/${encodeURIComponent(stationCode)}`).then((r) => r.data),

  getGroundStationMeasurements: (
    stationCode: string,
    params?: IStationMeasurementQueryParams
  ): Promise<IStationMeasurementResponse> =>
    api.get<IStationMeasurementResponse>(`/stations/${encodeURIComponent(stationCode)}/measurements`, { params }).then((r) => r.data),

  /** Tải CSV số đo của trạm (cần token nên không dùng liên kết `<a href>`). */
  downloadStationExport: async (stationCode: string): Promise<string> => {
    try {
      const r = await api.get<Blob>(`/stations/${encodeURIComponent(stationCode)}/export`, {
        responseType: 'blob',
        timeout: 300000,
      });
      return saveResponseBlob(r, `station_${stationCode}_measurements.csv`);
    } catch (err) {
      throw await unwrapBlobError(err);
    }
  },

  /** Xuất sounding theo bộ lọc hiện tại (CSV/GeoJSON). Server cắt ở `API_EXPORT_MAX_ROWS` và báo trong header. */
  exportSoundings: async (
    filters: Partial<ICo2FilterState>,
    format: 'csv' | 'geojson',
  ): Promise<{ fileName: string; totalRows: number; exportedRows: number; truncated: boolean }> => {
    try {
      const r = await api.get<Blob>('/admin/export', {
        params: { ...formatParams(filters), format },
        responseType: 'blob',
        timeout: 300000,
      });
      const fileName = saveResponseBlob(r, `soundings.${format}`);
      return {
        fileName,
        totalRows: Number(r.headers['x-total-rows'] ?? 0),
        exportedRows: Number(r.headers['x-exported-rows'] ?? 0),
        truncated: r.headers['x-truncated'] === 'true',
      };
    } catch (err) {
      throw await unwrapBlobError(err);
    }
  },

  publishDataset: (payload: IPublishRequest): Promise<IPublishResponse> =>
    api.post<IPublishResponse>('/publish', payload).then((r) => r.data),

  getPublishStatus: (executionId: string, layerName?: string, displayTitle?: string): Promise<IPublishStatusResponse> =>
    api.get<IPublishStatusResponse>(`/publish/status/${executionId}`, {
      params: {
        ...(layerName ? { layer_name: layerName } : {}),
        ...(displayTitle ? { display_title: displayTitle } : {}),
      },
    }).then((r) => r.data),

  getRasterLayers: (): Promise<IRasterLayerItem[]> =>
    api.get<IRasterLayerItem[]>('/geonode/raster-layers').then((r) => r.data),

  // Admin APIs (trạm mặt đất; kho/pipeline/dịch vụ ở adminApi.ts)
  createGroundStation: (payload: IStationCreatePayload): Promise<IGroundStationItem> =>
    api.post<IGroundStationItem>('/admin/stations', payload).then((r) => r.data),

  updateGroundStation: (stationCode: string, payload: IStationUpdatePayload): Promise<IGroundStationItem> =>
    api.patch<IGroundStationItem>(`/admin/stations/${encodeURIComponent(stationCode)}`, payload).then((r) => r.data),
};
