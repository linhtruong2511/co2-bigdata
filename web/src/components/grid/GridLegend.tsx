import React from 'react';
import { Info } from 'lucide-react';
import type { GridVar, IGridSlice } from '../../types/grid.ts';
import { gridDomain, gridGradientCss, gridVarSpec } from '../../utils/gridColor.ts';

export const GridLegend: React.FC<{
  variable: GridVar;
  slice: IGridSlice | null;
  className?: string;
}> = ({ variable, slice, className = '' }) => {
  const spec = gridVarSpec(variable);
  const [lo, hi] = gridDomain(variable, slice);
  const fmt = (v: number) => v.toLocaleString('vi-VN', { maximumFractionDigits: spec.digits });

  return (
    <div
      className={`bg-white/95 backdrop-blur-sm border border-slate-200 shadow-sm rounded-xl p-3 w-80 ${className}`}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold text-slate-800">{spec.label}</span>
        {spec.unit && (
          <span className="text-[10px] text-slate-500 font-mono bg-slate-100 px-1 py-0.5 rounded">
            {spec.unit}
          </span>
        )}
      </div>
      <div
        className="mt-2.5 h-2.5 w-full rounded-full shadow-inner border border-slate-200/60"
        style={{ background: gridGradientCss(variable) }}
      />
      <div className="mt-1 flex justify-between text-[10px] text-slate-600 font-mono px-0.5">
        <span>{fmt(lo)}</span>
        <span>{spec.scale === 'log' ? 'thang log' : spec.fixedXco2 ? 'thang cố định' : 'theo dữ liệu'}</span>
        <span>{fmt(hi)}</span>
      </div>
      <div className="mt-2 pt-2 border-t border-slate-100 flex items-start gap-1.5 text-[10px] text-slate-600">
        <Info className="h-3 w-3 shrink-0 mt-0.5" />
        <span>
          {variable === 'xco2_interp' || variable === 'xco2_interp_unc'
            ? 'Bản đồ nội suy IDW từ lưới tháng. Ô không tô = cách ô quan trắc gần nhất quá 300 km (không ngoại suy). Độ bất định gồm phân tán láng giềng, sai số đo và khoảng cách tới dữ liệu.'
            : 'Chỉ các ô có quan trắc được tô màu. Ô trống = vệ tinh không đo được (quỹ đạo, mây), chưa được nội suy.'}
        </span>
      </div>
    </div>
  );
};
