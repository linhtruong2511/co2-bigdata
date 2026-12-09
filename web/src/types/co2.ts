export interface ISatelliteTimelineItem {
  satellite: string;
  year: number;
  months: string[];
}

export interface IMetadataResponse {
  satellites: string[];
  available_years: number[];
  timeline: ISatelliteTimelineItem[];
  default_selection: {
    satellite: string;
    year: number;
    month: string;
  };
}

export interface IRasterLayerItem {
  id: string | number;
  name: string;
  title: string;
  alternate: string;
  wms_url: string;
  default_style?: string | null;
  bbox?: { min_lat: number; max_lat: number; min_lon: number; max_lon: number } | null;
  thumbnail_url?: string | null;
}

export interface ICo2FilterState {
  satellites: string[]; // e.g. ["OCO2", "GOSAT2"]
  year: number;
  month: string; // e.g. "02", "all", or "Q1".."Q4"
  // TODO(U4.5): API v1 bỏ qua hai bộ lọc này (pipeline chỉ giữ quality_flag = 0, chưa giữ chế độ quan sát).
  quality_flag?: number;
  observation_modes?: string[];
  min_xco2?: number;
  max_xco2?: number;
  min_lat?: number;
  max_lat?: number;
  min_lon?: number;
  max_lon?: number;
  /** Mã tỉnh/thành (`IProvinceProps.code`): lọc chính xác theo ranh giới hành chính (đa giác) ở server. */
  province?: string;
  station_radius_km?: number;
}

/** Thuộc tính một tỉnh/thành từ `GET /boundaries/provinces`. */
export interface IProvinceProps {
  code: string;
  name: string; // "Tỉnh Quảng Ninh"
  short_name: string; // "Quảng Ninh"
  /** [min_lon, min_lat, max_lon, max_lat] của đất liền + đảo gần, để căn khung nhìn. */
  bbox: [number, number, number, number];
}

export interface IProvinceFeature {
  type: 'Feature';
  properties: IProvinceProps;
  geometry: { type: 'MultiPolygon'; coordinates: number[][][][] };
}

export interface IProvinceCollection {
  type: 'FeatureCollection';
  features: IProvinceFeature[];
}

export interface ICo2Stats {
  total_soundings: number;
  mean_xco2: number;
  stddev_xco2: number;
  min_xco2: number;
  max_xco2: number;
  median_xco2: number;
}

export interface ITimeSeriesPoint {
  satellite: string;
  year: number;
  month: string;
  mean_xco2: number;
  count: number;
}

export interface IHistogramBin {
  bin_start: number;
  bin_end: number;
  count: number;
}

export interface ISoundingCompactData {
  count: number;
  columns: string[];
  data: (number | string)[][];
}

export type ActiveViewType = 'explorer' | 'stations' | 'settings' | 'admin';
export type AdminTabType = 'overview' | 'satellite' | 'pipelines' | 'users' | 'stations' | 'settings';

export interface IStationCreatePayload {
  station_code: string;
  name: string;
  latitude: number;
  longitude: number;
  province?: string;
  station_type?: string;
  address?: string;
  active?: boolean;
}

export interface IStationUpdatePayload {
  name?: string;
  latitude?: number;
  longitude?: number;
  province?: string | null;
  station_type?: string | null;
  address?: string | null;
  active?: boolean;
}

export type StationCoordStatus = 'ok' | 'missing' | 'out_of_bounds';

export interface IGroundStationItem {
  station_code: string;
  name: string;
  province: string | null;
  station_type: string | null;
  address: string | null;
  latitude: number | null; // null khi coord_status != 'ok'
  longitude: number | null;
  coord_status: StationCoordStatus;
  active: boolean;
  has_data: boolean;
  records_count: number | null;
  start_time: string | null;
  latest_time: string | null;
  updated_at: string;
}

export interface IStationParameterCoverage {
  key: string;
  name: string;
  unit: string;
  n_records: number;
  n_good: number; // qc_flag = 0
  start_time: string | null;
  end_time: string | null;
}

export interface IStationDetail extends IGroundStationItem {
  status_raw: string | null;
  available_parameters: string[];
  parameters: IStationParameterCoverage[];
}

export interface IStationMeasurementKPIs {
  mean: number;
  min: number;
  max: number;
  stddev: number;
  latest: number | null;
  total_records: number;
  start_time: string | null;
  end_time: string | null;
}

export interface IStationMeasurementResponse {
  station_code: string;
  parameter: {
    key: string;
    name: string;
    unit: string;
  };
  resolution: 'hourly' | 'daily';
  max_qc: number;
  kpis: IStationMeasurementKPIs;
  timeseries: [string, number | null][];
}

export interface IGroundStationQueryParams {
  q?: string;
  active?: boolean;
  has_data?: boolean;
}

export interface IStationMeasurementQueryParams {
  parameter?: string;
  from_date?: string;
  to_date?: string;
  resolution?: 'hourly' | 'daily';
  max_qc?: number;
}

export interface IStationFilterState {
  q: string;
  active: boolean | null;
  has_data: boolean | null;
}

export interface IPublishRequest {
  layer_type: 'raster' | 'vector';
  layer_name: string;
  display_title: string;
  min_lat: number;
  max_lat: number;
  min_lon: number;
  max_lon: number;
  year?: number;
  month?: number | string;
  satellites?: string[];
  quality_flag?: number;
  resolution_km?: number;
  interpolation_method?: 'idw';
  idw_power?: number;
  idw_k_neighbors?: number;
  max_features?: number;
}

export interface IPublishResponse {
  status: string;
  execution_id: string;
  layer_name: string;
  layer_type: 'raster' | 'vector';
  points_processed: number;
  message?: string;
}

export interface IPublishStatusResponse {
  execution_id: string;
  status: 'ready' | 'running' | 'finished' | 'failed';
  progress_percent: number;
  step_message: string;
  layer_name: string;
  dataset_url?: string;
  wms_url?: string;
  error?: string | null;
}
