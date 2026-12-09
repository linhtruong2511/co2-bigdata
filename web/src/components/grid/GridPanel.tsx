import React from 'react';
import { ChevronLeft, ChevronRight, Loader2, AlertTriangle } from 'lucide-react';
import { useCo2Store } from '../../store/useCo2Store.ts';
import { useGridStore } from '../../store/useGridStore.ts';
import { GRID_VARS, availableGridVars, formatGridTime } from '../../utils/gridColor.ts';

const SOURCE_LABELS: Record<string, string> = { oco2: 'OCO-2 (NASA)', gosat2: 'GOSAT-2 (JAXA)' };

export const GridPanel: React.FC<{ className?: string }> = ({ className = '' }) => {
  const mode = useGridStore((s) => s.mode);
  const times = useGridStore((s) => s.times);
  const source = useGridStore((s) => s.source);
  const setSource = useGridStore((s) => s.setSource);
  const satellites = useCo2Store((s) => s.metadata?.satellites);
  const selectedTime = useGridStore((s) => s.selectedTime);
  const variable = useGridStore((s) => s.variable);
  const slice = useGridStore((s) => s.slice);
  const isLoading = useGridStore((s) => s.isLoading);
  const error = useGridStore((s) => s.error);
  const selectTime = useGridStore((s) => s.selectTime);
  const stepTime = useGridStore((s) => s.stepTime);
  const setVariable = useGridStore((s) => s.setVariable);

  if (mode === 'sounding') return null;
  const list = times[`${source}/${mode}`] ?? [];
  const sourceOptions = (satellites && satellites.length > 0 ? satellites : ['OCO2']).map((s) => s.toLowerCase());
  const at = selectedTime ? list.indexOf(selectedTime) : -1;
  const totalCells = slice ? slice.n_lat * slice.n_lon : 0;
  const fill = slice && totalCells > 0 ? (slice.n_cells / totalCells) * 100 : 0;

  return (
    <div
      className={`w-80 bg-white/95 backdrop-blur-sm border border-slate-200 shadow-sm rounded-xl p-3 text-xs text-slate-800 ${className}`}
    >
      <div className="flex items-center justify-between">
        <h3 className="font-semibold">
          {mode === 'daily' ? 'Lưới ngày' : mode === 'monthly' ? 'Lưới tháng' : 'Bản đồ nội suy (tháng)'}
        </h3>
        {isLoading && <Loader2 className="h-3.5 w-3.5 text-emerald-600 animate-spin" />}
      </div>

      {/* Mỗi nguồn vệ tinh có lưới riêng (không trộn OCO-2 với GOSAT-2: khác sensor, khác phiên bản) */}
      <div className="mt-2 grid grid-cols-2 gap-1" role="group" aria-label="Nguồn lưới">
        {sourceOptions.map((s) => (
          <button
            key={s}
            type="button"
            aria-pressed={source === s}
            onClick={() => void setSource(s)}
            className={`px-2 py-1.5 rounded-lg border font-medium transition-colors ${
              source === s
                ? 'border-emerald-500 bg-emerald-50 text-emerald-800'
                : 'border-slate-200 text-slate-600 hover:bg-slate-50'
            }`}
          >
            {SOURCE_LABELS[s] ?? s.toUpperCase()}
          </button>
        ))}
      </div>

      {error && (
        <div className="mt-2 flex items-start gap-1.5 rounded-lg bg-red-50 border border-red-200 p-2 text-red-700">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
          <span>{error}</span>
        </div>
      )}

      {!error && list.length === 0 && !isLoading && (
        <p className="mt-2 rounded-lg bg-amber-50 border border-amber-200 p-2 text-amber-800">
          {mode === 'interpolated' ? (
            <>
              Chưa có bản đồ nội suy của {SOURCE_LABELS[source] ?? source}. Chạy{' '}
              <code className="font-mono">python -m co2.ml idw</code> để tạo.
            </>
          ) : (
            <>
              Chưa có lưới {mode === 'daily' ? 'ngày' : 'tháng'} của {SOURCE_LABELS[source] ?? source}. Chạy xử lý M4 (
              <code className="font-mono">dag_process_xco2</code>) để tạo lưới.
            </>
          )}
        </p>
      )}

      {list.length > 0 && (
        <>
          <div className="mt-3">
            <label htmlFor="grid-time" className="block text-[10px] uppercase tracking-wide text-slate-500">
              Thời điểm ({list.length} mốc có dữ liệu)
            </label>
            <div className="mt-1 flex items-center gap-1">
              <button
                type="button"
                aria-label="Mốc trước"
                disabled={at <= 0}
                onClick={() => void stepTime(-1)}
                className="p-1.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-100 disabled:opacity-40"
              >
                <ChevronLeft className="h-4 w-4" />
              </button>
              <select
                id="grid-time"
                value={selectedTime ?? ''}
                onChange={(e) => void selectTime(e.target.value)}
                className="flex-1 min-w-0 rounded-lg border border-slate-200 bg-white px-2 py-1.5"
              >
                {[...list].reverse().map((t) => (
                  <option key={t} value={t}>
                    {formatGridTime(mode, t)}
                  </option>
                ))}
              </select>
              <button
                type="button"
                aria-label="Mốc sau"
                disabled={at < 0 || at >= list.length - 1}
                onClick={() => void stepTime(1)}
                className="p-1.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-100 disabled:opacity-40"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>
          </div>

          <div className="mt-3">
            <span className="block text-[10px] uppercase tracking-wide text-slate-500">Biến hiển thị</span>
            <div className="mt-1 grid grid-cols-1 gap-1">
              {(slice || mode !== 'interpolated'
                ? availableGridVars(slice)
                : GRID_VARS.filter((v) => v.only === 'interpolated')
              ).map((v) => (
                <button
                  key={v.key}
                  type="button"
                  aria-pressed={variable === v.key}
                  onClick={() => setVariable(v.key)}
                  className={`text-left px-2 py-1.5 rounded-lg border transition-colors ${
                    variable === v.key
                      ? 'border-emerald-500 bg-emerald-50 text-emerald-800 font-medium'
                      : 'border-slate-200 hover:bg-slate-50 text-slate-700'
                  }`}
                >
                  {v.label}
                </button>
              ))}
            </div>
          </div>

          {slice && (
            <dl className="mt-3 pt-2 border-t border-slate-100 space-y-1 text-[11px]">
              <div className="flex justify-between">
                <dt className="text-slate-500">
                  {mode === 'interpolated' ? 'Ô có giá trị nội suy' : 'Ô có quan trắc'}
                </dt>
                <dd className="font-mono">
                  {slice.n_cells.toLocaleString('vi-VN')} / {totalCells.toLocaleString('vi-VN')} ({fill.toFixed(1)}%)
                </dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-500">Độ phân giải</dt>
                <dd className="font-mono">{slice.resolution_deg}°</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-500">{mode === 'interpolated' ? 'Nguồn / mô hình' : 'Nguồn'}</dt>
                <dd className="font-mono">
                  {(slice.source ?? '—').toUpperCase()} {slice.product_version ?? ''}
                </dd>
              </div>
            </dl>
          )}
        </>
      )}
    </div>
  );
};
