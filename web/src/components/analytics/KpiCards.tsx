import React from 'react';
import {
  Gauge,
  TrendingUp,
  ArrowUpDown,
  Satellite,
} from 'lucide-react';
import type { ICo2Stats } from '../../types/co2.ts';
import { getXco2Category } from '../../utils/colorScale.ts';

export interface KpiCardsProps {
  stats?: ICo2Stats | null;
  isLoading?: boolean;
  className?: string;
}

/**
 * Định dạng số nguyên điểm đo sang dạng ngắn gọn tiếng Việt (k, triệu)
 */
function formatSoundingsCount(count: number): { formatted: string; full: string } {
  const full = count.toLocaleString('vi-VN');
  if (count >= 1_000_000) {
    const val = (count / 1_000_000).toLocaleString('vi-VN', {
      maximumFractionDigits: 2,
      minimumFractionDigits: count % 1_000_000 === 0 ? 0 : 2,
    });
    return { formatted: `${val} triệu`, full };
  }
  if (count >= 1_000) {
    const val = (count / 1_000).toLocaleString('vi-VN', {
      maximumFractionDigits: 1,
    });
    return { formatted: `${val}k`, full };
  }
  return { formatted: count.toString(), full };
}

export const KpiCards: React.FC<KpiCardsProps> = ({
  stats,
  isLoading = false,
  className = '',
}) => {
  // Skeleton loader khi đang tải dữ liệu hoặc chưa có stats
  if (isLoading || !stats) {
    return (
      <div className={`grid grid-cols-2 gap-2.5 ${className}`}>
        {[1, 2, 3, 4].map((i) => (
          <div
            key={i}
            className="bg-slate-50/90 border border-slate-200/80 rounded-xl p-3 animate-pulse flex flex-col justify-between h-[88px]"
          >
            <div className="flex items-center justify-between">
              <div className="h-3 w-20 bg-slate-200 rounded" />
              <div className="h-4 w-4 bg-slate-200 rounded-full" />
            </div>
            <div className="h-5 w-24 bg-slate-300 rounded mt-1.5" />
            <div className="h-2.5 w-16 bg-slate-200 rounded mt-1" />
          </div>
        ))}
      </div>
    );
  }

  // Phân tích trạng thái nồng độ trung bình
  const cat = getXco2Category(stats.mean_xco2);
  const soundingFormatted = formatSoundingsCount(stats.total_soundings);
  const rangeDelta = stats.max_xco2 - stats.min_xco2;

  return (
    <div className={`grid grid-cols-2 gap-2.5 select-none ${className}`}>
      {/* Card 1: Nồng độ trung bình XCO2 */}
      <div className="bg-slate-50/90 hover:bg-slate-50 border border-slate-200/80 hover:border-slate-300 rounded-xl p-3 transition-all flex flex-col justify-between shadow-2xs">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium text-slate-500 tracking-tight flex items-center gap-1">
            <Gauge className="h-3 w-3 text-slate-400" />
            <span>Nồng độ trung bình</span>
          </span>
          <span
            className={`px-1.5 py-0.5 rounded-full text-[9px] font-semibold border ${cat.badgeClass} flex items-center gap-1`}
          >
            <span
              className="h-1.5 w-1.5 rounded-full"
              style={{ backgroundColor: cat.dotColor }}
            />
            {stats.mean_xco2 < 412 ? 'Thấp' : stats.mean_xco2 <= 420 ? 'Bình thường' : 'Cao'}
          </span>
        </div>

        <div className="mt-1 flex items-baseline gap-1">
          <span className="text-lg font-bold text-slate-900 tracking-tight font-mono">
            {stats.mean_xco2 > 0 ? stats.mean_xco2.toFixed(2) : '--'}
          </span>
          <span className="text-[11px] font-medium text-slate-500">ppm</span>
        </div>

        <div className="text-[10px] text-slate-400 truncate mt-0.5">
          Trung vị: {stats.median_xco2 > 0 ? `${stats.median_xco2.toFixed(2)} ppm` : '--'}
        </div>
      </div>

      {/* Card 2: Độ lệch chuẩn sigma */}
      <div className="bg-slate-50/90 hover:bg-slate-50 border border-slate-200/80 hover:border-slate-300 rounded-xl p-3 transition-all flex flex-col justify-between shadow-2xs">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium text-slate-500 tracking-tight flex items-center gap-1">
            <TrendingUp className="h-3 w-3 text-slate-400" />
            <span>Độ lệch chuẩn (σ)</span>
          </span>
          <span className="text-[9px] font-medium text-slate-400 bg-slate-100 px-1 py-0.5 rounded">
            {stats.stddev_xco2 < 2.0 ? 'Đồng đều' : 'Phân hóa'}
          </span>
        </div>

        <div className="mt-1 flex items-baseline gap-1">
          <span className="text-lg font-bold text-slate-900 tracking-tight font-mono">
            ±{stats.stddev_xco2 > 0 ? stats.stddev_xco2.toFixed(2) : '0.00'}
          </span>
          <span className="text-[11px] font-medium text-slate-500">ppm</span>
        </div>

        <div className="text-[10px] text-slate-400 truncate mt-0.5" title="Đo lường mức độ biến thiên phát thải cục bộ">
          Biến thiên phát thải
        </div>
      </div>

      {/* Card 3: Dải cực trị Min - Max */}
      <div className="bg-slate-50/90 hover:bg-slate-50 border border-slate-200/80 hover:border-slate-300 rounded-xl p-3 transition-all flex flex-col justify-between shadow-2xs">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium text-slate-500 tracking-tight flex items-center gap-1">
            <ArrowUpDown className="h-3 w-3 text-slate-400" />
            <span>Dải cực trị</span>
          </span>
          <span className="text-[9px] font-medium text-slate-500 font-mono">
            Δ {rangeDelta > 0 ? rangeDelta.toFixed(1) : 0}
          </span>
        </div>

        <div className="mt-1 flex items-baseline gap-1 truncate" title={`${stats.min_xco2.toFixed(1)} - ${stats.max_xco2.toFixed(1)} ppm`}>
          <span className="text-[13px] font-bold text-slate-900 font-mono">
            {stats.min_xco2 > 0 ? stats.min_xco2.toFixed(1) : '--'}
          </span>
          <span className="text-slate-400 text-xs">–</span>
          <span className="text-[13px] font-bold text-slate-900 font-mono">
            {stats.max_xco2 > 0 ? stats.max_xco2.toFixed(1) : '--'}
          </span>
          <span className="text-[10px] text-slate-500">ppm</span>
        </div>

        <div className="text-[10px] text-slate-400 truncate mt-0.5">
          Min – Max dải đo
        </div>
      </div>

      {/* Card 4: Tổng điểm quan sát Soundings */}
      <div className="bg-slate-50/90 hover:bg-slate-50 border border-slate-200/80 hover:border-slate-300 rounded-xl p-3 transition-all flex flex-col justify-between shadow-2xs">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium text-slate-500 tracking-tight flex items-center gap-1">
            <Satellite className="h-3 w-3 text-slate-400" />
            <span>Điểm quét (Soundings)</span>
          </span>
          <span className="h-2 w-2 rounded-full bg-emerald-500" title="Dữ liệu viễn thám chuẩn" />
        </div>

        <div className="mt-1 flex items-baseline gap-1" title={`${soundingFormatted.full} soundings`}>
          <span className="text-lg font-bold text-slate-900 tracking-tight font-mono">
            {soundingFormatted.formatted}
          </span>
          <span className="text-[11px] font-medium text-slate-500">điểm</span>
        </div>

        <div className="text-[10px] text-slate-400 truncate mt-0.5" title={soundingFormatted.full}>
          {soundingFormatted.full} điểm đo
        </div>
      </div>
    </div>
  );
};
