import React from 'react';
import { getXco2Category, getColorHex } from '../../utils/colorScale.ts';
import { Clock, MapPin, Satellite, Hash, CheckCircle2 } from 'lucide-react';
import { sourceLabel } from '../../config/sources.ts';

export interface SoundingHoverInfo {
  x: number;
  y: number;
  object?: (number | string)[]; // [latitude, longitude, xco2, sounding_id, time, satellite]
}

export interface SoundingTooltipProps {
  info: SoundingHoverInfo | null;
}

export const SoundingTooltip: React.FC<SoundingTooltipProps> = ({ info }) => {
  if (!info || !info.object) {
    return null;
  }

  const [rawLat, rawLon, rawXco2, rawId, rawTime, rawSat] = info.object;
  const lat = Number(rawLat);
  const lon = Number(rawLon);
  const xco2 = Number(rawXco2);
  const id = String(rawId ?? '');
  const timeStr = String(rawTime ?? '');
  const satellite = String(rawSat ?? 'OCO2');

  const category = getXco2Category(xco2);
  const hexColor = getColorHex(xco2);

  // Giới hạn vị trí tooltip không bị tràn ra ngoài màn hình
  const tooltipWidth = 240;
  const tooltipHeight = 180;
  const margin = 16;

  const left =
    typeof window !== 'undefined' && info.x + tooltipWidth + margin > window.innerWidth
      ? Math.max(margin, info.x - tooltipWidth - 10)
      : info.x + margin;

  const top =
    typeof window !== 'undefined' && info.y + tooltipHeight + margin > window.innerHeight
      ? Math.max(margin, info.y - tooltipHeight - 10)
      : info.y + margin;

  const formattedLat = isNaN(lat)
    ? 'N/A'
    : `${Math.abs(lat).toFixed(4)}° ${lat >= 0 ? 'B (N)' : 'N (S)'}`;
  const formattedLon = isNaN(lon)
    ? 'N/A'
    : `${Math.abs(lon).toFixed(4)}° ${lon >= 0 ? 'Đ (E)' : 'T (W)'}`;

  return (
    <div
      style={{ left: `${left}px`, top: `${top}px` }}
      className="pointer-events-none fixed z-50 bg-white/95 border border-slate-200 shadow-lg rounded-xl p-3 text-xs text-slate-800 w-60 backdrop-blur-sm transition-all duration-75 animate-in fade-in"
    >
      {/* Header with XCO2 Value & Category */}
      <div className="flex items-center justify-between pb-2 border-b border-slate-100">
        <div className="flex items-center gap-1.5">
          <span
            className="w-3 h-3 rounded-full shrink-0 shadow-xs border border-white"
            style={{ backgroundColor: hexColor }}
          />
          <span className="font-bold text-sm text-slate-900 tracking-tight">
            {isNaN(xco2) ? 'N/A' : xco2.toFixed(2)}
          </span>
          <span className="text-[10px] font-semibold text-slate-500 uppercase">ppm</span>
        </div>
        <span
          className={`px-1.5 py-0.5 rounded text-[10px] font-medium border ${category.badgeClass}`}
        >
          {category.title}
        </span>
      </div>

      {/* Detail Fields */}
      <div className="mt-2 space-y-1.5 text-[11px]">
        {/* Coordinates */}
        <div className="flex items-center gap-1.5 text-slate-600">
          <MapPin className="h-3.5 w-3.5 text-slate-400 shrink-0" />
          <span className="font-mono text-[10px]">
            {formattedLat}, {formattedLon}
          </span>
        </div>

        {/* Timestamp */}
        <div className="flex items-center gap-1.5 text-slate-600">
          <Clock className="h-3.5 w-3.5 text-slate-400 shrink-0" />
          <span className="truncate">{timeStr || 'Chưa có mốc thời gian'}</span>
        </div>

        {/* Satellite Name */}
        <div className="flex items-center justify-between pt-1 border-t border-slate-100">
          <div className="flex items-center gap-1.5 text-slate-600">
            <Satellite className="h-3.5 w-3.5 text-slate-400 shrink-0" />
            <span className="font-semibold text-slate-700">{sourceLabel(satellite)}</span>
          </div>
          <div className="flex items-center gap-1 text-[10px] text-emerald-600 font-medium">
            <CheckCircle2 className="h-3 w-3" />
            <span>Tốt (0)</span>
          </div>
        </div>

        {/* Sounding ID */}
        {id && (
          <div className="flex items-center gap-1 text-[10px] text-slate-600 font-mono truncate">
            <Hash className="h-3 w-3 text-slate-400 shrink-0" />
            <span className="truncate">ID: {id}</span>
          </div>
        )}
      </div>
    </div>
  );
};
