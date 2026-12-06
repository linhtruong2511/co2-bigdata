import React, { useState, useEffect, useRef, useMemo } from 'react';
import {
  Play,
  Pause,
  SkipBack,
  SkipForward,
  Calendar,
  Loader2,
  Clock,
} from 'lucide-react';
import { useCo2Store } from '../../store/useCo2Store.ts';

export interface TimelineSliderProps {
  className?: string;
  autoPlayIntervalMs?: number;
}

export interface TimelineStep {
  year: number;
  month: string;
  key: string;
  label: string;
}

export const TimelineSlider: React.FC<TimelineSliderProps> = ({
  className = '',
  autoPlayIntervalMs = 1500,
}) => {
  const metadata = useCo2Store((state) => state.metadata);
  const filters = useCo2Store((state) => state.filters);
  const setFilters = useCo2Store((state) => state.setFilters);
  const isLoading = useCo2Store((state) => state.isLoading);

  const [isPlaying, setIsPlaying] = useState<boolean>(false);

  // Nhận diện đang xem chế độ Quý
  const isQuarterMode = useMemo(() => {
    return typeof filters.month === 'string' && filters.month.toUpperCase().startsWith('Q');
  }, [filters.month]);

  // Tính toán toàn bộ các bước thời gian (YYYY-MM hoặc YYYY-Quý) khả dụng từ metadata
  const steps = useMemo<TimelineStep[]>(() => {
    const years = metadata?.available_years && metadata.available_years.length > 0
      ? [...metadata.available_years].sort((a, b) => a - b)
      : [2021, 2022, 2023];

    if (isQuarterMode) {
      const qSteps: TimelineStep[] = [];
      years.forEach((y) => {
        ['Q1', 'Q2', 'Q3', 'Q4'].forEach((q) => {
          qSteps.push({
            year: y,
            month: q,
            key: `${y}-${q}`,
            label: `${q.replace('Q', 'Quý ')}/${y}`,
          });
        });
      });
      return qSteps;
    }

    if (!metadata?.timeline || metadata.timeline.length === 0) {
      // Fallback khi chưa có metadata: hiển thị các năm có sẵn và 12 tháng
      const fallback: TimelineStep[] = [];
      years.forEach((y) => {
        for (let m = 1; m <= 12; m++) {
          const monthStr = m.toString().padStart(2, '0');
          fallback.push({
            year: y,
            month: monthStr,
            key: `${y}-${monthStr}`,
            label: `Tháng ${monthStr}/${y}`,
          });
        }
      });
      return fallback;
    }

    const activeSats = filters.satellites && filters.satellites.length > 0
      ? filters.satellites
      : ['OCO2'];

    const stepMap = new Map<string, { year: number; month: string }>();

    metadata.timeline
      .filter((item) => activeSats.includes(item.satellite))
      .forEach((item) => {
        item.months.forEach((m) => {
          const monthStr = m.toString().padStart(2, '0');
          const key = `${item.year}-${monthStr}`;
          stepMap.set(key, { year: item.year, month: monthStr });
        });
      });

    const list = Array.from(stepMap.entries()).map(([key, item]) => ({
      year: item.year,
      month: item.month,
      key,
      label: `Tháng ${item.month}/${item.year}`,
    }));

    // Sắp xếp tăng dần theo thời gian (năm -> tháng)
    list.sort((a, b) => {
      if (a.year !== b.year) return a.year - b.year;
      return parseInt(a.month, 10) - parseInt(b.month, 10);
    });

    return list;
  }, [metadata, filters.satellites, isQuarterMode]);

  // Vị trí chỉ mục hiện tại trên thanh slider
  const currentIndex = useMemo<number>(() => {
    if (steps.length === 0) return 0;
    const currentM = (filters.month || '').toUpperCase();
    const idx = steps.findIndex(
      (s) => s.year === filters.year && s.month.toUpperCase() === currentM
    );
    if (idx !== -1) return idx;

    // Nếu đang chọn chế độ "all" (cả năm), trỏ vào tháng đầu tiên của năm đó
    const yearIdx = steps.findIndex((s) => s.year === filters.year);
    return yearIdx !== -1 ? yearIdx : 0;
  }, [steps, filters.year, filters.month]);

  // Lưu trữ tham chiếu mới nhất để tránh stale closure trong setInterval
  const currentIndexRef = useRef<number>(currentIndex);
  const stepsRef = useRef<TimelineStep[]>(steps);

  useEffect(() => {
    currentIndexRef.current = currentIndex;
  }, [currentIndex]);

  useEffect(() => {
    stepsRef.current = steps;
  }, [steps]);

  // Xử lý tự động chạy tuần tự khi Play (1.5s / step)
  useEffect(() => {
    if (!isPlaying || steps.length === 0) return;

    const timer = setInterval(() => {
      const nextIdx = (currentIndexRef.current + 1) % stepsRef.current.length;
      const target = stepsRef.current[nextIdx];
      if (target) {
        setFilters({ year: target.year, month: target.month });
      }
    }, autoPlayIntervalMs);

    return () => clearInterval(timer);
  }, [isPlaying, autoPlayIntervalMs, setFilters, steps.length]);

  // Chuyển sang bước trước đó
  const handlePrev = () => {
    if (steps.length === 0) return;
    setIsPlaying(false);
    const prevIdx = (currentIndex - 1 + steps.length) % steps.length;
    const target = steps[prevIdx];
    if (target) {
      setFilters({ year: target.year, month: target.month });
    }
  };

  // Chuyển sang bước kế tiếp
  const handleNext = () => {
    if (steps.length === 0) return;
    setIsPlaying(false);
    const nextIdx = (currentIndex + 1) % steps.length;
    const target = steps[nextIdx];
    if (target) {
      setFilters({ year: target.year, month: target.month });
    }
  };

  // Kéo thanh trượt
  const handleSliderChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setIsPlaying(false);
    const idx = parseInt(e.target.value, 10);
    const target = steps[idx];
    if (target) {
      setFilters({ year: target.year, month: target.month });
    }
  };

  const currentStep = steps[currentIndex];
  const startStep = steps[0];
  const endStep = steps[steps.length - 1];

  return (
    <div
      className={`bg-white/95 backdrop-blur-sm border border-slate-200 shadow-lg rounded-2xl px-5 py-3 text-slate-800 flex flex-col gap-2 select-none min-w-[340px] md:min-w-[460px] max-w-[620px] transition-all duration-200 ${className}`}
      aria-label="Thanh trượt chuỗi thời gian vệ tinh CO2"
    >
      {/* Hàng điều khiển trên: Các nút điều hướng & Nhãn thời gian hiện tại */}
      <div className="flex items-center justify-between">
        {/* Nút lùi, Play/Pause, tiến */}
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={handlePrev}
            className="p-1.5 rounded-xl text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors"
            title={isQuarterMode ? 'Quý trước' : 'Tháng trước'}
            aria-label={isQuarterMode ? 'Lùi 1 quý' : 'Lùi 1 tháng'}
          >
            <SkipBack className="h-4 w-4" />
          </button>

          <button
            type="button"
            onClick={() => setIsPlaying(!isPlaying)}
            className={`p-2 rounded-xl flex items-center justify-center transition-all ${
              isPlaying
                ? 'bg-amber-500 text-white shadow-xs hover:bg-amber-600'
                : 'bg-emerald-600 text-white shadow-xs hover:bg-emerald-700'
            }`}
            title={isPlaying ? 'Tạm dừng chạy tự động' : 'Tự động phát chuỗi thời gian (1.5s/bước)'}
            aria-label={isPlaying ? 'Tạm dừng' : 'Chạy tự động'}
          >
            {isPlaying ? (
              <Pause className="h-4 w-4 fill-current" />
            ) : (
              <Play className="h-4 w-4 fill-current ml-0.5" />
            )}
          </button>

          <button
            type="button"
            onClick={handleNext}
            className="p-1.5 rounded-xl text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors"
            title={isQuarterMode ? 'Quý kế tiếp' : 'Tháng kế tiếp'}
            aria-label={isQuarterMode ? 'Tiến 1 quý' : 'Tiến 1 tháng'}
          >
            <SkipForward className="h-4 w-4" />
          </button>
        </div>

        {/* Nhãn tháng / năm hiện tại */}
        <div className="flex items-center gap-2">
          <div className="flex items-center gap-1.5 px-3 py-1 rounded-xl bg-slate-50 border border-slate-200 text-xs">
            <Calendar className="h-3.5 w-3.5 text-emerald-600" />
            <span className="font-bold text-slate-900">
              {filters.month === 'all'
                ? `Cả năm ${filters.year}`
                : currentStep
                ? currentStep.label
                : `Tháng ${filters.month}/${filters.year}`}
            </span>
          </div>

          {isPlaying && (
            <div className="flex items-center gap-1 text-[10px] font-semibold text-amber-600 bg-amber-50 border border-amber-200 px-2 py-0.5 rounded-lg animate-pulse">
              <Clock className="h-3 w-3" />
              <span>1.5s</span>
            </div>
          )}

          {isLoading && (
            <div className="text-emerald-600" title="Đang tải dữ liệu...">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            </div>
          )}
        </div>
      </div>

      {/* Hàng điều khiển dưới: Thanh trượt (Slider Track) */}
      <div className="w-full flex flex-col gap-1">
        <div className="relative flex items-center">
          <input
            type="range"
            min={0}
            max={Math.max(0, steps.length - 1)}
            value={currentIndex}
            onChange={handleSliderChange}
            className="w-full h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer accent-emerald-600 focus:outline-hidden"
            aria-label="Kéo chọn mốc thời gian quan sát"
          />
        </div>

        {/* Tọa độ mốc thời gian đầu và cuối */}
        <div className="flex items-center justify-between text-[10px] font-mono text-slate-400 px-0.5">
          <span>{startStep ? `${startStep.month}/${startStep.year}` : '01/2021'}</span>
          <span className="text-[9px] text-slate-500 font-sans">
            {steps.length > 0 ? `${currentIndex + 1}/${steps.length} mốc` : '0 mốc'}
          </span>
          <span>{endStep ? `${endStep.month}/${endStep.year}` : '12/2023'}</span>
        </div>
      </div>
    </div>
  );
};
