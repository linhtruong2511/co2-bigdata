import React from 'react';

const STYLE: Record<string, string> = {
  // run / task của Airflow
  success: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  failed: 'bg-rose-50 text-rose-700 border-rose-200',
  running: 'bg-sky-50 text-sky-700 border-sky-200',
  queued: 'bg-amber-50 text-amber-700 border-amber-200',
  // trạng thái xử lý tệp RAW / dòng processing_runs
  OK: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  ERROR: 'bg-rose-50 text-rose-700 border-rose-200',
  STALE: 'bg-amber-50 text-amber-700 border-amber-200',
  PENDING: 'bg-slate-50 text-slate-600 border-slate-200',
  // dịch vụ
  ok: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  degraded: 'bg-amber-50 text-amber-700 border-amber-200',
  down: 'bg-rose-50 text-rose-700 border-rose-200',
  unconfigured: 'bg-slate-50 text-slate-500 border-slate-200',
  // backup (co2.api.backups); `ok` và `running` đã có ở trên
  partial: 'bg-amber-50 text-amber-700 border-amber-200',
  error: 'bg-rose-50 text-rose-700 border-rose-200',
  interrupted: 'bg-rose-50 text-rose-700 border-rose-200',
  // tệp RAW
  REGISTERED: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  REJECTED: 'bg-rose-50 text-rose-700 border-rose-200',
};

const LABEL: Record<string, string> = {
  STALE: 'STALE (tham số cũ)',
  PENDING: 'PENDING (chưa xử lý)',
  degraded: 'degraded (thiếu thành phần)',
  unconfigured: 'chưa cấu hình',
  partial: 'partial (có lỗi từng phần)',
  interrupted: 'interrupted (bị dừng giữa chừng)',
};

/** Nhãn trạng thái nhỏ, màu theo ngữ nghĩa; `null` hiện "chưa lập lịch"/"—" theo `empty`. */
export const StatusBadge: React.FC<{ state: string | null; empty?: string }> = ({ state, empty = '—' }) => (
  <span
    className={`inline-block rounded border px-1.5 py-0.5 text-[10px] font-bold ${STYLE[state ?? ''] ?? 'bg-slate-50 text-slate-600 border-slate-200'}`}
  >
    {state == null ? empty : (LABEL[state] ?? state)}
  </span>
);
