import React from 'react';
import { Loader2 } from 'lucide-react';
import type { JobStatus } from '../../../types/processing.ts';

export const inputCls =
  'w-full bg-slate-50 border border-slate-200 rounded-lg px-2.5 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-emerald-500 disabled:opacity-60';

export const Card: React.FC<{
  title?: React.ReactNode;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}> = ({ title, subtitle, actions, children, className = '' }) => (
  <section className={`bg-white rounded-2xl border border-slate-200 shadow-xs ${className}`}>
    {(title || actions) && (
      <header className="flex items-start justify-between gap-3 px-5 pt-4 pb-3 border-b border-slate-100">
        <div>
          {title && <h3 className="text-sm font-bold text-slate-900">{title}</h3>}
          {subtitle && <p className="text-[11px] text-slate-500 mt-0.5 leading-relaxed">{subtitle}</p>}
        </div>
        {actions && <div className="flex items-center gap-2 shrink-0">{actions}</div>}
      </header>
    )}
    <div className="p-5">{children}</div>
  </section>
);

export const Field: React.FC<{ label: string; hint?: string; children: React.ReactNode; className?: string }> = ({
  label,
  hint,
  children,
  className = '',
}) => (
  <label className={`block ${className}`}>
    <span className="block text-[11px] font-bold text-slate-600 uppercase tracking-wide mb-1">{label}</span>
    {children}
    {hint && <span className="block text-[10.5px] text-slate-400 mt-1 leading-snug">{hint}</span>}
  </label>
);

export const Button: React.FC<
  React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: 'primary' | 'ghost' | 'danger'; loading?: boolean }
> = ({ variant = 'primary', loading = false, children, className = '', disabled, ...rest }) => {
  const base =
    'inline-flex items-center justify-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed';
  const styles = {
    primary: 'bg-emerald-600 hover:bg-emerald-700 text-white',
    ghost: 'bg-white hover:bg-slate-50 text-slate-700 border border-slate-200',
    danger: 'bg-white hover:bg-rose-50 text-rose-600 border border-rose-200',
  }[variant];
  return (
    <button type="button" className={`${base} ${styles} ${className}`} disabled={disabled || loading} {...rest}>
      {loading && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
      {children}
    </button>
  );
};

export const Checkbox: React.FC<{
  checked: boolean;
  onChange: (v: boolean) => void;
  label: React.ReactNode;
  disabled?: boolean;
  title?: string;
}> = ({ checked, onChange, label, disabled, title }) => (
  <label
    title={title}
    className={`inline-flex items-center gap-1.5 text-xs ${disabled ? 'text-slate-400' : 'text-slate-700'} cursor-pointer`}
  >
    <input
      type="checkbox"
      className="accent-emerald-600"
      checked={checked}
      disabled={disabled}
      onChange={(e) => onChange(e.target.checked)}
    />
    <span>{label}</span>
  </label>
);

const STATUS_STYLE: Record<JobStatus, string> = {
  queued: 'bg-slate-100 text-slate-600 border-slate-200',
  running: 'bg-sky-50 text-sky-700 border-sky-200',
  completed: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  failed: 'bg-rose-50 text-rose-700 border-rose-200',
  cancelled: 'bg-amber-50 text-amber-700 border-amber-200',
};
const STATUS_LABEL: Record<JobStatus, string> = {
  queued: 'Đang chờ',
  running: 'Đang chạy',
  completed: 'Hoàn tất',
  failed: 'Lỗi',
  cancelled: 'Đã huỷ',
};

export const StatusBadge: React.FC<{ status: JobStatus }> = ({ status }) => (
  <span className={`px-2 py-0.5 rounded-full text-[10.5px] font-bold border ${STATUS_STYLE[status]}`}>
    {STATUS_LABEL[status]}
  </span>
);

export const ProgressBar: React.FC<{ value: number }> = ({ value }) => (
  <div className="h-1.5 w-full rounded-full bg-slate-100 overflow-hidden">
    <div className="h-full bg-emerald-500 transition-all" style={{ width: `${Math.max(2, Math.min(100, value))}%` }} />
  </div>
);

export function formatBytes(n?: number): string {
  if (n === undefined || n === null) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1073741824) return `${(n / 1048576).toFixed(1)} MB`;
  return `${(n / 1073741824).toFixed(2)} GB`;
}

export function formatTime(iso?: string): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString('vi-VN', { hour12: false });
}

function fmtCell(v: any): string {
  if (v === null || v === undefined) return '–';
  if (typeof v === 'number') {
    if (!Number.isFinite(v)) return '–';
    if (Number.isInteger(v)) return String(v);
    return String(Number(v.toFixed(Math.abs(v) >= 100 ? 1 : 3)));
  }
  if (typeof v === 'boolean') return v ? '✓' : '';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

/** Bảng đơn giản cho danh sách bản ghi; tô đậm giá trị nhỏ nhất mỗi dòng nếu highlightMinRow. */
export const DataTable: React.FC<{
  rows: Record<string, any>[];
  columns?: string[];
  highlightMinRow?: boolean;
  maxHeight?: number;
}> = ({ rows, columns, highlightMinRow = false, maxHeight = 420 }) => {
  if (!rows || rows.length === 0) return <p className="text-xs text-slate-400">Không có dữ liệu.</p>;
  const cols = columns ?? Object.keys(rows[0]);
  return (
    <div className="overflow-auto border border-slate-200 rounded-xl" style={{ maxHeight }}>
      <table className="min-w-full text-[11.5px]">
        <thead className="bg-slate-50 sticky top-0">
          <tr>
            {cols.map((c) => (
              <th key={c} className="px-2.5 py-2 text-left font-bold text-slate-600 whitespace-nowrap border-b border-slate-200">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            let minKey: string | null = null;
            if (highlightMinRow) {
              let best = Infinity;
              cols.slice(1).forEach((c) => {
                const v = r[c];
                if (typeof v === 'number' && Number.isFinite(v) && v < best) {
                  best = v;
                  minKey = c;
                }
              });
            }
            return (
              <tr key={i} className="odd:bg-white even:bg-slate-50/60">
                {cols.map((c) => (
                  <td
                    key={c}
                    className={`px-2.5 py-1.5 whitespace-nowrap border-b border-slate-100 ${
                      c === minKey ? 'font-bold text-emerald-700' : 'text-slate-700'
                    }`}
                  >
                    {fmtCell(r[c])}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};

export const Notice: React.FC<{ tone?: 'info' | 'warn' | 'error'; children: React.ReactNode }> = ({
  tone = 'info',
  children,
}) => {
  const s = {
    info: 'bg-sky-50 border-sky-200 text-sky-800',
    warn: 'bg-amber-50 border-amber-200 text-amber-800',
    error: 'bg-rose-50 border-rose-200 text-rose-700',
  }[tone];
  return <div className={`rounded-xl border px-3.5 py-2.5 text-xs leading-relaxed ${s}`}>{children}</div>;
};
