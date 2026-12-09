import React from 'react';
import type { GridMode, GridVar, IGridCell } from '../../types/grid.ts';
import { formatGridValue, gridVarSpec } from '../../utils/gridColor.ts';

export interface GridHoverInfo {
  x: number;
  y: number;
  cell?: IGridCell;
}

const ROWS: GridVar[] = [
  'xco2_mean',
  'xco2_std',
  'n_obs',
  'xco2_unc_mean',
  'n_days',
  'xco2_interp',
  'xco2_interp_unc',
];

export const GridTooltip: React.FC<{ info: GridHoverInfo | null; kind: GridMode }> = ({
  info,
  kind,
}) => {
  if (!info?.cell) return null;
  const { cell } = info;
  const width = 232;
  const height = 170;
  const margin = 16;
  const left =
    info.x + width + margin > window.innerWidth ? Math.max(margin, info.x - width - 10) : info.x + margin;
  const top =
    info.y + height + margin > window.innerHeight ? Math.max(margin, info.y - height - 10) : info.y + margin;

  return (
    <div
      style={{ left: `${left}px`, top: `${top}px`, width }}
      className="pointer-events-none fixed z-50 bg-white/95 border border-slate-200 shadow-lg rounded-xl p-3 text-xs text-slate-800 backdrop-blur-sm"
    >
      <div className="pb-2 border-b border-slate-100 font-mono text-[11px] text-slate-500">
        Ô tâm {cell.lat.toFixed(2)}°N, {cell.lon.toFixed(2)}°E
      </div>
      <dl className="mt-2 space-y-1">
        {ROWS.filter((k) => k in cell.values && (k !== 'n_days' || kind === 'monthly')).map((k) => (
          <div key={k} className="flex justify-between gap-3">
            <dt className="text-slate-500">{gridVarSpec(k).label}</dt>
            <dd className="font-mono font-medium">{formatGridValue(k, cell.values[k])}</dd>
          </div>
        ))}
      </dl>
      {kind !== 'interpolated' && (
        <p className="mt-2 text-[10px] text-slate-400">Bấm vào ô để xem chuỗi theo thời gian</p>
      )}
    </div>
  );
};
