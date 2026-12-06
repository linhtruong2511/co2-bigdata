import React, { useState } from 'react';
import {
  BarChart3,
  ChevronRight,
  ChevronLeft,
  RotateCcw,
  Activity,
  Layers,
  Calendar,
} from 'lucide-react';
import { useCo2Store } from '../../store/useCo2Store.ts';
import { KpiCards } from './KpiCards.tsx';
import { TimeSeriesChart } from './TimeSeriesChart.tsx';
import { HistogramChart } from './HistogramChart.tsx';

export interface AnalyticsPanelProps {
  className?: string;
  defaultCollapsed?: boolean;
}

export const AnalyticsPanel: React.FC<AnalyticsPanelProps> = ({
  className = '',
  defaultCollapsed = false,
}) => {
  const [isCollapsed, setIsCollapsed] = useState<boolean>(defaultCollapsed);

  // Store state
  const stats = useCo2Store((state) => state.stats);
  const timeseries = useCo2Store((state) => state.timeseries);
  const histogram = useCo2Store((state) => state.histogram);
  const isLoading = useCo2Store((state) => state.isLoading);
  const filters = useCo2Store((state) => state.filters);
  const refreshAll = useCo2Store((state) => state.refreshAll);

  // Chuỗi tóm tắt bộ lọc hiện tại cho header badge
  const activeSatsLabel =
    filters.satellites && filters.satellites.length > 0
      ? filters.satellites.join(', ')
      : 'Tất cả vệ tinh';
  const activeTimeLabel =
    filters.month === 'all'
      ? `Năm ${filters.year}`
      : `T${filters.month}/${filters.year}`;

  // Khi đang thu gọn (Collapsed state)
  if (isCollapsed) {
    return (
      <div className={`select-none ${className}`}>
        <button
          type="button"
          onClick={() => setIsCollapsed(false)}
          className="group flex items-center gap-2.5 px-3.5 py-2.5 bg-white/95 backdrop-blur-sm border border-slate-200/90 shadow-md hover:shadow-lg rounded-xl text-slate-700 hover:text-slate-900 transition-all hover:border-slate-300"
          title="Mở bảng phân tích thống kê nồng độ CO2"
          aria-label="Mở bảng phân tích"
        >
          <div className="p-1 rounded-lg bg-emerald-50 text-emerald-600 group-hover:bg-emerald-100 transition-colors">
            <BarChart3 className="h-4 w-4" />
          </div>
          <div className="flex flex-col text-left">
            <span className="text-xs font-semibold text-slate-800 leading-tight">
              Phân tích CO₂
            </span>
            {stats && stats.mean_xco2 > 0 ? (
              <span className="text-[10px] text-emerald-700 font-mono font-medium">
                TB: {stats.mean_xco2.toFixed(1)} ppm
              </span>
            ) : (
              <span className="text-[10px] text-slate-400">Xem biểu đồ & KPI</span>
            )}
          </div>
          <ChevronLeft className="h-4 w-4 text-slate-400 group-hover:text-slate-600 transition-transform group-hover:-translate-x-0.5 ml-1" />
        </button>
      </div>
    );
  }

  // Khi mở rộng (Expanded state)
  return (
    <aside
      className={`w-96 sm:w-[420px] h-80 bg-white/95 backdrop-blur-sm border border-slate-200 shadow-md rounded-2xl p-4 text-slate-800 flex flex-col select-none transition-all ${className}`}
      aria-label="Bảng phân tích nồng độ CO2"
    >
      {/* Header */}
      <div className="flex items-center justify-between pb-3 border-b border-slate-200/80">
        <div className="flex items-center gap-2">
          <div className="p-1.5 rounded-lg bg-emerald-50 text-emerald-600 border border-emerald-100">
            <BarChart3 className="h-4 w-4" />
          </div>
          <div>
            <h3 className="text-sm font-bold text-slate-900 tracking-tight leading-none">
              Phân Tích Nồng Độ CO2
            </h3>
            <div className="flex items-center gap-1.5 mt-1 text-[10px] text-slate-500">
              <span className="px-1.5 py-0.2 bg-slate-100 text-slate-600 rounded font-medium border border-slate-200/60">
                {activeSatsLabel}
              </span>
              <span>•</span>
              <span className="font-mono text-slate-600">{activeTimeLabel}</span>
              {filters.quality_flag === 0 && (
                <>
                  <span>•</span>
                  <span className="text-emerald-700 font-medium">QF=0</span>
                </>
              )}
            </div>
          </div>
        </div>

        {/* Nút hành động góc phải header: Làm mới và Thu gọn */}
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => refreshAll()}
            disabled={isLoading}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors disabled:opacity-50"
            title="Làm mới số liệu phân tích"
            aria-label="Làm mới số liệu"
          >
            <RotateCcw className={`h-4 w-4 ${isLoading ? 'animate-spin text-emerald-600' : ''}`} />
          </button>
          <button
            type="button"
            onClick={() => setIsCollapsed(true)}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors"
            title="Thu gọn bảng phân tích để mở rộng bản đồ"
            aria-label="Thu gọn bảng phân tích"
          >
            <ChevronRight className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Scrollable Content Container */}
      <div className="flex-1 max-h-[calc(100vh-140px)] overflow-y-auto space-y-4 pr-1 mt-3 scrollbar-thin scrollbar-thumb-slate-200 hover:scrollbar-thumb-slate-300">
        {/* Section 1: Thẻ tóm tắt chỉ số KPI (2x2 grid) */}
        <div>
          <div className="flex items-center justify-between mb-2">
            <span className="text-[11px] font-semibold text-slate-700 uppercase tracking-wider flex items-center gap-1.5">
              <Activity className="h-3.5 w-3.5 text-slate-500" />
              <span>Chỉ số tổng hợp</span>
            </span>
            {stats && (
              <span className="text-[10px] text-slate-400">
                DuckDB Vectorized OLAP
              </span>
            )}
          </div>
          <KpiCards stats={stats} isLoading={isLoading} />
        </div>

        {/* Divider */}
        <div className="h-px bg-slate-200/80" />

        {/* Section 2: Biểu đồ chuỗi thời gian TimeSeries */}
        <div>
          <div className="flex items-center justify-between mb-1.5">
            <div className="flex items-center gap-1.5">
              <Calendar className="h-3.5 w-3.5 text-slate-500" />
              <span className="text-[11px] font-semibold text-slate-700 uppercase tracking-wider">
                Xu hướng chuỗi thời gian
              </span>
            </div>
            <span className="text-[10px] text-slate-400">
              {timeseries.length > 0 ? `${timeseries.length} mốc đo` : ''}
            </span>
          </div>
          <div className="text-[10px] text-slate-500 mb-2">
            So sánh nồng độ trung bình tháng giữa OCO-2 (NASA) và GOSAT-2 (JAXA)
          </div>
          <div className="bg-slate-50/50 border border-slate-200/70 rounded-xl p-2.5">
            <TimeSeriesChart timeseries={timeseries} isLoading={isLoading} />
          </div>
        </div>

        {/* Divider */}
        <div className="h-px bg-slate-200/80" />

        {/* Section 3: Biểu đồ phân bố tần suất Histogram */}
        <div>
          <div className="flex items-center justify-between mb-1.5">
            <div className="flex items-center gap-1.5">
              <Layers className="h-3.5 w-3.5 text-slate-500" />
              <span className="text-[11px] font-semibold text-slate-700 uppercase tracking-wider">
                Phân bố tần suất nồng độ
              </span>
            </div>
            {stats && stats.mean_xco2 > 0 && (
              <span className="text-[10px] font-mono text-slate-500">
                TB: {stats.mean_xco2.toFixed(1)} ppm
              </span>
            )}
          </div>
          <div className="text-[10px] text-slate-500 mb-2">
            Mật độ phân bổ các điểm quét theo từng khoảng nồng độ XCO₂
          </div>
          <div className="bg-slate-50/50 border border-slate-200/70 rounded-xl p-2.5">
            <HistogramChart
              histogram={histogram}
              stats={stats}
              isLoading={isLoading}
            />
          </div>
        </div>
      </div>
    </aside>
  );
};
