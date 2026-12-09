// Kiểu dữ liệu của /admin/pipelines (backend: co2.api.pipelines). Tên trường là của API, không phải của Airflow.

export type RunState = 'queued' | 'running' | 'success' | 'failed' | string;

export interface IPipelineRun {
  run_id: string;
  state: RunState;
  run_type: string;
  logical_date: string | null;
  queued_at: string | null;
  start_date: string | null;
  end_date: string | null;
  triggered_by: string | null;
  conf: Record<string, unknown>;
}

export interface IPipelineTask {
  task_id: string;
  state: string | null; // null = chưa được lập lịch
  map_index: number;
  try_number: number;
  max_tries: number;
  start_date: string | null;
  end_date: string | null;
  duration_s: number | null;
}

export interface IPipelineRunDetail extends IPipelineRun {
  tasks: IPipelineTask[];
}

export interface IPipelineRunsPage {
  runs: IPipelineRun[];
  total: number;
}

export interface IPipeline {
  dag_id: string;
  /** false: Airflow chưa nạp DAG (đang quét hoặc tệp DAG lỗi); các trường còn lại rỗng. */
  found: boolean;
  description: string | null;
  is_paused: boolean | null;
  schedule: string | null; // cron hoặc "Asset"
  schedule_description: string | null;
  next_run_after: string | null;
  has_import_errors: boolean;
  tags: string[];
  latest_run: IPipelineRun | null;
}

/** Tham số kích hoạt: trường không gửi thì DAG dùng mặc định của nó. */
export interface IRunRequest {
  /** thu nhận: oco2|gosat2|acos|oco3|era5; xử lý: thêm `all` */
  source?: string;
  start?: string;
  end?: string;
  lookback_days?: number;
  retry_rejected?: boolean;
  force?: boolean;
}
