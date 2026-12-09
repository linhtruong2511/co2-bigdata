import React, { useState } from 'react';
import { ChevronDown, ChevronUp, Info, Activity } from 'lucide-react';
import { getColorScaleGradientCss, XCO2_MIN, XCO2_MAX } from '../../utils/colorScale.ts';
import { SOUNDING_SUMMARY } from '../../config/sources.ts';

export interface ColorLegendProps {
  totalPoints?: number;
  className?: string;
}

export const ColorLegend: React.FC<ColorLegendProps> = ({ totalPoints, className = '' }) => {
  const [isExpanded, setIsExpanded] = useState<boolean>(true);

  return (
    <div
      className={`bg-white/95 backdrop-blur-sm border border-slate-200 shadow-sm rounded-xl transition-all duration-200 ${
        isExpanded ? 'p-3 w-80' : 'p-2 w-auto'
      } ${className}`}
    >
      {/* Header with Title & Collapse Toggle */}
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-1.5">
          <Activity className="h-4 w-4 text-emerald-600" />
          <span className="text-xs font-semibold text-slate-800">
            Nồng độ XCO₂
          </span>
          <span className="text-[10px] text-slate-500 font-mono bg-slate-100 px-1 py-0.5 rounded">
            ppm
          </span>
        </div>

        <div className="flex items-center gap-2">
          {totalPoints !== undefined && totalPoints > 0 && isExpanded && (
            <span className="text-[10px] text-slate-500">
              {totalPoints.toLocaleString('vi-VN')} điểm
            </span>
          )}
          <button
            type="button"
            onClick={() => setIsExpanded(!isExpanded)}
            title={isExpanded ? 'Thu gọn chú giải' : 'Mở rộng chú giải'}
            aria-label={isExpanded ? 'Thu gọn chú giải' : 'Mở rộng chú giải'}
            className="p-1 rounded-md text-slate-400 hover:text-slate-600 hover:bg-slate-100 transition-colors"
          >
            {isExpanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronUp className="h-3.5 w-3.5" />}
          </button>
        </div>
      </div>

      {isExpanded && (
        <div className="mt-2.5 space-y-2">
          {/* Continuous Color Gradient Bar */}
          <div className="relative">
            <div
              className="h-2.5 w-full rounded-full shadow-inner border border-slate-200/60"
              style={{ background: getColorScaleGradientCss() }}
            />
          </div>

          {/* Tick values */}
          <div className="flex justify-between text-[10px] text-slate-600 font-mono px-0.5">
            <span>{XCO2_MIN}</span>
            <span>406</span>
            <span className="font-semibold text-emerald-700">412</span>
            <span className="font-semibold text-amber-700">416</span>
            <span className="font-semibold text-orange-600">420</span>
            <span>428</span>
            <span>{XCO2_MAX}</span>
          </div>

          {/* 3 Zone Indicators */}
          <div className="grid grid-cols-3 gap-1 pt-1 border-t border-slate-100 text-[10px]">
            <div className="flex items-center gap-1 text-slate-600">
              <span className="w-2 h-2 rounded-full bg-emerald-500 shrink-0" />
              <span className="truncate">&lt; 412: Tự nhiên</span>
            </div>
            <div className="flex items-center gap-1 text-slate-600 justify-center">
              <span className="w-2 h-2 rounded-full bg-amber-500 shrink-0" />
              <span className="truncate">412–420: Nền</span>
            </div>
            <div className="flex items-center gap-1 text-slate-600 justify-end">
              <span className="w-2 h-2 rounded-full bg-red-500 shrink-0" />
              <span className="truncate">&gt; 420: Điểm nóng</span>
            </div>
          </div>

          {/* Satellite Data Note */}
          <div className="flex items-center gap-1.5 pt-1 text-[9px] text-slate-600">
            <Info className="h-3 w-3 shrink-0" />
            <span>Dữ liệu cột khô XCO₂ đo đạc từ vệ tinh {SOUNDING_SUMMARY}</span>
          </div>
        </div>
      )}
    </div>
  );
};
