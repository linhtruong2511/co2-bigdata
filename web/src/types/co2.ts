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
  station_radius_km?: number;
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

export interface ICurrentUserResponse {
  authenticated: boolean;
  user?: Record<string, any>;
  message?: string;
  error?: string;
  status_code?: number;
}

export type ActiveViewType = 'explorer' | 'stations' | 'settings' | 'admin';
export type AdminTabType = 'overview' | 'satellite' | 'stations' | 'settings';

export interface IPartitionItem {
  satellite: string;
  year: number;
  month: string;
  file_count: number;
  size_mb: number;
  soundings: number;
  path: string;
}

export interface IStationCreatePayload {
  station_code: string;
  station_name: string;
  latitude: number;
  longitude: number;
  address?: string;
  station_id?: string;
  status?: number;
}

export interface IStationUpdatePayload {
  station_name?: string;
  latitude?: number;
  longitude?: number;
  address?: string;
  status?: number;
}

export interface IImportCsvResult {
  status: string;
  imported_records: number;
  affected_stations: string[];
}

export interface ISystemMetrics {
  cpu: {
    percent: number;
    cores_logical: number;
    cores_physical: number;
  };
  memory: {
    percent: number;
    used_gb: number;
    total_gb: number;
  };
  disk: {
    percent: number;
    free_gb: number;
    total_gb: number;
  };
  host: {
    os: string;
    release: string;
    architecture: string;
    python_version: string;
  };
  engine: {
    duckdb_version: string;
  };
  uptime_seconds: number;
}

export interface ILakeOverview {
  raw_files: {
    total: number;
    OCO2: number;
    GOSAT2: number;
  };
  parquet_files: {
    total: number;
  };
  data_lake: {
    total_size_mb: number;
    total_soundings: number;
  };
}

export interface IGroundStationItem {
  station_code: string;
  station_id: string;
  station_name: string;
  address: string | null;
  latitude: number;
  longitude: number;
  status: number;
  has_data: boolean;
  records_count?: number;
  latest_time?: string;
}

export interface IStationDetail extends IGroundStationItem {
  available_parameters: string[];
  start_time?: string;
  end_time?: string;
}

export interface IStationMeasurementKPIs {
  mean: number;
  min: number;
  max: number;
  stddev: number;
  latest: number;
  total_records: number;
  start_time?: string;
  end_time?: string;
}

export interface IStationMeasurementResponse {
  station_code: string;
  parameter: {
    key: string;
    name: string;
    unit: string;
  };
  kpis: IStationMeasurementKPIs;
  timeseries: [string, number | null][];
}

export interface IGroundStationQueryParams {
  q?: string;
  status?: number;
  has_data?: boolean;
}

export interface IStationMeasurementQueryParams {
  parameter?: string;
  from_date?: string;
  to_date?: string;
  resolution?: string;
}

export interface IStationFilterState {
  q: string;
  status: number | null;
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

export interface IRawFileItem {
  filename: string;
  full_path: string;
  size_mb: number;
  year: number;
  month: string;
  status: 'unprocessed' | 'imported';
  modified_time: string;
}

export interface IRawFilesResponse {
  satellite: string;
  total_raw: number;
  unprocessed_count: number;
  imported_count: number;
  files: IRawFileItem[];
}

export interface IPartitionTreeFile {
  filename: string;
  satellite: string;
  size_mb: number;
  soundings: number;
  path: string;
}

export interface IPartitionTreeMonth {
  month: string;
  file_count: number;
  size_mb: number;
  soundings: number;
  files: IPartitionTreeFile[];
}

export interface IPartitionTreeYear {
  year: number;
  total_files: number;
  total_size_mb: number;
  total_soundings: number;
  months: IPartitionTreeMonth[];
}
