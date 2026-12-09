// Kiểu dữ liệu của /admin/backups (backend: co2.api.backups). Hai loại backup độc lập: CSDL và tệp S3.

/** running | ok | partial | error | interrupted (đang chạy mà tiến trình đã chết). */
export type BackupJobState = 'running' | 'ok' | 'partial' | 'error' | 'interrupted' | string;

/** Lần chạy gần nhất của một loại backup (có thể đang chạy). */
export interface IBackupJob {
  kind: 'db' | 'files' | string;
  id: string;
  op: 'create' | 'verify' | 'restore' | string; // verify/restore chỉ chạy từ CLI
  state: BackupJobState;
  trigger: 'cli' | 'api' | string;
  phase: string;
  message: string;
  progress: number | null; // 0..100, null = chưa biết
  started_at: string | null;
  updated_at: string | null;
  finished_at: string | null;
  error: string | null;
  summary: Record<string, unknown> | null;
}

export interface IBackupDisk {
  free_bytes: number;
  total_bytes: number;
}

// ---------------------------------------------------------------- backup CSDL
export interface IDbEntry {
  name: string;
  size_bytes: number;
  sha256: string;
}

/** Kết quả `db verify` gần nhất của một snapshot (chạy bằng CLI). */
export interface IDbVerify {
  checked_at: string;
  ok: boolean;
  restore_drill: boolean; // true: đã khôi phục thử vào CSDL tạm; false: chỉ kiểm SHA-256
  databases: Array<Record<string, unknown>>;
}

export interface IDbSnapshot {
  id: string;
  created_at: string;
  duration_s: number | null;
  trigger: string;
  server_version: string | null;
  databases: IDbEntry[];
  skipped: string[]; // CSDL được yêu cầu nhưng chưa tồn tại (vd mlflow)
  total_bytes: number;
  verify: IDbVerify | null;
}

export interface IDbBackups {
  dir: string;
  disk: IBackupDisk;
  keep: number; // 0 = giữ tất cả
  databases: string[];
  job: IBackupJob | null;
  snapshots: IDbSnapshot[]; // mới nhất trước
}

// ---------------------------------------------------------------- backup tệp (S3)
export interface IMirrorBucket {
  bucket: string;
  objects: number;
  bytes: number;
  last_sync: string | null;
}

export interface IBucketRun {
  bucket: string;
  listed: number;
  copied: number;
  skipped: number;
  pruned: number;
  bytes_copied: number;
  bytes_total: number;
  errors: number;
  error_samples: string[];
}

/** `state`: ok | partial (có object lỗi, sẽ chép lại lần sau) | error. */
export interface IFilesRun {
  id: string;
  state: BackupJobState;
  trigger: string;
  prune: boolean;
  started_at: string;
  finished_at: string;
  duration_s: number;
  buckets: IBucketRun[];
  failed_buckets: Record<string, string>; // bucket không đọc được -> lý do
  totals: Record<string, number>;
  error: string | null;
}

/** Kết quả `files verify` gần nhất (chạy bằng CLI). `ok` = không mất/hỏng; `up_to_date` = khớp hẳn với bucket. */
export interface IFilesVerify {
  checked_at: string;
  deep: boolean; // true: đã băm MD5 so với ETag
  ok: boolean;
  up_to_date: boolean;
  buckets: Array<Record<string, unknown>>;
}

export interface IFilesBackups {
  dir: string;
  disk: IBackupDisk;
  buckets: string[]; // bucket được sao lưu
  job: IBackupJob | null;
  mirror: IMirrorBucket[];
  runs: IFilesRun[]; // mới nhất trước
  verify: IFilesVerify | null;
}

export interface IFilesBackupRequest {
  buckets?: string[];
  prune?: boolean;
}

/** Trả về khi khởi chạy (202): theo dõi tiến độ ở `job` của GET tương ứng. */
export interface IBackupStarted {
  kind: string;
  id: string;
  state: string;
}
