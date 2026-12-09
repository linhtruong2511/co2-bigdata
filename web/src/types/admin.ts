// Kiểu dữ liệu của /admin/overview, /admin/services, /admin/raw-files, /admin/processing-runs
// (backend: co2.api.admin_data, co2.api.services).

/** Trạng thái xử lý của một tệp RAW so với params_hash hiện hành: công đoạn grid (nguồn vệ tinh) hoặc aux (ERA5). */
export type ProcessingState = 'OK' | 'ERROR' | 'STALE' | 'PENDING';

export interface IOverview {
  raw: {
    total: number;
    by_status: Record<string, number>; // REGISTERED / REJECTED
    by_source: Record<string, number>;
    total_size_bytes: number;
    time_start: string | null;
    time_end: string | null;
  };
  processing: {
    stage: string;
    params_hash: string;
    by_state: Record<ProcessingState, number>; // chỉ nguồn vệ tinh (OCO-2, GOSAT-2, ACOS, OCO-3)
  };
  /** ERA5 (lưới phụ trợ): công đoạn `aux` và băm riêng, tách khỏi `processing`. */
  processing_aux: {
    stage: string;
    params_hash: string;
    by_state: Record<ProcessingState, number>;
  };
}

export type ServiceStatus = 'ok' | 'degraded' | 'down' | 'unconfigured';

export interface IServiceStatus {
  name: 'postgres' | 's3' | 'airflow' | 'dask' | string;
  status: ServiceStatus;
  detail: string;
  latency_ms: number | null;
  info: Record<string, unknown>;
}

export interface IRawFile {
  id: number;
  source: string;
  product: string;
  version: string;
  file_name: string;
  object_key: string;
  time_start: string | null;
  time_end: string | null;
  size_bytes: number | null;
  status: 'REGISTERED' | 'REJECTED' | string;
  reject_reason: string | null;
  ingested_at: string;
  has_footprint: boolean; // false: không có sounding nào trong AOI
  processing: ProcessingState | null; // null: không áp dụng (REJECTED, nguồn khác)
  processing_error: string | null;
}

export interface IPage<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
  params_hash: string;
}

export interface IProcessingRun {
  id: number;
  raw_file_id: number;
  file_name: string;
  stage: string;
  params_hash: string;
  is_current: boolean; // false = xử lý bằng tham số cũ
  status: 'OK' | 'ERROR' | string;
  error: string | null;
  n_total: number | null;
  n_aoi: number | null;
  n_qc: number | null;
  n_cells: number | null;
  elapsed_s: number | null;
  processed_at: string;
}

export interface IRawFilesQuery {
  status?: string;
  source?: string;
  processing?: ProcessingState;
  start?: string;
  end?: string;
  limit?: number;
  offset?: number;
}

export interface IRunsQuery {
  status?: string;
  stage?: string;
  raw_file_id?: number;
  limit?: number;
  offset?: number;
}

// /admin/partitions: cây phân vùng sounding trên S3 (backend: co2.api.partitions)
export interface IPartitionTotals {
  n_files: number;
  size_bytes: number;
  n_soundings: number; // tổng các tệp đọc được
  n_unreadable: number; // số tệp không đọc được footer Parquet
}

export interface IPartitionFile {
  name: string;
  day: string;
  size_bytes: number;
  n_soundings: number | null;
  error: string | null;
}

export interface IPartitionMonth extends IPartitionTotals {
  month: number;
  files: IPartitionFile[];
}

export interface IPartitionYear extends IPartitionTotals {
  year: number;
  months: IPartitionMonth[];
}

export interface IPartitionSource extends IPartitionTotals {
  source: string;
  years: IPartitionYear[];
}

export interface IPartitionTree {
  sources: IPartitionSource[];
}
