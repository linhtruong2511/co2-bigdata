import React from 'react';
import { CircleDot, Grid3x3, CalendarRange, Layers } from 'lucide-react';
import { useGridStore } from '../../store/useGridStore.ts';
import type { GridMode } from '../../types/grid.ts';

const MODES: { key: GridMode; label: string; title: string; Icon: typeof CircleDot }[] = [
  { key: 'sounding', label: 'Sounding', title: 'Từng điểm đo của vệ tinh', Icon: CircleDot },
  { key: 'daily', label: 'Lưới ngày', title: 'Trung bình theo ô 0,1°, một ngày', Icon: Grid3x3 },
  { key: 'monthly', label: 'Lưới tháng', title: 'Trung bình theo ô 0,1°, một tháng', Icon: CalendarRange },
  {
    key: 'interpolated',
    label: 'Bản đồ nội suy',
    title: 'XCO₂ liên tục (IDW) kèm độ bất định, một tháng',
    Icon: Layers,
  },
];

export const GridModeSwitch: React.FC<{ className?: string }> = ({ className = '' }) => {
  const mode = useGridStore((s) => s.mode);
  const setMode = useGridStore((s) => s.setMode);

  return (
    <div
      role="tablist"
      aria-label="Chế độ dữ liệu"
      className={`flex items-center gap-1 bg-white/95 backdrop-blur-sm border border-slate-200 shadow-sm rounded-xl p-1 ${className}`}
    >
      {MODES.map(({ key, label, title, Icon }) => (
        <button
          key={key}
          type="button"
          role="tab"
          aria-selected={mode === key}
          title={title}
          onClick={() => void setMode(key)}
          className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium transition-all ${
            mode === key
              ? 'bg-emerald-600 text-white shadow-xs'
              : 'text-slate-600 hover:text-slate-900 hover:bg-slate-100'
          }`}
        >
          <Icon className="h-3.5 w-3.5" />
          <span>{label}</span>
        </button>
      ))}
    </div>
  );
};
