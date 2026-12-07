import React from 'react';
import { Database, Layers, Radio, ShieldCheck } from 'lucide-react';
import type { ILakeOverview } from '../../../types/co2.ts';
import { useCo2Store } from '../../../store/useCo2Store.ts';

interface Props {
  overview: ILakeOverview | null;
  isLoading: boolean;
}

export const SystemKpiCards: React.FC<Props> = ({ overview, isLoading }) => {
  const currentUser = useCo2Store((state) => state.currentUser);

  const rawTotal = overview?.raw_files?.total ?? '--';
  const oco2Count = overview?.raw_files?.OCO2 ?? '--';
  const gosatCount = overview?.raw_files?.GOSAT2 ?? '--';

  const partitionsTotal = overview?.parquet_files?.total ?? '--';
  const lakeSizeMb = overview?.data_lake?.total_size_mb ?? '--';
  const totalSoundings = overview?.data_lake?.total_soundings
    ? overview.data_lake.total_soundings.toLocaleString()
    : '--';

  return (
    <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
      {/* Card 1: Raw Granules */}
      <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs relative overflow-hidden group">
        <div className="flex items-center justify-between text-xs font-semibold text-slate-500 mb-2">
          <span>Kho Vệ Tinh Gốc</span>
          <div className="p-2 rounded-xl bg-blue-50 text-blue-600">
            <Database className="h-4 w-4" />
          </div>
        </div>
        <div className="text-xl font-extrabold text-slate-900 font-mono tracking-tight">
          {isLoading ? 'Đang tải...' : `${rawTotal} files`}
        </div>
        <p className="text-[11px] text-slate-500 mt-2 flex items-center gap-1.5 font-medium">
          <span>{oco2Count} OCO-2 &bull; {gosatCount} GOSAT-2</span>
        </p>
        <div className="absolute -right-4 -bottom-4 w-20 h-20 bg-blue-500/5 rounded-full blur-xl group-hover:bg-blue-500/10 transition" />
      </div>

      {/* Card 2: Parquet Partitions */}
      <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs relative overflow-hidden group">
        <div className="flex items-center justify-between text-xs font-semibold text-slate-500 mb-2">
          <span>Parquet Data Lake</span>
          <div className="p-2 rounded-xl bg-purple-50 text-purple-600">
            <Layers className="h-4 w-4" />
          </div>
        </div>
        <div className="text-xl font-extrabold text-slate-900 font-mono tracking-tight">
          {isLoading ? 'Đang tải...' : `${partitionsTotal} partitions`}
        </div>
        <p className="text-[11px] text-slate-500 mt-2 flex items-center justify-between">
          <span>Dung lượng: <strong className="text-purple-700 font-bold">{lakeSizeMb} MB</strong></span>
          <span className="text-emerald-700 font-semibold text-[10px] bg-emerald-50 px-2 py-0.5 rounded border border-emerald-200" title="Tỉ lệ nén so với NetCDF4 gốc">
            ~12x nén
          </span>
        </p>
        <div className="absolute -right-4 -bottom-4 w-20 h-20 bg-purple-500/5 rounded-full blur-xl group-hover:bg-purple-500/10 transition" />
      </div>

      {/* Card 3: Total Soundings */}
      <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs relative overflow-hidden group">
        <div className="flex items-center justify-between text-xs font-semibold text-slate-500 mb-2">
          <span>Điểm Đo Khí CO2 (Soundings)</span>
          <div className="p-2 rounded-xl bg-emerald-50 text-emerald-600">
            <Radio className="h-4 w-4" />
          </div>
        </div>
        <div className="text-xl font-extrabold text-emerald-700 font-mono tracking-tight">
          {isLoading ? 'Đang tải...' : totalSoundings}
        </div>
        <p className="text-[11px] text-slate-500 mt-2 flex items-center gap-1 font-medium">
          <span>⚡ Sẵn sàng phân tích DuckDB OLAP</span>
        </p>
        <div className="absolute -right-4 -bottom-4 w-20 h-20 bg-emerald-500/5 rounded-full blur-xl group-hover:bg-emerald-500/10 transition" />
      </div>

      {/* Card 4: SSO Session */}
      <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs relative overflow-hidden group">
        <div className="flex items-center justify-between text-xs font-semibold text-slate-500 mb-2">
          <span>Phiên Đăng Nhập SSO</span>
          <div className="p-2 rounded-xl bg-teal-50 text-teal-600">
            <ShieldCheck className="h-4 w-4" />
          </div>
        </div>
        <div className="text-lg font-bold text-slate-900 truncate">
          {currentUser ? 'Đã Xác Thực' : 'Chưa Đăng Nhập'}
        </div>
        <p className="text-[11px] text-slate-500 mt-2 truncate font-medium">
          User: {currentUser?.username || currentUser?.email || 'GeoNode Admin'}
        </p>
        <div className="absolute -right-4 -bottom-4 w-20 h-20 bg-teal-500/5 rounded-full blur-xl group-hover:bg-teal-500/10 transition" />
      </div>
    </section>
  );
};
