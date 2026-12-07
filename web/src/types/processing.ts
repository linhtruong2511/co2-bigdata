// Kiểu dữ liệu cho phân hệ Xử lý dữ liệu (khớp với routes/processing.py)

export type JobStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';

export type JobType =
  | 'imputation_benchmark'
  | 'imputation_run'
  | 'co_model_train'
  | 'co_to_co2'
  | 'xco2_model_train'
  | 'xco2_to_co2'
  | 'co2_map';

export interface IJobFile {
  name: string;
  label: string;
  kind: string;
  size: number;
}

export interface IJob {
  id: string;
  type: JobType;
  type_label: string;
  params: Record<string, any>;
  status: JobStatus;
  progress: number;
  message: string;
  user?: string;
  created_at: string;
  updated_at: string;
  started_at?: string;
  finished_at?: string;
  duration_s?: number;
  files: IJobFile[];
  result: Record<string, any> | null;
  error: string | null;
}

export interface IInputFile {
  name: string;
  size: number;
  modified: string;
}

export interface IStationSource {
  id: string;
  label: string;
  available: boolean;
  size_mb?: number;
}

export interface IRegionPreset {
  name: string;
  format: string;
  bbox?: number[];
  n_polygons?: number;
  ok: boolean;
  error?: string;
}

export interface IProcessingOverview {
  inputs: Record<string, { label: string; files: IInputFile[] }>;
  station_sources: IStationSource[];
  station_meta_count: number;
  ground_mobile: {
    files: IInputFile[];
    rows?: number;
    saturated?: number;
    with_xy?: number;
    start?: string;
    end?: string;
    error?: string;
  };
  xco2: {
    csv: { file: string; rows?: number; sources?: Record<string, number>; error?: string }[];
    parquet: Record<string, number>;
  };
  regions: IRegionPreset[];
  libraries: Record<string, boolean>;
  models: Record<string, number>;
}

export interface IStationInventory {
  stationCode: string;
  name?: string;
  lat?: number;
  lon?: number;
  n: number;
  start: string;
  end: string;
  co_cover: number;
  n_CO: number;
  n_NO2: number;
  n_O3: number;
  n_SO2: number;
}

export interface IMethodInfo {
  id: string;
  label: string;
  group: string;
  available: boolean;
  missing?: string[];
}

export interface IMethodsResponse {
  imputation: IMethodInfo[];
  scenarios: string[];
  xco2: IMethodInfo[];
  libraries: Record<string, boolean>;
  job_types: Record<string, string>;
}

export interface IModelMeta {
  id: string;
  task: 'imputation' | 'co_co2' | 'xco2_co2';
  method: string;
  key: string;
  created_at: string;
  size?: number;
  metrics?: Record<string, any>;
  formula?: string;
  n_train?: number;
  n_params?: number | null;
  variables?: string[];
  epochs?: number;
  train_seconds?: number;
  xco2_train_range?: number[];
  feature_set?: string;
  [key: string]: any;
}

export type RegionSpec =
  | null
  | { type: 'preset'; name: string }
  | { type: 'bbox'; bbox: [number, number, number, number]; name?: string }
  | { type: 'geojson'; geometry: any; name?: string };

export interface IRegionPreview {
  region: { name: string; bbox: number[]; n_polygons: number } | null;
  geojson?: any;
}
