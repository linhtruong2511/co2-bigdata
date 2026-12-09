import React, { useMemo } from 'react';
import ReactECharts from 'echarts-for-react';
import type { EChartsOption } from 'echarts-for-react';
import { Loader2, MousePointerClick, X } from 'lucide-react';
import { useGridStore } from '../../store/useGridStore.ts';
import { formatGridTime, gridVarSpec } from '../../utils/gridColor.ts';

/** Chuỗi thời gian của ô đang chọn (bấm một ô trên bản đồ). */
export const GridCellPanel: React.FC<{ className?: string }> = ({ className = '' }) => {
  const mode = useGridStore((s) => s.mode);
  const variable = useGridStore((s) => s.variable);
  const selectedCell = useGridStore((s) => s.selectedCell);
  const series = useGridStore((s) => s.series);
  const isLoading = useGridStore((s) => s.isSeriesLoading);
  const error = useGridStore((s) => s.seriesError);
  const selectCell = useGridStore((s) => s.selectCell);

  const spec = gridVarSpec(variable);
  const values = series?.series[variable];

  const option = useMemo<EChartsOption | null>(() => {
    if (mode === 'sounding' || !series || !values || series.time.length === 0) return null;
    const kind = series.kind;
    // XCO₂ dao động vài ppm quanh ~420: để ECharts tự co (scale) thì một điểm đơn lẻ cho trục 200–700,
    // nên tự tính khoảng, chừa lề ít nhất 1 ppm.
    const finite = values.filter((v): v is number => v !== null && Number.isFinite(v));
    let yRange: { min?: number; max?: number } = {};
    if (spec.key === 'xco2_mean' && finite.length > 0) {
      const lo = Math.min(...finite);
      const hi = Math.max(...finite);
      const pad = Math.max(1, (hi - lo) * 0.2);
      yRange = { min: Math.floor(lo - pad), max: Math.ceil(hi + pad) };
    }
    return {
      grid: { left: 44, right: 12, top: 16, bottom: 30 },
      tooltip: { trigger: 'axis' },
      xAxis: {
        type: 'category',
        data: series.time.map((t) => formatGridTime(kind, t)),
        axisLabel: { fontSize: 10 },
      },
      yAxis: { type: 'value', ...yRange, axisLabel: { fontSize: 10 } },
      series: [
        {
          name: spec.label,
          type: 'line',
          data: values,
          connectNulls: false,
          symbolSize: 7,
          itemStyle: { color: '#059669' },
          lineStyle: { width: 2 },
        },
      ],
    };
  }, [mode, series, values, spec]);

  // Bản đồ nội suy không có chuỗi theo ô (mỗi tháng nội suy độc lập)
  if (mode === 'sounding' || mode === 'interpolated') return null;

  return (
    <div
      className={`w-96 bg-white/95 backdrop-blur-sm border border-slate-200 shadow-sm rounded-xl p-3 text-xs text-slate-800 ${className}`}
    >
      <div className="flex items-center justify-between">
        <h3 className="font-semibold">Chuỗi thời gian tại ô</h3>
        {selectedCell && (
          <button
            type="button"
            aria-label="Bỏ chọn ô"
            onClick={() => void selectCell(null)}
            className="p-1 rounded-md text-slate-400 hover:text-slate-600 hover:bg-slate-100"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {!selectedCell && (
        <p className="mt-3 flex items-center gap-2 text-slate-500">
          <MousePointerClick className="h-4 w-4 shrink-0" />
          Bấm vào một ô có màu trên bản đồ để xem giá trị của ô đó qua các{' '}
          {mode === 'daily' ? 'ngày' : 'tháng'}.
        </p>
      )}

      {selectedCell && isLoading && (
        <div className="mt-3 flex items-center gap-2 text-slate-500">
          <Loader2 className="h-4 w-4 animate-spin text-emerald-600" /> Đang tải chuỗi…
        </div>
      )}

      {selectedCell && error && <p className="mt-3 text-red-700">{error}</p>}

      {series && (
        <>
          <p className="mt-2 font-mono text-[11px] text-slate-500">
            Ô tâm {series.lat.toFixed(2)}°N, {series.lon.toFixed(2)}°E · {series.n_points}/{series.n_scanned}{' '}
            mốc có quan trắc
          </p>
          {option ? (
            <>
              <p className="mt-1 text-[11px] text-slate-600">
                {spec.label}
                {spec.unit ? ` (${spec.unit})` : ''}
              </p>
              <ReactECharts option={option} style={{ height: 180 }} notMerge />
            </>
          ) : (
            <p className="mt-2 text-slate-500">Ô này chưa có quan trắc ở mốc nào.</p>
          )}
        </>
      )}
    </div>
  );
};
