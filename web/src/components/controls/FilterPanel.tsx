import React, { useState, useMemo, useEffect, useRef } from 'react';
import {
  SlidersHorizontal,
  ChevronDown,
  ChevronUp,
  RotateCcw,
  Download,
  MapPin,
  Calendar,
  Satellite,
  Check,
  Loader2,
  ChevronLeft,
  ChevronRight,
  Gauge,
  CircleDot,
  Layers,
  Search,
  X,
} from 'lucide-react';
import { useCo2Store } from '../../store/useCo2Store.ts';
import { STUDY_PROVINCE } from '../../config/domain.ts';
import { FEATURES } from '../../features.ts';
import { co2Service } from '../../services/co2Api.ts';
import { apiError } from '../../services/adminApi.ts';

export interface FilterPanelProps {
  className?: string;
  defaultCollapsed?: boolean;
}

// Nhãn hiển thị của các nguồn vệ tinh đã biết; danh sách thực tế lấy từ `metadata.satellites` (nguồn nào
// đã có dữ liệu trong kho thì mới hiện), nguồn lạ hiện theo mã.
const SATELLITE_LABELS: Record<string, { label: string; agency: string }> = {
  OCO2: { label: 'OCO-2', agency: 'NASA' },
  GOSAT2: { label: 'GOSAT-2', agency: 'JAXA' },
};

// Danh sách 12 tháng chuẩn
const MONTHS_LIST = [
  { value: '01', label: 'Tháng 01' },
  { value: '02', label: 'Tháng 02' },
  { value: '03', label: 'Tháng 03' },
  { value: '04', label: 'Tháng 04' },
  { value: '05', label: 'Tháng 05' },
  { value: '06', label: 'Tháng 06' },
  { value: '07', label: 'Tháng 07' },
  { value: '08', label: 'Tháng 08' },
  { value: '09', label: 'Tháng 09' },
  { value: '10', label: 'Tháng 10' },
  { value: '11', label: 'Tháng 11' },
  { value: '12', label: 'Tháng 12' },
];

// Danh sách các Quý chuẩn
const QUARTERS_LIST = [
  { value: 'Q1', label: 'Quý 1', sub: 'Tháng 01–03', months: ['01', '02', '03'] },
  { value: 'Q2', label: 'Quý 2', sub: 'Tháng 04–06', months: ['04', '05', '06'] },
  { value: 'Q3', label: 'Quý 3', sub: 'Tháng 07–09', months: ['07', '08', '09'] },
  { value: 'Q4', label: 'Quý 4', sub: 'Tháng 10–12', months: ['10', '11', '12'] },
];

// Phạm vi không gian nhanh. `province` = lọc theo ranh giới hành chính (đa giác, ở server); không có thì
// lọc theo `bbox`. Chỉ một trong hai được áp dụng mỗi lần.
type SpatialScope = {
  province?: string;
  min_lat?: number;
  max_lat?: number;
  min_lon?: number;
  max_lon?: number;
};

const NO_BBOX = { min_lat: undefined, max_lat: undefined, min_lon: undefined, max_lon: undefined };

const SPATIAL_PRESETS: { id: string; label: string; shortLabel: string; scope: SpatialScope }[] = [
  {
    id: 'study_area',
    label: 'Vùng nghiên cứu (Quảng Ninh)',
    shortLabel: 'Quảng Ninh',
    scope: { province: STUDY_PROVINCE, ...NO_BBOX },
  },
  {
    id: 'vietnam',
    label: 'Việt Nam',
    shortLabel: 'Việt Nam',
    scope: { province: undefined, min_lat: 8.0, max_lat: 24.0, min_lon: 102.0, max_lon: 110.0 },
  },
  {
    id: 'global',
    label: 'Toàn cầu',
    shortLabel: 'Toàn cầu',
    scope: { province: undefined, ...NO_BBOX },
  },
];

// Bán kính vùng đệm trạm (Tier 2)
const STATION_BUFFER_PRESETS = [
  { label: 'Tất cả', value: undefined },
  { label: '25 km', value: 25 },
  { label: '50 km', value: 50 },
  { label: '100 km', value: 100 },
];

export const FilterPanel: React.FC<FilterPanelProps> = ({
  className = '',
  defaultCollapsed = false,
}) => {
  const metadata = useCo2Store((state) => state.metadata);
  const filters = useCo2Store((state) => state.filters);
  const setFilters = useCo2Store((state) => state.setFilters);
  const isLoading = useCo2Store((state) => state.isLoading);
  const provinces = useCo2Store((state) => state.provinces);
  const [exporting, setExporting] = useState<'csv' | 'geojson' | null>(null);
  const [exportMsg, setExportMsg] = useState<{ ok: boolean; text: string } | null>(null);

  // Raster Basemap Store State
  const rasterLayers = useCo2Store((state) => state.rasterLayers);
  const selectedRasterLayer = useCo2Store((state) => state.selectedRasterLayer);
  const rasterOpacity = useCo2Store((state) => state.rasterOpacity);
  const isRasterLayersLoading = useCo2Store((state) => state.isRasterLayersLoading);
  const fetchRasterLayers = useCo2Store((state) => state.fetchRasterLayers);
  const setSelectedRasterLayer = useCo2Store((state) => state.setSelectedRasterLayer);
  const setRasterOpacity = useCo2Store((state) => state.setRasterOpacity);

  // Fetch raster layers once on mount
  useEffect(() => {
    // TODO(U4.3): lớp raster nền lấy từ GeoNode; cờ publish tắt thì không gọi API (hết 404).
    if (FEATURES.publish) fetchRasterLayers();
  }, [fetchRasterLayers]);

  // Raster Combobox State & Click Outside
  const [isRasterComboboxOpen, setIsRasterComboboxOpen] = useState<boolean>(false);
  const [rasterSearchQuery, setRasterSearchQuery] = useState<string>('');
  const rasterComboboxRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (rasterComboboxRef.current && !rasterComboboxRef.current.contains(event.target as Node)) {
        setIsRasterComboboxOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const filteredRasterLayers = useMemo(() => {
    if (!rasterSearchQuery.trim()) return rasterLayers;
    const q = rasterSearchQuery.toLowerCase();
    return rasterLayers.filter(
      (layer) => layer.title.toLowerCase().includes(q) || layer.name.toLowerCase().includes(q)
    );
  }, [rasterLayers, rasterSearchQuery]);

  // Period Selector Accordion State & Click Outside
  const [isPeriodMenuOpen, setIsPeriodMenuOpen] = useState<boolean>(false);
  const [isMonthsExpanded, setIsMonthsExpanded] = useState<boolean>(false);
  const periodMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (periodMenuRef.current && !periodMenuRef.current.contains(event.target as Node)) {
        setIsPeriodMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const currentPeriodLabel = useMemo(() => {
    if (filters.month === 'all') return `Cả năm (${filters.year})`;
    const q = QUARTERS_LIST.find((item) => item.value === filters.month);
    if (q) return `${q.label} (${q.sub})`;
    const m = MONTHS_LIST.find((item) => item.value === filters.month);
    if (m) return `${m.label}`;
    return `Tháng ${filters.month}`;
  }, [filters.month, filters.year]);

  // Nguồn vệ tinh có dữ liệu trong kho (GOSAT-2 chỉ hiện khi đã nạp)
  const satelliteOptions = useMemo(() => {
    const ids = metadata?.satellites && metadata.satellites.length > 0 ? metadata.satellites : ['OCO2'];
    return ids.map((id) => ({ id, ...(SATELLITE_LABELS[id] ?? { label: id, agency: '' }) }));
  }, [metadata]);

  // Tỉnh/thành sắp theo bảng chữ cái tiếng Việt
  const sortedProvinces = useMemo(
    () => [...provinces].sort((a, b) => a.properties.short_name.localeCompare(b.properties.short_name, 'vi')),
    [provinces],
  );

  // Trạng thái thu gọn toàn bộ panel (để nhường chỗ cho bản đồ)
  const [isPanelCollapsed, setIsPanelCollapsed] = useState<boolean>(defaultCollapsed);

  // Trạng thái mở rộng Tier 2: "Bộ lọc chuyên sâu"
  const [isAdvancedOpen, setIsAdvancedOpen] = useState<boolean>(false);

  // Tính toán danh sách năm khả dụng từ metadata.timeline
  const availableYears = useMemo<number[]>(() => {
    if (!metadata?.timeline || metadata.timeline.length === 0) {
      return metadata?.available_years && metadata.available_years.length > 0
        ? [...metadata.available_years].sort((a, b) => b - a)
        : [2023, 2022, 2021];
    }
    const activeSats = filters.satellites && filters.satellites.length > 0 ? filters.satellites : ['OCO2'];
    const yearsSet = new Set<number>();
    metadata.timeline
      .filter((t) => activeSats.includes(t.satellite))
      .forEach((t) => yearsSet.add(t.year));

    const sorted = Array.from(yearsSet).sort((a, b) => b - a);
    return sorted.length > 0
      ? sorted
      : (metadata.available_years || [2023, 2022, 2021]);
  }, [metadata, filters.satellites]);

  // Tính toán danh sách tháng khả dụng cho năm hiện tại
  const availableMonthsForYear = useMemo<string[]>(() => {
    if (!metadata?.timeline || metadata.timeline.length === 0) {
      return MONTHS_LIST.map((m) => m.value);
    }
    const activeSats = filters.satellites && filters.satellites.length > 0 ? filters.satellites : ['OCO2'];
    const monthsSet = new Set<string>();
    metadata.timeline
      .filter((t) => activeSats.includes(t.satellite) && t.year === filters.year)
      .forEach((t) => {
        t.months.forEach((m) => {
          monthsSet.add(m.toString().padStart(2, '0'));
        });
      });

    return Array.from(monthsSet).sort();
  }, [metadata, filters.satellites, filters.year]);

  // Đếm số lượng bộ lọc nâng cao đang áp dụng khác mặc định
  const advancedFiltersActiveCount = useMemo(() => {
    let count = 0;
    if (filters.min_xco2 !== undefined && filters.min_xco2 > 390) count++;
    if (filters.max_xco2 !== undefined && filters.max_xco2 < 440) count++;
    if (filters.station_radius_km !== undefined) count++;
    return count;
  }, [filters]);

  // Toggle vệ tinh
  const handleToggleSatellite = (satId: string) => {
    const current = filters.satellites || ['OCO2'];
    let next: string[];
    if (current.includes(satId)) {
      if (current.length <= 1) return; // Luôn giữ ít nhất 1 vệ tinh
      next = current.filter((s) => s !== satId);
    } else {
      next = [...current, satId];
    }
    setFilters({ satellites: next });
  };

  // Thay đổi năm & tự động kiểm tra tính hợp lệ của tháng
  const handleYearChange = (year: number) => {
    const activeSats = filters.satellites && filters.satellites.length > 0 ? filters.satellites : ['OCO2'];
    const validMonths = new Set<string>();
    metadata?.timeline
      ?.filter((t) => activeSats.includes(t.satellite) && t.year === year)
      .forEach((t) => t.months.forEach((m) => validMonths.add(m.toString().padStart(2, '0'))));

    let nextMonth = filters.month;
    if (nextMonth !== 'all' && validMonths.size > 0 && !validMonths.has(nextMonth)) {
      const sorted = Array.from(validMonths).sort();
      nextMonth = sorted[0];
    }
    setFilters({ year, month: nextMonth });
  };

  // Thay đổi tháng
  const handleMonthChange = (month: string) => {
    setFilters({ month });
  };

  // Áp dụng phạm vi không gian (preset hoặc chọn tỉnh): đặt lại cả tỉnh lẫn bbox để không còn điều kiện cũ
  const handleApplyScope = (scope: SpatialScope) => {
    setFilters({ province: undefined, ...NO_BBOX, ...scope });
  };

  // Phạm vi nào đang áp dụng
  const isPresetActive = (preset: (typeof SPATIAL_PRESETS)[number]) => {
    const { scope } = preset;
    if ((scope.province ?? undefined) !== filters.province) return false;
    return (
      filters.min_lat === scope.min_lat &&
      filters.max_lat === scope.max_lat &&
      filters.min_lon === scope.min_lon &&
      filters.max_lon === scope.max_lon
    );
  };

  // Xuất sounding theo bộ lọc hiện tại (server cắt ở API_EXPORT_MAX_ROWS và báo lại)
  const handleExport = async (format: 'csv' | 'geojson') => {
    setExporting(format);
    setExportMsg(null);
    try {
      const r = await co2Service.exportSoundings(filters, format);
      setExportMsg({
        ok: true,
        text: r.truncated
          ? `Đã xuất ${r.exportedRows.toLocaleString()} / ${r.totalRows.toLocaleString()} dòng (bị cắt do vượt giới hạn)`
          : `Đã xuất ${r.exportedRows.toLocaleString()} dòng → ${r.fileName}`,
      });
    } catch (err) {
      setExportMsg({ ok: false, text: apiError(err) });
    } finally {
      setExporting(null);
    }
  };

  // Đặt lại toàn bộ bộ lọc về mặc định
  const handleResetFilters = () => {
    const defaultSel = metadata?.default_selection;
    setSelectedRasterLayer(null);
    setFilters({
      satellites: [defaultSel?.satellite || 'OCO2'],
      year: defaultSel?.year || new Date().getFullYear(),
      month: defaultSel?.month || 'all',
      min_xco2: undefined,
      max_xco2: undefined,
      ...NO_BBOX,
      province: STUDY_PROVINCE,
      station_radius_km: undefined,
    });
  };

  // Nếu panel đang bị thu nhỏ -> hiển thị nút mở nhỏ gọn
  if (isPanelCollapsed) {
    return (
      <div className={`transition-all duration-200 select-none ${className}`}>
        <button
          type="button"
          onClick={() => setIsPanelCollapsed(false)}
          className="flex items-center gap-2 px-3.5 py-2.5 bg-white/95 backdrop-blur-sm border border-slate-200 rounded-2xl shadow-md text-xs font-semibold text-slate-700 hover:text-slate-900 hover:bg-slate-50 transition-all group"
          title="Mở bảng bộ lọc dữ liệu"
        >
          <SlidersHorizontal className="h-4 w-4 text-emerald-600 transition-transform group-hover:scale-110" />
          <span>Bộ lọc</span>
          {advancedFiltersActiveCount > 0 && (
            <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
          )}
          <ChevronRight className="h-3.5 w-3.5 text-slate-400 group-hover:text-slate-600 ml-0.5" />
        </button>
      </div>
    );
  }

  return (
    <aside
      className={`w-80 bg-white/95 backdrop-blur-sm border border-slate-200 shadow-md rounded-2xl p-4 text-slate-800 flex flex-col gap-4 select-none transition-all duration-200 ${className}`}
      aria-label="Bảng bộ lọc dữ liệu vệ tinh CO2"
    >
      {/* Panel Header */}
      <div className="flex items-center justify-between pb-2 border-b border-slate-100">
        <div className="flex items-center gap-2">
          <div className="p-1.5 rounded-lg bg-emerald-50 text-emerald-700 border border-emerald-100">
            <SlidersHorizontal className="h-4 w-4" />
          </div>
          <div>
            <h3 className="text-xs font-bold text-slate-900 tracking-tight leading-none">
              Bộ lọc dữ liệu vệ tinh
            </h3>
            <p className="text-[10px] text-slate-500 mt-0.5 font-normal">
              NASA OCO-2 & JAXA GOSAT-2
            </p>
          </div>
        </div>

        <div className="flex items-center gap-1">
          {isLoading && (
            <div className="p-1 text-emerald-600" title="Đang nạp dữ liệu...">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            </div>
          )}
          <button
            type="button"
            onClick={() => setIsPanelCollapsed(true)}
            className="p-1 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors"
            title="Thu nhỏ bộ lọc"
            aria-label="Thu nhỏ bộ lọc"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* ============================================================ */}
      {/* TIER 1: BASIC FILTERS                                        */}
      {/* ============================================================ */}
      <div className="flex flex-col gap-3.5">
        {/* 1. Vệ tinh (Satellite pills [x] OCO-2, [x] GOSAT-2) */}
        <div>
          <label className="text-[11px] font-semibold text-slate-700 mb-1.5 flex items-center gap-1.5">
            <Satellite className="h-3 w-3 text-slate-500" />
            <span>Nguồn cảm biến vệ tinh</span>
          </label>
          <div className="grid grid-cols-2 gap-2">
            {satelliteOptions.map((sat) => {
              const isSelected = filters.satellites?.includes(sat.id);
              return (
                <button
                  key={sat.id}
                  type="button"
                  onClick={() => handleToggleSatellite(sat.id)}
                  className={`flex items-center justify-between px-2.5 py-1.5 rounded-xl border text-xs font-semibold transition-all ${
                    isSelected
                      ? 'bg-emerald-50 border-emerald-300 text-emerald-900 shadow-sm'
                      : 'bg-white border-slate-200 text-slate-500 hover:bg-slate-50 hover:text-slate-700'
                  }`}
                  aria-pressed={isSelected}
                >
                  <div className="flex items-center gap-1.5">
                    <span
                      className={`w-3.5 h-3.5 rounded flex items-center justify-center border transition-colors ${
                        isSelected
                          ? 'bg-emerald-600 border-emerald-600 text-white'
                          : 'border-slate-300 bg-white'
                      }`}
                    >
                      {isSelected && <Check className="h-2.5 w-2.5 stroke-[3]" />}
                    </span>
                    <span>{sat.label}</span>
                  </div>
                  <span className="text-[9px] font-mono px-1 py-0.5 rounded bg-slate-100 text-slate-500">
                    {sat.agency}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {/* 2. Thời gian: Năm & Tháng (Dynamic from metadata.timeline) */}
        <div>
          <label className="text-[11px] font-semibold text-slate-700 mb-1.5 flex items-center gap-1.5">
            <Calendar className="h-3 w-3 text-slate-500" />
            <span>Kỳ quan sát</span>
          </label>
          <div className="grid grid-cols-2 gap-2">
            {/* Year Selector */}
            <div>
              <select
                value={filters.year}
                onChange={(e) => handleYearChange(parseInt(e.target.value, 10))}
                className="w-full px-2.5 py-1.5 rounded-xl border border-slate-200 bg-white text-xs font-semibold text-slate-800 shadow-sm hover:border-slate-300 focus:outline-none focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-500 transition-colors"
                aria-label="Chọn năm quan sát"
              >
                {availableYears.map((year) => (
                  <option key={year} value={year}>
                    Năm {year}
                  </option>
                ))}
              </select>
            </div>

            {/* Month / Period Accordion Selector */}
            <div className="relative" ref={periodMenuRef}>
              <button
                type="button"
                onClick={() => setIsPeriodMenuOpen(!isPeriodMenuOpen)}
                className="w-full flex items-center justify-between px-2.5 py-1.5 rounded-xl border border-slate-200 bg-white text-xs font-semibold text-slate-800 shadow-sm hover:border-slate-300 focus:outline-none focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-500 transition-colors text-left"
                aria-label="Chọn kỳ quan sát"
                aria-expanded={isPeriodMenuOpen}
              >
                <span className="truncate">{currentPeriodLabel}</span>
                <ChevronDown className={`h-3.5 w-3.5 text-slate-400 transition-transform ${isPeriodMenuOpen ? 'rotate-180' : ''}`} />
              </button>

              {isPeriodMenuOpen && (
                <div className="absolute top-full left-0 right-0 sm:right-auto sm:w-64 mt-1 bg-white border border-slate-200 rounded-xl shadow-lg z-50 p-2 max-h-72 overflow-y-auto">
                  {/* Option: Cả năm */}
                  <button
                    type="button"
                    onClick={() => {
                      handleMonthChange('all');
                      setIsPeriodMenuOpen(false);
                    }}
                    className={`w-full text-left px-2.5 py-1.5 rounded-lg text-xs font-semibold mb-1 flex items-center justify-between transition-colors ${
                      filters.month === 'all'
                        ? 'bg-emerald-50 text-emerald-800 font-bold border border-emerald-200'
                        : 'text-slate-700 hover:bg-slate-100'
                    }`}
                  >
                    <span>Cả năm ({filters.year})</span>
                    {filters.month === 'all' && <Check className="h-3 w-3 text-emerald-600" />}
                  </button>

                  <div className="h-px bg-slate-100 my-1" />

                  {/* Group 1: Theo Quý (Mặc định mở) */}
                  <div className="mb-2">
                    <div className="px-2 py-1 text-[10px] font-bold text-slate-400 uppercase tracking-wider">
                      Theo Quý
                    </div>
                    <div className="grid grid-cols-2 gap-1 mt-0.5">
                      {QUARTERS_LIST.map((q) => {
                        const isAvailable = q.months.some((m) => availableMonthsForYear.includes(m));
                        const isSelected = filters.month === q.value;
                        return (
                          <button
                            key={q.value}
                            type="button"
                            disabled={!isAvailable}
                            onClick={() => {
                              handleMonthChange(q.value);
                              setIsPeriodMenuOpen(false);
                            }}
                            className={`px-2 py-1.5 rounded-lg text-left text-xs transition-all ${
                              isSelected
                                ? 'bg-emerald-600 text-white font-bold shadow-xs'
                                : isAvailable
                                ? 'bg-slate-50 hover:bg-slate-100 text-slate-700 font-medium'
                                : 'bg-slate-50/50 text-slate-300 cursor-not-allowed'
                            }`}
                          >
                            <div className="font-semibold">{q.label}</div>
                            <div className={`text-[9px] ${isSelected ? 'text-emerald-100' : 'text-slate-400'}`}>
                              {q.sub} {!isAvailable ? '(Trống)' : ''}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div className="h-px bg-slate-100 my-1" />

                  {/* Group 2: Theo Tháng (Mặc định thu gọn, click để mở) */}
                  <div>
                    <button
                      type="button"
                      onClick={() => setIsMonthsExpanded(!isMonthsExpanded)}
                      className="w-full flex items-center justify-between px-2 py-1 text-[10px] font-bold text-slate-500 hover:text-slate-800 uppercase tracking-wider rounded-md hover:bg-slate-50 transition-colors"
                    >
                      <span>Theo Tháng (12 tháng)</span>
                      <ChevronDown
                        className={`h-3 w-3 transition-transform ${isMonthsExpanded ? 'rotate-180' : ''}`}
                      />
                    </button>

                    {isMonthsExpanded && (
                      <div className="grid grid-cols-3 gap-1 mt-1 pt-1 border-t border-slate-100 animate-in fade-in-50 duration-150">
                        {MONTHS_LIST.map((m) => {
                          const isAvailable = availableMonthsForYear.includes(m.value);
                          const isSelected = filters.month === m.value;
                          return (
                            <button
                              key={m.value}
                              type="button"
                              disabled={!isAvailable}
                              onClick={() => {
                                handleMonthChange(m.value);
                                setIsPeriodMenuOpen(false);
                              }}
                              className={`px-1.5 py-1 text-center rounded-lg text-[11px] transition-all ${
                                isSelected
                                  ? 'bg-emerald-600 text-white font-bold shadow-xs'
                                  : isAvailable
                                  ? 'bg-slate-50 hover:bg-slate-100 text-slate-700'
                                  : 'text-slate-300 cursor-not-allowed'
                              }`}
                            >
                              <span>{m.label.replace('Tháng ', 'T')}</span>
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* 4. Lớp nền Raster từ GeoNode */}
        {FEATURES.publish && (
        <div>
          <div className="flex items-center justify-between mb-1.5">
            <label className="text-[11px] font-semibold text-slate-700 flex items-center gap-1.5">
              <Layers className="h-3 w-3 text-slate-500" />
              <span>Lớp nền raster (GeoNode)</span>
            </label>
            {selectedRasterLayer && (
              <button
                type="button"
                onClick={() => setSelectedRasterLayer(null)}
                className="text-[10px] text-rose-600 hover:text-rose-800 font-semibold flex items-center gap-0.5"
                title="Gỡ bỏ lớp nền raster"
              >
                <X className="h-3 w-3" />
                <span>Bỏ chọn</span>
              </button>
            )}
          </div>

          {/* Combobox Search & Trigger */}
          <div className="relative" ref={rasterComboboxRef}>
            <button
              type="button"
              onClick={() => setIsRasterComboboxOpen(!isRasterComboboxOpen)}
              className="w-full flex items-center justify-between px-2.5 py-1.5 rounded-xl border border-slate-200 bg-white text-xs font-semibold text-slate-800 shadow-sm hover:border-slate-300 focus:outline-none focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-500 transition-colors text-left"
              aria-label="Chọn lớp nền raster"
              aria-expanded={isRasterComboboxOpen}
            >
              <div className="flex items-center gap-1.5 truncate">
                <Layers className={`h-3.5 w-3.5 shrink-0 ${selectedRasterLayer ? 'text-emerald-600' : 'text-slate-400'}`} />
                <span className="truncate">
                  {selectedRasterLayer ? selectedRasterLayer.title : 'Chọn lớp nền raster...'}
                </span>
              </div>
              <ChevronDown className={`h-3.5 w-3.5 text-slate-400 shrink-0 transition-transform ${isRasterComboboxOpen ? 'rotate-180' : ''}`} />
            </button>

            {isRasterComboboxOpen && (
              <div className="absolute top-full left-0 right-0 mt-1 bg-white border border-slate-200 rounded-xl shadow-lg z-50 p-2 max-h-56 overflow-y-auto">
                <div className="flex items-center gap-1.5 px-2 py-1 bg-slate-50 rounded-lg mb-1.5 border border-slate-200">
                  <Search className="h-3.5 w-3.5 text-slate-400 shrink-0" />
                  <input
                    type="text"
                    value={rasterSearchQuery}
                    onChange={(e) => setRasterSearchQuery(e.target.value)}
                    placeholder="Tìm theo tên dataset..."
                    className="w-full text-xs bg-transparent text-slate-800 focus:outline-none"
                    autoFocus
                  />
                  {rasterSearchQuery && (
                    <button
                      type="button"
                      onClick={() => setRasterSearchQuery('')}
                      className="text-slate-400 hover:text-slate-600"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  )}
                </div>

                <button
                  type="button"
                  onClick={() => {
                    setSelectedRasterLayer(null);
                    setIsRasterComboboxOpen(false);
                  }}
                  className={`w-full text-left px-2 py-1.5 text-xs rounded-lg transition-colors flex items-center justify-between ${
                    !selectedRasterLayer
                      ? 'font-bold text-emerald-800 bg-emerald-50'
                      : 'text-slate-600 hover:bg-slate-100'
                  }`}
                >
                  <span>Không sử dụng lớp nền (Mặc định)</span>
                  {!selectedRasterLayer && <Check className="h-3 w-3 text-emerald-600" />}
                </button>

                {isRasterLayersLoading && (
                  <div className="flex items-center justify-center py-3 text-slate-400 text-xs gap-1.5">
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-emerald-600" />
                    <span>Đang nạp dataset...</span>
                  </div>
                )}

                {!isRasterLayersLoading && filteredRasterLayers.length === 0 && (
                  <div className="py-2.5 text-center text-slate-400 text-xs">
                    Không tìm thấy dataset raster phù hợp
                  </div>
                )}

                {filteredRasterLayers.map((layer) => {
                  const isSelected = selectedRasterLayer?.id === layer.id;
                  return (
                    <button
                      key={layer.id}
                      type="button"
                      onClick={() => {
                        setSelectedRasterLayer(layer);
                        setIsRasterComboboxOpen(false);
                      }}
                      className={`w-full text-left px-2 py-1.5 text-xs rounded-lg transition-colors flex items-center justify-between gap-1.5 ${
                        isSelected
                          ? 'font-bold text-emerald-800 bg-emerald-50'
                          : 'text-slate-700 hover:bg-slate-100'
                      }`}
                    >
                      <div className="truncate flex flex-col">
                        <span className="truncate">{layer.title}</span>
                        <span className="text-[10px] text-slate-400 font-mono truncate">{layer.name}</span>
                      </div>
                      <span className="text-[9px] px-1 py-0.5 rounded bg-slate-100 text-slate-500 font-mono shrink-0">
                        TIF
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Slider độ mờ đục (Opacity) */}
          {selectedRasterLayer && (
            <div className="mt-2 p-2 bg-slate-50/80 rounded-xl border border-slate-200/80">
              <div className="flex items-center justify-between text-[10px] font-semibold text-slate-700 mb-1">
                <span>Độ mờ đục lớp nền</span>
                <span className="font-mono text-emerald-700 font-bold">{Math.round(rasterOpacity * 100)}%</span>
              </div>
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                value={Math.round(rasterOpacity * 100)}
                onChange={(e) => setRasterOpacity(parseInt(e.target.value, 10) / 100)}
                className="w-full h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer accent-emerald-600"
              />
            </div>
          )}
        </div>
        )}

        {/* 5. Phạm vi không gian: preset nhanh + đơn vị hành chính (tỉnh/thành) */}
        <div>
          <label className="text-[11px] font-semibold text-slate-700 mb-1.5 flex items-center gap-1.5">
            <MapPin className="h-3 w-3 text-slate-500" />
            <span>Phạm vi không gian</span>
          </label>
          <div className="grid grid-cols-3 gap-1.5">
            {SPATIAL_PRESETS.map((preset) => {
              const active = isPresetActive(preset);
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => handleApplyScope(preset.scope)}
                  className={`px-2 py-1.5 rounded-xl border text-[11px] font-semibold text-center transition-all ${
                    active
                      ? 'bg-blue-50 border-blue-300 text-blue-800 shadow-sm font-bold'
                      : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-50 hover:text-slate-900'
                  }`}
                  title={preset.label}
                >
                  <span>{preset.shortLabel}</span>
                </button>
              );
            })}
          </div>

          {/* Lọc theo ranh giới tỉnh/thành: server kiểm điểm nằm trong đa giác, không chỉ trong hộp bao */}
          <label className="mt-2.5 mb-1 block text-[10px] font-semibold text-slate-500 uppercase tracking-wide">
            Đơn vị hành chính
          </label>
          <select
            value={filters.province ?? ''}
            onChange={(e) =>
              handleApplyScope(e.target.value ? { province: e.target.value } : { province: undefined })
            }
            disabled={sortedProvinces.length === 0}
            className="w-full px-2.5 py-1.5 rounded-xl border border-slate-200 bg-white text-xs font-medium text-slate-700 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
            aria-label="Lọc theo tỉnh/thành"
          >
            <option value="">
              {sortedProvinces.length === 0 ? 'Đang tải ranh giới…' : 'Không lọc theo tỉnh/thành'}
            </option>
            {sortedProvinces.map((p) => (
              <option key={p.properties.code} value={p.properties.code}>
                {p.properties.name}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* ============================================================ */}
      {/* TIER 2: ADVANCED FILTERS ("Bộ lọc chuyên sâu")              */}
      {/* ============================================================ */}
      <div className="border-t border-slate-100 pt-3 flex flex-col gap-3">
        {/* Expand/Collapse Button for Advanced Tier */}
        <button
          type="button"
          onClick={() => setIsAdvancedOpen(!isAdvancedOpen)}
          className="w-full flex items-center justify-between px-3 py-2 rounded-xl bg-slate-50 hover:bg-slate-100/90 border border-slate-200/90 text-xs font-semibold text-slate-700 transition-colors group"
          aria-expanded={isAdvancedOpen}
        >
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="h-3.5 w-3.5 text-emerald-600 group-hover:rotate-12 transition-transform" />
            <span className="font-bold text-slate-800">Bộ lọc chuyên sâu</span>
            {advancedFiltersActiveCount > 0 && (
              <span className="px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-emerald-100 text-emerald-800 border border-emerald-200">
                {advancedFiltersActiveCount}
              </span>
            )}
          </div>
          {isAdvancedOpen ? (
            <ChevronUp className="h-4 w-4 text-slate-500" />
          ) : (
            <ChevronDown className="h-4 w-4 text-slate-500" />
          )}
        </button>

        {/* Expandable Advanced Content */}
        {isAdvancedOpen && (
          <div className="flex flex-col gap-3.5 pt-1 animate-in fade-in-50 duration-200">
            {/* 2. XCO2 Range Filter (390 - 440 ppm) */}
            <div>
              <div className="flex items-center justify-between text-[11px] font-semibold text-slate-700 mb-1.5">
                <span className="flex items-center gap-1.5">
                  <Gauge className="h-3 w-3 text-slate-500" />
                  <span>Dải nồng độ XCO2</span>
                </span>
                <span className="font-mono text-emerald-700 font-bold text-[10px]">
                  {filters.min_xco2 ?? 390} – {filters.max_xco2 ?? 440} ppm
                </span>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <span className="text-[10px] text-slate-500 block mb-0.5">Tối thiểu (Min)</span>
                  <input
                    type="number"
                    min={360}
                    max={filters.max_xco2 ?? 440}
                    step={1}
                    key={`min-${filters.min_xco2 ?? 390}`}
                    defaultValue={filters.min_xco2 ?? 390}
                    onBlur={(e) => {
                      const val = parseFloat(e.target.value);
                      if (!isNaN(val) && val !== filters.min_xco2) setFilters({ min_xco2: val });
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        const val = parseFloat((e.target as HTMLInputElement).value);
                        if (!isNaN(val) && val !== filters.min_xco2) setFilters({ min_xco2: val });
                      }
                    }}
                    className="w-full px-2 py-1 text-xs rounded-lg border border-slate-200 bg-white font-mono text-slate-800 focus:outline-none focus:border-emerald-500"
                    placeholder="390"
                  />
                </div>
                <div>
                  <span className="text-[10px] text-slate-500 block mb-0.5">Tối đa (Max)</span>
                  <input
                    type="number"
                    min={filters.min_xco2 ?? 390}
                    max={480}
                    step={1}
                    key={`max-${filters.max_xco2 ?? 440}`}
                    defaultValue={filters.max_xco2 ?? 440}
                    onBlur={(e) => {
                      const val = parseFloat(e.target.value);
                      if (!isNaN(val) && val !== filters.max_xco2) setFilters({ max_xco2: val });
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        const val = parseFloat((e.target as HTMLInputElement).value);
                        if (!isNaN(val) && val !== filters.max_xco2) setFilters({ max_xco2: val });
                      }
                    }}
                    className="w-full px-2 py-1 text-xs rounded-lg border border-slate-200 bg-white font-mono text-slate-800 focus:outline-none focus:border-emerald-500"
                    placeholder="440"
                  />
                </div>
              </div>
            </div>

            {/* 3. Station Buffer Filter (25, 50, 100 km) */}
            <div>
              <div className="flex items-center justify-between text-[11px] font-semibold text-slate-700 mb-1.5">
                <span className="flex items-center gap-1.5">
                  <CircleDot className="h-3 w-3 text-slate-500" />
                  <span>Vùng đệm quanh trạm mặt đất</span>
                </span>
                <span className="font-mono text-emerald-700 font-bold text-[10px]">
                  {filters.station_radius_km ? `${filters.station_radius_km} km` : 'Tất cả'}
                </span>
              </div>
              <div className="grid grid-cols-4 gap-1">
                {STATION_BUFFER_PRESETS.map((preset) => {
                  const isSelected = filters.station_radius_km === preset.value;
                  return (
                    <button
                      key={preset.label}
                      type="button"
                      onClick={() => setFilters({ station_radius_km: preset.value })}
                      className={`px-1.5 py-1 rounded-lg text-xs font-semibold transition-all ${
                        isSelected
                          ? 'bg-emerald-600 text-white shadow-sm'
                          : 'bg-slate-100 text-slate-600 hover:bg-slate-200 hover:text-slate-800'
                      }`}
                    >
                      {preset.label}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* 4. Xuất dữ liệu theo bộ lọc */}
            <div className="pt-2 border-t border-slate-100 space-y-2">
              <div className="grid grid-cols-2 gap-2">
                {(['csv', 'geojson'] as const).map((fmt) => (
                  <button
                    key={fmt}
                    type="button"
                    onClick={() => handleExport(fmt)}
                    disabled={exporting !== null}
                    className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-600 hover:text-slate-900 text-xs font-semibold shadow-sm transition-all disabled:opacity-60"
                    title={`Tải sounding theo bộ lọc hiện tại (${fmt.toUpperCase()})`}
                  >
                    {exporting === fmt ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Download className="h-3.5 w-3.5 text-slate-500" />
                    )}
                    <span>{fmt === 'csv' ? 'Xuất CSV' : 'Xuất GeoJSON'}</span>
                  </button>
                ))}
              </div>
              {exportMsg && (
                <p className={`text-[11px] ${exportMsg.ok ? 'text-slate-500' : 'text-rose-600'}`}>{exportMsg.text}</p>
              )}
            </div>

            {/* 5. Reset Filters Button */}
            <div className="pt-2 border-t border-slate-100">
              <button
                type="button"
                onClick={handleResetFilters}
                className="w-full flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-600 hover:text-slate-900 text-xs font-semibold shadow-sm transition-all"
                title="Khôi phục mọi bộ lọc về mặc định ban đầu"
              >
                <RotateCcw className="h-3.5 w-3.5 text-slate-500" />
                <span>Đặt lại bộ lọc mặc định</span>
              </button>
            </div>
          </div>
        )}
      </div>
    </aside>
  );
};
