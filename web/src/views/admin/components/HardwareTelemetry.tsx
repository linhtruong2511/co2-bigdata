import React from 'react';
import { Server, Cpu, MemoryStick, HardDrive } from 'lucide-react';
import type { ISystemMetrics } from '../../../types/co2.ts';

interface Props {
  metrics: ISystemMetrics | null;
  isLoading: boolean;
}

export const HardwareTelemetry: React.FC<Props> = ({ metrics, isLoading }) => {
  const cpuPct = metrics?.cpu?.percent ?? 0;
  const logicalCores = metrics?.cpu?.cores_logical ?? '--';
  const physicalCores = metrics?.cpu?.cores_physical ?? '--';

  const ramPct = metrics?.memory?.percent ?? 0;
  const ramUsed = metrics?.memory?.used_gb ?? '--';
  const ramTotal = metrics?.memory?.total_gb ?? '--';

  const diskPct = metrics?.disk?.percent ?? 0;
  const diskFree = metrics?.disk?.free_gb ?? '--';
  const diskTotal = metrics?.disk?.total_gb ?? '--';

  const hostOs = metrics?.host ? `${metrics.host.os} ${metrics.host.release.split('-')[0]}` : '--';
  const hostArch = metrics?.host?.architecture ?? '--';
  const pythonVer = metrics?.host?.python_version ? `Python ${metrics.host.python_version}` : '--';
  const duckdbVer = metrics?.engine?.duckdb_version ? `DuckDB ${metrics.engine.duckdb_version}` : '--';

  const formatUptime = (seconds?: number) => {
    if (!seconds) return '--';
    const hrs = Math.floor(seconds / 3600);
    const mins = Math.floor((seconds % 3600) / 60);
    return `Uptime: ${hrs}h ${mins}m`;
  };

  return (
    <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-xs">
      <div className="flex items-center justify-between pb-4 border-b border-slate-100">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-blue-50 text-blue-600 flex items-center justify-center text-sm border border-blue-100">
            <Server className="h-4 w-4" />
          </div>
          <div>
            <h2 className="text-sm font-bold text-slate-900 uppercase tracking-wider">
              Cấu Hình Máy Host & Phần Cứng
            </h2>
            <p className="text-[11px] text-slate-500">
              Thông số vi xử lý, bộ nhớ và ổ đĩa được phân bổ cho Container
            </p>
          </div>
        </div>
        <span className="text-[11px] font-mono text-slate-600 bg-slate-50 px-2.5 py-1 rounded-md border border-slate-200 font-medium">
          {isLoading ? 'Đang đọc...' : formatUptime(metrics?.uptime_seconds)}
        </span>
      </div>

      {/* 3 Gauges / Percentage Bars */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mt-6">
        {/* CPU Monitor */}
        <div className="p-4 rounded-xl bg-slate-50 border border-slate-200/80">
          <div className="flex items-center justify-between mb-2">
            <span className="text-xs font-semibold text-slate-700 flex items-center gap-1.5">
              <Cpu className="h-4 w-4 text-amber-500" /> CPU Usage
            </span>
            <span className="text-xs font-mono font-bold text-amber-600">{cpuPct}%</span>
          </div>
          <div className="w-full bg-slate-200 h-2 rounded-full overflow-hidden mb-3">
            <div
              className="h-full bg-gradient-to-r from-amber-500 to-amber-300 rounded-full transition-all duration-500"
              style={{ width: `${Math.min(100, Math.max(0, cpuPct))}%` }}
            />
          </div>
          <div className="text-[11px] text-slate-500 space-y-0.5 font-mono">
            <div>Nhân Logic: <strong className="text-slate-800">{logicalCores}</strong> cores</div>
            <div>Nhân Vật Lý: <strong className="text-slate-800">{physicalCores}</strong> cores</div>
          </div>
        </div>

        {/* RAM Monitor */}
        <div className="p-4 rounded-xl bg-slate-50 border border-slate-200/80">
          <div className="flex items-center justify-between mb-2">
            <span className="text-xs font-semibold text-slate-700 flex items-center gap-1.5">
              <MemoryStick className="h-4 w-4 text-emerald-500" /> RAM Usage
            </span>
            <span className="text-xs font-mono font-bold text-emerald-600">{ramPct}%</span>
          </div>
          <div className="w-full bg-slate-200 h-2 rounded-full overflow-hidden mb-3">
            <div
              className="h-full bg-gradient-to-r from-emerald-500 to-teal-300 rounded-full transition-all duration-500"
              style={{ width: `${Math.min(100, Math.max(0, ramPct))}%` }}
            />
          </div>
          <div className="text-[11px] text-slate-500 space-y-0.5 font-mono">
            <div>Đã Dùng: <strong className="text-slate-800">{ramUsed} GB</strong></div>
            <div>Tổng RAM: <strong className="text-slate-800">{ramTotal} GB</strong></div>
          </div>
        </div>

        {/* Disk Storage Monitor */}
        <div className="p-4 rounded-xl bg-slate-50 border border-slate-200/80">
          <div className="flex items-center justify-between mb-2">
            <span className="text-xs font-semibold text-slate-700 flex items-center gap-1.5">
              <HardDrive className="h-4 w-4 text-blue-500" /> Ổ Đĩa (/data)
            </span>
            <span className="text-xs font-mono font-bold text-blue-600">{diskPct}%</span>
          </div>
          <div className="w-full bg-slate-200 h-2 rounded-full overflow-hidden mb-3">
            <div
              className="h-full bg-gradient-to-r from-blue-500 to-cyan-300 rounded-full transition-all duration-500"
              style={{ width: `${Math.min(100, Math.max(0, diskPct))}%` }}
            />
          </div>
          <div className="text-[11px] text-slate-500 space-y-0.5 font-mono">
            <div>Còn Trống: <strong className="text-slate-800">{diskFree} GB</strong></div>
            <div>Tổng Ổ Đĩa: <strong className="text-slate-800">{diskTotal} GB</strong></div>
          </div>
        </div>
      </div>

      {/* Host Details Footer */}
      <div className="mt-4 pt-4 border-t border-slate-100 grid grid-cols-2 sm:grid-cols-4 gap-3 text-[11px] text-slate-500">
        <div>
          <span className="text-slate-400 block font-medium">Hệ Điều Hành:</span>
          <span className="font-semibold text-slate-800">{hostOs}</span>
        </div>
        <div>
          <span className="text-slate-400 block font-medium">Architecture:</span>
          <span className="font-semibold text-slate-800">{hostArch}</span>
        </div>
        <div>
          <span className="text-slate-400 block font-medium">Python Runtime:</span>
          <span className="font-semibold text-slate-800">{pythonVer}</span>
        </div>
        <div>
          <span className="text-slate-400 block font-medium">DuckDB Engine:</span>
          <span className="font-semibold text-emerald-700 font-mono">{duckdbVer}</span>
        </div>
      </div>
    </div>
  );
};
