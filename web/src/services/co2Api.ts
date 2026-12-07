import axios from 'axios';
import type {
  IMetadataResponse,
  ICo2Stats,
  ITimeSeriesPoint,
  IHistogramBin,
  ISoundingCompactData,
  ICo2FilterState,
  ICurrentUserResponse,
  IGroundStationItem,
  IStationDetail,
  IStationMeasurementResponse,
  IGroundStationQueryParams,
  IStationMeasurementQueryParams,
  IPublishRequest,
  IPublishResponse,
  IPublishStatusResponse,
  IPartitionItem,
  IStationCreatePayload,
  IStationUpdatePayload,
  IImportCsvResult,
  ISystemMetrics,
  ILakeOverview,
  IRasterLayerItem,
  IRawFilesResponse,
  IPartitionTreeYear,
} from '../types/co2.ts';

import { API_BASE } from './apiBase.ts';

const api = axios.create({
  baseURL: API_BASE,
  withCredentials: true,
  timeout: 30000,
});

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
  return params;
}

export const co2Service = {
  getMetadata: (): Promise<IMetadataResponse> =>
    api.get<IMetadataResponse>('/metadata').then((r) => r.data),

  getStats: (filters: Partial<ICo2FilterState>): Promise<ICo2Stats> =>
    api.get<ICo2Stats>('/stats', { params: formatParams(filters) }).then((r) => r.data),

  getTimeseries: (filters: Partial<ICo2FilterState>): Promise<ITimeSeriesPoint[]> =>
    api.get<ITimeSeriesPoint[]>('/timeseries', { params: formatParams(filters) }).then((r) => r.data),

  getHistogram: (filters: Partial<ICo2FilterState>): Promise<IHistogramBin[]> =>
    api.get<IHistogramBin[]>('/histogram', { params: formatParams(filters) }).then((r) => r.data),

  getPoints: (filters: Partial<ICo2FilterState>, limit = 25000): Promise<ISoundingCompactData> =>
    api.get<ISoundingCompactData>('/points', { params: { ...formatParams(filters), limit } }).then((r) => r.data),

  getCurrentUser: (): Promise<ICurrentUserResponse> =>
    api.get<ICurrentUserResponse>('/user/me').then((r) => r.data),

  getGroundStations: (params?: IGroundStationQueryParams): Promise<IGroundStationItem[]> =>
    api.get<IGroundStationItem[]>('/stations', { params }).then((r) => r.data),

  getGroundStationDetail: (stationCode: string): Promise<IStationDetail> =>
    api.get<IStationDetail>(`/stations/${stationCode}`).then((r) => r.data),

  getGroundStationMeasurements: (
    stationCode: string,
    params?: IStationMeasurementQueryParams
  ): Promise<IStationMeasurementResponse> =>
    api.get<IStationMeasurementResponse>(`/stations/${stationCode}/measurements`, { params }).then((r) => r.data),

  getStationExportUrl: (stationCode: string): string =>
    `${API_BASE}/stations/${stationCode}/export`,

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

  // Admin APIs
  getSystemMetrics: (): Promise<ISystemMetrics> =>
    api.get<ISystemMetrics>('/system/metrics').then((r) => r.data),

  getLakeOverview: (): Promise<ILakeOverview> =>
    api.get<ILakeOverview>('/ingest/overview').then((r) => r.data),

  getIngestStatus: (): Promise<any> =>
    api.get<any>('/ingest/status').then((r) => r.data),

  startIngest: (payload: { satellite: string; limit: number | null; force: boolean }): Promise<any> =>
    api.post<any>('/ingest/start', payload).then((r) => r.data),

  getAdminSatellitePartitions: (): Promise<IPartitionItem[]> =>
    api.get<IPartitionItem[]>('/admin/satellite/partitions').then((r) => r.data),

  getSatelliteRawFiles: (satellite = 'OCO2', status = 'all'): Promise<IRawFilesResponse> =>
    api.get<IRawFilesResponse>('/admin/satellite/raw-files', { params: { satellite, status } }).then((r) => r.data),

  ingestSelectedFiles: (payload: { satellite: string; file_paths: string[]; force?: boolean }): Promise<any> =>
    api.post<any>('/admin/satellite/ingest-selected', payload).then((r) => r.data),

  getSatellitePartitionsTree: (satellite?: string): Promise<IPartitionTreeYear[]> =>
    api.get<IPartitionTreeYear[]>('/admin/satellite/partitions-tree', { params: { satellite } }).then((r) => r.data),

  getSatelliteExportUrl: (params: { satellite?: string; year?: number; month?: string; file_name?: string; format?: string; limit?: number }): string => {
    const q = new URLSearchParams();
    if (params.satellite) q.set('satellite', params.satellite);
    if (params.year) q.set('year', String(params.year));
    if (params.month) q.set('month', params.month);
    if (params.file_name) q.set('file_name', params.file_name);
    if (params.format) q.set('format', params.format);
    if (params.limit !== undefined) q.set('limit', String(params.limit));
    return `${API_BASE}/admin/satellite/export?${q.toString()}`;
  },

  verifySatelliteLake: (): Promise<{ status: string; total_files: number; errors: any[] }> =>
    api.post<{ status: string; total_files: number; errors: any[] }>('/admin/satellite/verify').then((r) => r.data),

  createGroundStation: (payload: IStationCreatePayload): Promise<IGroundStationItem> =>
    api.post<IGroundStationItem>('/admin/stations', payload).then((r) => r.data),

  updateGroundStation: (stationCode: string, payload: IStationUpdatePayload): Promise<IGroundStationItem> =>
    api.put<IGroundStationItem>(`/admin/stations/${stationCode}`, payload).then((r) => r.data),

  importStationMeasurementsCsv: (file: File): Promise<IImportCsvResult> => {
    const formData = new FormData();
    formData.append('file', file);
    return api.post<IImportCsvResult>('/admin/stations/measurements/import-csv', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }).then((r) => r.data);
  },
};
