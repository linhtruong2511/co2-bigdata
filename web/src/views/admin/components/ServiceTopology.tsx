import React from 'react';
import { Network } from 'lucide-react';
import type { IServiceStatus } from '../../../types/admin.ts';
import { StatusBadge } from './StatusBadge.tsx';

const TITLE: Record<string, string> = {
  postgres: 'PostgreSQL + PostGIS',
  s3: 'Object storage (S3)',
  airflow: 'Airflow',
  dask: 'Dask scheduler',
};

const DOT: Record<string, string> = {
  ok: 'bg-emerald-500',
  degraded: 'bg-amber-500',
  down: 'bg-rose-500',
  unconfigured: 'bg-slate-300',
};

/** Trạng thái các dịch vụ nền tảng (U2.13/U2.15), từ `/admin/services`. */
export const ServiceTopology: React.FC<{ services: IServiceStatus[] | null; error: string | null }> = ({ services, error }) => (
  <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-xs">
    <div className="flex items-center gap-2.5 pb-4 border-b border-slate-100">
      <div className="w-8 h-8 rounded-lg bg-emerald-50 text-emerald-600 flex items-center justify-center border border-emerald-100">
        <Network className="h-4 w-4" />
      </div>
      <div>
        <h2 className="text-sm font-bold text-slate-900 uppercase tracking-wider">Trạng Thái Dịch Vụ</h2>
        <p className="text-[11px] text-slate-500">Hỏi trực tiếp từng dịch vụ, timeout riêng</p>
      </div>
    </div>

    {error && <p role="alert" className="mt-4 text-xs text-rose-700">{error}</p>}
    <div className="mt-4 space-y-2.5">
      {(services ?? []).map((s) => (
        <div key={s.name} className="p-3 rounded-xl bg-slate-50 border border-slate-200/80">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <span className={`w-2.5 h-2.5 rounded-full ${DOT[s.status] ?? 'bg-slate-300'}`} />
              <span className="text-xs font-semibold text-slate-800">{TITLE[s.name] ?? s.name}</span>
            </div>
            <div className="flex items-center gap-2">
              {s.latency_ms != null && <span className="text-[10px] font-mono text-slate-400">{s.latency_ms} ms</span>}
              <StatusBadge state={s.status} />
            </div>
          </div>
          {s.detail && <p className="mt-1 ml-5 text-[11px] text-slate-500">{s.detail}</p>}
        </div>
      ))}
      {!services && !error && <p className="text-xs text-slate-400">Đang tải...</p>}
    </div>
  </div>
);
