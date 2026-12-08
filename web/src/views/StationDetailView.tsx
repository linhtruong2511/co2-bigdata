import React, { useState, useMemo, useEffect, useRef, useCallback } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import ReactECharts from 'echarts-for-react';
import type { EChartsOption } from 'echarts-for-react';
import {
  ArrowLeft,
  MapPin,
  Activity,
  TrendingUp,
  TrendingDown,
  Clock,
  Download,
  RefreshCw,
  AlertCircle,
  Calendar,
  ChevronLeft,
  ChevronRight,
  Sparkles,
  Building2,
  Table as TableIcon,
  LineChart as LineChartIcon,
  SlidersHorizontal,
} from 'lucide-react';
import { useCo2Store } from '../store/useCo2Store.ts';
import { co2Service } from '../services/co2Api.ts';
import { apiError } from '../services/adminApi.ts';

/**
 * Nhóm hiển thị của chỉ tiêu. Tên và đơn vị lấy từ API (`parameters` của chi tiết trạm, cùng nguồn
 * với bước chuẩn hóa), chỉ khóa nhóm là của giao diện.
 */
const POLLUTANT_KEYS = new Set(['co', 'no', 'no2', 'nox', 'o3', 'so2', 'pm1', 'pm2_5', 'pm10', 'tsp']);

/** Đơn vị từ Parquet (`ug/m3`, `degC`...) sang ký hiệu hiển thị. */
const UNIT_LABELS: Record<string, string> = {
  'ug/m3': 'µg/m³',
  degC: '°C',
  deg: '°',
  'W/m2': 'W/m²',
  unknown: 'chưa rõ đơn vị',
};
const unitLabel = (u: string) => UNIT_LABELS[u] ?? u;

/**
 * Các thiết lập mốc thời gian mẫu (Quick Presets)
 */
interface DatePreset {
  id: string;
  label: string;
  fromDate: string;
  toDate: string;
}

const ALL_PRESET_ID = 'ALL';

/** "Toàn bộ" (không giới hạn ngày) + mỗi năm dương lịch mà trạm có số đo. */
function buildPresets(startIso?: string | null, endIso?: string | null): DatePreset[] {
  const presets: DatePreset[] = [{ id: ALL_PRESET_ID, label: 'Toàn bộ', fromDate: '', toDate: '' }];
  if (!startIso || !endIso) return presets;
  const y0 = new Date(startIso).getFullYear();
  const y1 = new Date(endIso).getFullYear();
  if (isNaN(y0) || isNaN(y1)) return presets;
  for (let y = y0; y <= y1; y++) {
    presets.push({ id: `Y${y}`, label: `Năm ${y}`, fromDate: `${y}-01-01`, toDate: `${y}-12-31` });
  }
  return presets;
}

const TABLE_PAGE_SIZE = 15;

/**
 * Định dạng chuỗi thời gian ISO sang dạng hiển thị tiếng Việt ngắn gọn: DD/MM/YYYY HH:mm
 */
function formatVietnameseDateTime(isoStr?: string | null): string {
  if (!isoStr) return '--';
  try {
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return isoStr;
    const day = String(d.getDate()).padStart(2, '0');
    const month = String(d.getMonth() + 1).padStart(2, '0');
    const year = d.getFullYear();
    const hours = String(d.getHours()).padStart(2, '0');
    const minutes = String(d.getMinutes()).padStart(2, '0');
    return `${day}/${month}/${year} ${hours}:${minutes}`;
  } catch {
    return isoStr;
  }
}

export const StationDetailView: React.FC = () => {
  const { stationCode } = useParams<{ stationCode: string }>();
  const navigate = useNavigate();
  const [isExporting, setIsExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const selectedStationCode = useCo2Store((state) => state.selectedStationCode);
  const selectedStationDetail = useCo2Store((state) => state.selectedStationDetail);
  const selectedStationMeasurements = useCo2Store((state) => state.selectedStationMeasurements);
  const isStationDetailLoading = useCo2Store((state) => state.isStationDetailLoading);
  const clearSelectedStation = useCo2Store((state) => state.clearSelectedStation);
  const selectStation = useCo2Store((state) => state.selectStation);
  const fetchStationMeasurements = useCo2Store((state) => state.fetchStationMeasurements);

  // Điều hướng quay lại danh sách trạm quan trắc
  const handleBackToStations = useCallback(() => {
    clearSelectedStation();
    navigate('/stations');
  }, [clearSelectedStation, navigate]);

  // Lựa chọn thông số quan trắc được người dùng click thủ công (nếu chưa chọn, tự suy từ detail)
  const [userSelectedParam, setUserSelectedParam] = useState<string | null>(null);

  // Suy ra thông số hiệu lực hiện tại mà không cần gọi setState trong effect
  const activeParamKey = useMemo(() => {
    if (userSelectedParam) return userSelectedParam;
    const available = selectedStationDetail?.available_parameters;
    if (available && available.length > 0) return available[0];
    return 'co';
  }, [userSelectedParam, selectedStationDetail?.available_parameters]);

  // Bộ lọc thời gian (rỗng = không giới hạn)
  const [activePresetId, setActivePresetId] = useState<string>(ALL_PRESET_ID);
  const [customFromDate, setCustomFromDate] = useState<string>('');
  const [customToDate, setCustomToDate] = useState<string>('');
  const [isUpdatingMeasurements, setIsUpdatingMeasurements] = useState<boolean>(false);

  // Phân trang bảng telemetry theo giờ
  const [tablePage, setTablePage] = useState<number>(1);

  // Tham chiếu ECharts instance để auto-resize
  const echartsRef = useRef<any>(null);

  // Tự động load dữ liệu chi tiết trạm nếu truy cập thẳng bằng URL hoặc mã trạm thay đổi
  useEffect(() => {
    const targetCode = stationCode || selectedStationCode;
    if (!targetCode) return;

    if (
      (!selectedStationDetail || selectedStationCode !== targetCode) &&
      !isStationDetailLoading
    ) {
      selectStation(targetCode);
    }
  }, [
    stationCode,
    selectedStationCode,
    selectedStationDetail,
    isStationDetailLoading,
    selectStation,
  ]);

  // Hàm tải dữ liệu quan trắc khi người dùng đổi thông số hoặc khoảng thời gian
  const handleQueryMeasurements = useCallback(
    async (param: string, from?: string, to?: string) => {
      const targetCode = stationCode || selectedStationCode;
      if (!targetCode) return;
      setIsUpdatingMeasurements(true);
      try {
        await fetchStationMeasurements(targetCode, {
          parameter: param,
          from_date: from || customFromDate,
          to_date: to || customToDate,
        });
        setTablePage(1);
      } finally {
        setIsUpdatingMeasurements(false);
      }
    },
    [stationCode, selectedStationCode, fetchStationMeasurements, customFromDate, customToDate]
  );

  // Đổi thông số đo
  const handleSelectParam = (paramKey: string) => {
    setUserSelectedParam(paramKey);
    handleQueryMeasurements(paramKey, customFromDate, customToDate);
  };

  // Chọn Date Preset
  const handleSelectPreset = (preset: DatePreset) => {
    setActivePresetId(preset.id);
    setCustomFromDate(preset.fromDate);
    setCustomToDate(preset.toDate);
    handleQueryMeasurements(activeParamKey, preset.fromDate, preset.toDate);
  };

  // Áp dụng bộ lọc ngày tùy chỉnh
  const handleApplyCustomDates = (e: React.FormEvent) => {
    e.preventDefault();
    setActivePresetId('CUSTOM');
    handleQueryMeasurements(activeParamKey, customFromDate, customToDate);
  };

  // Làm mới chuỗi dữ liệu hiện tại
  const handleRefreshCurrent = () => {
    handleQueryMeasurements(activeParamKey, customFromDate, customToDate);
  };

  // Auto-resize chart khi thay đổi kích thước cửa sổ
  useEffect(() => {
    const handleResize = () => {
      if (echartsRef.current) {
        const instance = echartsRef.current.getEchartsInstance?.();
        instance?.resize();
      }
    };
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  // Các chỉ tiêu trạm có số đo (tên/đơn vị từ API), chia nhóm để hiển thị
  const parameterGroups = useMemo(() => {
    const params = selectedStationDetail?.parameters ?? [];
    return {
      pollutant: params.filter((p) => POLLUTANT_KEYS.has(p.key)),
      meteorological: params.filter((p) => !POLLUTANT_KEYS.has(p.key)),
    };
  }, [selectedStationDetail?.parameters]);

  const presets = useMemo(
    () => buildPresets(selectedStationDetail?.start_time, selectedStationDetail?.latest_time),
    [selectedStationDetail?.start_time, selectedStationDetail?.latest_time]
  );

  // Lấy đơn vị và tên thông số đo hiện tại
  const currentParamMeta = useMemo(() => {
    const fromApi = selectedStationMeasurements?.parameter;
    const meta =
      fromApi && fromApi.key === activeParamKey
        ? fromApi
        : selectedStationDetail?.parameters.find((p) => p.key === activeParamKey);
    return {
      key: activeParamKey,
      name: meta ? meta.name : activeParamKey.toUpperCase(),
      unit: meta ? unitLabel(meta.unit) : 'đơn vị',
    };
  }, [selectedStationMeasurements, selectedStationDetail?.parameters, activeParamKey]);

  // Cấu hình ECharts line chart
  const chartOption = useMemo<EChartsOption | null>(() => {
    if (!selectedStationMeasurements) return null;
    const { timeseries, kpis } = selectedStationMeasurements;
    if (!timeseries || timeseries.length === 0) return null;

    const unit = currentParamMeta.unit;
    const paramName = currentParamMeta.name;

    const xData: string[] = [];
    const yData: (number | null)[] = [];

    timeseries.forEach(([t, val]) => {
      xData.push(t);
      yData.push(val !== null && val !== undefined ? Number(val) : null);
    });

    const avgVal = kpis?.mean ?? 0;

    return {
      backgroundColor: 'transparent',
      animationDuration: 400,
      tooltip: {
        trigger: 'axis',
        axisPointer: {
          type: 'cross',
          lineStyle: {
            color: '#059669',
            type: 'dashed',
            width: 1,
          },
          crossStyle: {
            color: '#94a3b8',
          },
        },
        backgroundColor: 'rgba(255, 255, 255, 0.98)',
        borderColor: '#e2e8f0',
        borderWidth: 1,
        padding: [10, 14],
        textStyle: {
          color: '#0f172a',
          fontSize: 12,
        },
        extraCssText: 'box-shadow: 0 10px 25px -5px rgba(15, 23, 42, 0.12); border-radius: 12px;',
        formatter: (params: any) => {
          if (!params || !params.length) return '';
          const item = params[0];
          const rawTime = xData[item.dataIndex] || '';
          const formattedTime = formatVietnameseDateTime(rawTime);
          const val = item.value;
          const valDisplay =
            val !== null && val !== undefined
              ? `${Number(val).toFixed(2)} ${unit}`
              : '<span style="color: #94a3b8; font-style: italic;">Không có số liệu</span>';

          return `
            <div style="font-weight: 600; font-size: 12px; color: #1e293b; border-bottom: 1px solid #f1f5f9; padding-bottom: 6px; margin-bottom: 6px;">
              <span>${formattedTime}</span>
            </div>
            <div style="display: flex; align-items: center; justify-content: space-between; gap: 16px; font-size: 12px;">
              <span style="color: #64748b; display: flex; align-items: center; gap: 6px;">
                <span style="display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #059669;"></span>
                <span>${paramName}</span>
              </span>
              <span style="font-family: monospace; font-weight: 700; color: #059669;">
                ${valDisplay}
              </span>
            </div>
          `;
        },
      },
      grid: {
        top: 28,
        right: 25,
        bottom: 64,
        left: 55,
        containLabel: false,
      },
      dataZoom: [
        {
          type: 'slider',
          bottom: 10,
          height: 24,
          borderColor: '#e2e8f0',
          fillerColor: 'rgba(5, 150, 105, 0.15)',
          handleStyle: {
            color: '#059669',
            borderColor: '#ffffff',
            borderWidth: 1.5,
          },
          dataBackground: {
            lineStyle: { color: '#10b981', width: 1 },
            areaStyle: { color: 'rgba(16, 185, 129, 0.18)' },
          },
          selectedDataBackground: {
            lineStyle: { color: '#059669', width: 1.5 },
            areaStyle: { color: 'rgba(5, 150, 105, 0.35)' },
          },
          textStyle: {
            color: '#64748b',
            fontSize: 10,
          },
        },
        {
          type: 'inside',
        },
      ],
      xAxis: {
        type: 'category',
        data: xData,
        boundaryGap: false,
        axisLine: {
          lineStyle: { color: '#e2e8f0' },
        },
        axisTick: { show: false },
        axisLabel: {
          color: '#64748b',
          fontSize: 10,
          interval: 'auto',
          hideOverlap: true,
          formatter: (val: string) => {
            try {
              const d = new Date(val);
              if (isNaN(d.getTime())) return val;
              const mo = String(d.getMonth() + 1).padStart(2, '0');
              const day = String(d.getDate()).padStart(2, '0');
              const hr = String(d.getHours()).padStart(2, '0');
              return `${day}/${mo} ${hr}h`;
            } catch {
              return val;
            }
          },
        },
      },
      yAxis: {
        type: 'value',
        scale: true,
        splitLine: {
          lineStyle: { color: '#f1f5f9', type: 'dashed' },
        },
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: '#64748b',
          fontSize: 10,
          formatter: (val: number) => `${val.toFixed(1)} ${unit}`,
        },
      },
      series: [
        {
          name: paramName,
          type: 'line',
          smooth: 0.25,
          connectNulls: true,
          showSymbol: false,
          symbolSize: 4,
          itemStyle: {
            color: '#059669',
            borderColor: '#ffffff',
            borderWidth: 1.5,
          },
          lineStyle: {
            width: 2.2,
            color: '#059669',
          },
          areaStyle: {
            color: {
              type: 'linear',
              x: 0,
              y: 0,
              x2: 0,
              y2: 1,
              colorStops: [
                { offset: 0, color: 'rgba(5, 150, 105, 0.28)' },
                { offset: 1, color: 'rgba(5, 150, 105, 0.01)' },
              ],
            },
          },
          markLine: {
            symbol: ['none', 'none'],
            data: [
              {
                type: 'average',
                name: 'Trung bình',
                lineStyle: {
                  color: '#ef4444',
                  type: 'dashed',
                  width: 1.5,
                },
                label: {
                  formatter: () => `TB: ${avgVal.toFixed(2)} ${unit}`,
                  position: 'end',
                  color: '#ef4444',
                  fontSize: 10,
                  fontWeight: 600,
                },
              },
            ],
          },
          data: yData,
        },
      ],
    };
  }, [selectedStationMeasurements, currentParamMeta]);

  // Dữ liệu bảng phân trang
  const rawTimeseries = selectedStationMeasurements?.timeseries;
  const totalRecords = rawTimeseries ? rawTimeseries.length : 0;
  const totalTablePages = Math.max(1, Math.ceil(totalRecords / TABLE_PAGE_SIZE));
  const safeTablePage = Math.min(tablePage, totalTablePages);
  const paginatedTimeseries = useMemo(() => {
    if (!rawTimeseries) return [];
    const startIdx = (safeTablePage - 1) * TABLE_PAGE_SIZE;
    return rawTimeseries.slice(startIdx, startIdx + TABLE_PAGE_SIZE);
  }, [rawTimeseries, safeTablePage]);

  // Loading Skeleton State khi đang tải thông tin trạm
  if (isStationDetailLoading && !selectedStationDetail) {
    return (
      <div className="flex-1 w-full h-full overflow-y-auto bg-slate-50 p-4 lg:p-6 font-sans select-none text-slate-800">
        <div className="max-w-7xl mx-auto space-y-6">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleBackToStations}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold text-slate-600 bg-white border border-slate-200 hover:bg-slate-50 shadow-xs cursor-pointer"
            >
              <ArrowLeft className="h-4 w-4" />
              <span>← Quay lại danh sách trạm</span>
            </button>
          </div>
          <div className="p-8 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col items-center justify-center space-y-3">
            <RefreshCw className="h-8 w-8 text-emerald-600 animate-spin" />
            <span className="text-sm font-semibold text-slate-700">Đang tải thông tin chi tiết trạm quan trắc...</span>
            <span className="text-xs text-slate-400">Đang tải chuỗi số đo của trạm.</span>
          </div>
        </div>
      </div>
    );
  }

  // Fallback nếu không tìm thấy trạm
  if (!selectedStationDetail) {
    return (
      <div className="flex-1 w-full h-full overflow-y-auto bg-slate-50 p-4 lg:p-6 font-sans select-none text-slate-800">
        <div className="max-w-7xl mx-auto space-y-6">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleBackToStations}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold text-slate-600 bg-white border border-slate-200 hover:bg-slate-50 shadow-xs cursor-pointer"
            >
              <ArrowLeft className="h-4 w-4" />
              <span>← Quay lại danh sách trạm</span>
            </button>
          </div>
          <div className="p-8 rounded-2xl bg-white border border-slate-200/90 shadow-xs text-center space-y-3">
            <AlertCircle className="h-10 w-10 text-amber-500 mx-auto" />
            <h3 className="text-sm font-bold text-slate-800">Không tìm thấy thông tin trạm quan trắc</h3>
            <p className="text-xs text-slate-500">Mã trạm không tồn tại hoặc cơ sở dữ liệu chưa sẵn sàng.</p>
            <button
              type="button"
              onClick={handleBackToStations}
              className="px-4 py-2 rounded-xl text-xs font-semibold text-white bg-emerald-600 hover:bg-emerald-700 cursor-pointer shadow-xs"
            >
              Quay lại danh sách trạm
            </button>
          </div>
        </div>
      </div>
    );
  }

  const kpis = selectedStationMeasurements?.kpis;
  const hasData = selectedStationDetail.has_data;
  const handleExport = async () => {
    setIsExporting(true);
    setExportError(null);
    try {
      await co2Service.downloadStationExport(selectedStationDetail.station_code);
    } catch (err) {
      setExportError(apiError(err));
    } finally {
      setIsExporting(false);
    }
  };

  return (
    <div className="flex-1 w-full h-full overflow-y-auto bg-slate-50 p-4 lg:p-6 font-sans select-none text-slate-800">
      <div className="max-w-7xl mx-auto space-y-6">
        {/* 1. Breadcrumb & Navigation Bar */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 pb-3 border-b border-slate-200">
          <div className="flex items-center gap-2 text-xs">
            <button
              type="button"
              onClick={handleBackToStations}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-100 active:bg-slate-200 shadow-xs transition-colors cursor-pointer"
            >
              <ArrowLeft className="h-3.5 w-3.5 text-slate-500" />
              <span>Quay lại danh sách trạm</span>
            </button>
            <span className="text-slate-300">/</span>
            <span className="text-slate-500 font-medium">Trạm quan trắc mặt đất</span>
            <span className="text-slate-300">/</span>
            <span className="font-bold text-slate-900 truncate max-w-[280px]">
              {selectedStationDetail.name}
            </span>
          </div>

          {/* Nút thao tác nhanh phía trên (Làm mới & Xuất CSV) */}
          <div className="flex items-center gap-2 self-start sm:self-auto">
            {hasData && (
              <button
                type="button"
                onClick={handleExport}
                disabled={isExporting}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold text-white bg-emerald-600 hover:bg-emerald-700 active:bg-emerald-800 shadow-xs transition-colors cursor-pointer disabled:opacity-60"
                title="Tải chuỗi số liệu định dạng CSV"
              >
                <Download className="h-3.5 w-3.5" />
                <span>{isExporting ? 'Đang xuất...' : 'Xuất CSV'}</span>
              </button>
            )}
            <button
              type="button"
              onClick={handleRefreshCurrent}
              disabled={isUpdatingMeasurements}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 active:bg-slate-100 shadow-xs transition-colors cursor-pointer disabled:opacity-50"
              title="Làm mới dữ liệu telemetry"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 text-slate-500 ${isUpdatingMeasurements ? 'animate-spin text-emerald-600' : ''}`}
              />
              <span>{isUpdatingMeasurements ? 'Đang cập nhật...' : 'Làm mới'}</span>
            </button>
          </div>
        </div>

        {/* 2. Station Header Card */}
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-xs p-5 space-y-4">
          <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-xs font-bold px-2 py-0.5 rounded-md bg-slate-100 text-slate-700 border border-slate-200">
                  {selectedStationDetail.station_code}
                </span>
                <span
                  className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold ${
                    selectedStationDetail.active
                      ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                      : 'bg-slate-100 text-slate-600 border border-slate-200'
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      selectedStationDetail.active ? 'bg-emerald-500' : 'bg-slate-400'
                    }`}
                  />
                  <span>{selectedStationDetail.active ? 'Đang hoạt động' : 'Tạm dừng'}</span>
                </span>
                <span
                  className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold ${
                    hasData
                      ? 'bg-emerald-100 text-emerald-800 border border-emerald-200'
                      : 'bg-amber-50 text-amber-700 border border-amber-200'
                  }`}
                >
                  {hasData ? <Sparkles className="h-3 w-3 text-emerald-600" /> : <Clock className="h-3 w-3 text-amber-500" />}
                  <span>{hasData ? 'Có chuỗi số liệu đo' : 'Chưa có số đo'}</span>
                </span>
              </div>
              <h1 className="text-xl font-bold text-slate-900 tracking-tight leading-snug">
                {selectedStationDetail.name}
              </h1>
              <div className="flex items-center gap-1.5 text-xs text-slate-500">
                <Building2 className="h-3.5 w-3.5 text-slate-400 shrink-0" />
                <span className="line-clamp-1">{selectedStationDetail.address || 'Chưa có thông tin địa chỉ chi tiết'}</span>
              </div>
            </div>

            {/* Quick Metadata Badges */}
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 text-xs bg-slate-50/80 p-3 rounded-xl border border-slate-100 self-stretch lg:self-auto">
              <div>
                <span className="text-[10px] text-slate-400 uppercase font-semibold tracking-wider block">Tọa độ địa lý</span>
                <span className="font-mono font-medium text-slate-700 flex items-center gap-1 mt-0.5">
                  <MapPin className="h-3 w-3 text-emerald-600" />
                  <span>
                    {selectedStationDetail.latitude != null && selectedStationDetail.longitude != null
                      ? `${selectedStationDetail.latitude.toFixed(4)}°N, ${selectedStationDetail.longitude.toFixed(4)}°E`
                      : 'Chưa có tọa độ hợp lệ'}
                  </span>
                </span>
              </div>
              <div>
                <span className="text-[10px] text-slate-400 uppercase font-semibold tracking-wider block">Số bản ghi đo</span>
                <span className="font-bold text-emerald-700 mt-0.5 block">
                  {selectedStationDetail.records_count !== undefined && selectedStationDetail.records_count !== null
                    ? `${selectedStationDetail.records_count.toLocaleString()} bản ghi`
                    : '0 bản ghi'}
                </span>
              </div>
              <div className="col-span-2 sm:col-span-1">
                <span className="text-[10px] text-slate-400 uppercase font-semibold tracking-wider block">Bản ghi gần nhất</span>
                <span className="font-medium text-slate-700 mt-0.5 block">
                  {formatVietnameseDateTime(selectedStationDetail.latest_time)}
                </span>
              </div>
            </div>
          </div>
        </div>

        {/* 3. Phân nhánh hiển thị: Khi trạm CHƯA CÓ số liệu đo (has_data === false) */}
        {!hasData ? (
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-xs p-8 text-center space-y-4">
            <div className="w-16 h-16 rounded-2xl bg-amber-50 text-amber-600 border border-amber-100 flex items-center justify-center mx-auto shadow-xs">
              <Clock className="h-8 w-8 animate-pulse" />
            </div>
            <div className="max-w-xl mx-auto space-y-2">
              <h2 className="text-base font-bold text-slate-900">
                Trạm chưa có chuỗi số liệu đo chi tiết (Chờ cơ quan quan trắc đồng bộ dữ liệu)
              </h2>
              <p className="text-xs text-slate-500 leading-relaxed">
                Trạm quan trắc mặt đất này đã được ghi nhận trong danh mục giám sát mạng lưới khí tượng & môi trường quốc gia và kích hoạt vị trí không gian. Tập số liệu trạm của nền tảng được nhập một lần từ tệp CSV cố định nên trạm này hiện chưa có số đo.
              </p>
            </div>

            <div className="max-w-md mx-auto pt-2">
              <div className="bg-slate-50 rounded-xl p-4 border border-slate-200/80 text-left space-y-2 text-xs">
                <div className="flex items-center justify-between pb-2 border-b border-slate-200">
                  <span className="text-slate-500">Mã định danh trạm:</span>
                  <span className="font-mono font-bold text-slate-800">{selectedStationDetail.station_code}</span>
                </div>
                <div className="flex items-center justify-between pb-2 border-b border-slate-200">
                  <span className="text-slate-500">Tỉnh / loại trạm:</span>
                  <span className="text-slate-700">
                    {[selectedStationDetail.province, selectedStationDetail.station_type].filter(Boolean).join(' · ') || '—'}
                  </span>
                </div>
                <div className="flex items-center justify-between pb-2 border-b border-slate-200">
                  <span className="text-slate-500">Tọa độ mặt đất:</span>
                  <span className="font-mono text-slate-700">
                    {selectedStationDetail.latitude != null && selectedStationDetail.longitude != null
                      ? `${selectedStationDetail.latitude.toFixed(4)}°N, ${selectedStationDetail.longitude.toFixed(4)}°E`
                      : 'Chưa có tọa độ hợp lệ'}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-500">Số đo:</span>
                  <span className="font-semibold text-amber-600">Chưa có trong tập dữ liệu đã nhập</span>
                </div>
              </div>
            </div>
          </div>
        ) : (
          /* 4. Khi trạm ĐÃ CÓ số liệu đo (has_data === true): Controls, KPIs, ECharts & Telemetry Table */
          <div className="space-y-6">
            {/* Filter Toolbar: Grouped Parameter Selector + Date Presets + Custom Date Pickers */}
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-xs p-4 space-y-4">
              <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
                {/* Parameter Grouped Select */}
                <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                  <label htmlFor="param-select" className="text-xs font-bold text-slate-700 flex items-center gap-1.5 shrink-0">
                    <SlidersHorizontal className="h-4 w-4 text-emerald-600" />
                    <span>Thông số quan trắc:</span>
                  </label>
                  <select
                    id="param-select"
                    value={activeParamKey}
                    onChange={(e) => handleSelectParam(e.target.value)}
                    className="px-3 py-2 rounded-xl border border-slate-200 bg-slate-50 text-xs font-semibold text-slate-800 focus:outline-none focus:ring-2 focus:ring-emerald-500/20 focus:border-emerald-500 cursor-pointer min-w-[240px]"
                  >
                    <optgroup label="Khí ô nhiễm & Nhà kính">
                      {parameterGroups.pollutant.map((param) => (
                        <option key={param.key} value={param.key}>
                          {param.name} ({unitLabel(param.unit)})
                        </option>
                      ))}
                    </optgroup>
                    <optgroup label="Khí tượng & Môi trường">
                      {parameterGroups.meteorological.map((param) => (
                        <option key={param.key} value={param.key}>
                          {param.name} ({unitLabel(param.unit)})
                        </option>
                      ))}
                    </optgroup>
                  </select>
                </div>

                {/* Quick Date Presets */}
                <div className="flex flex-wrap items-center gap-1.5 bg-slate-100 p-1 rounded-xl text-xs">
                  {presets.map((preset) => {
                    const isActive = activePresetId === preset.id;
                    return (
                      <button
                        key={preset.id}
                        type="button"
                        onClick={() => handleSelectPreset(preset)}
                        className={`px-3 py-1.5 rounded-lg transition-colors cursor-pointer font-medium ${
                          isActive
                            ? 'bg-white text-slate-900 shadow-xs font-bold'
                            : 'text-slate-600 hover:text-slate-900'
                        }`}
                      >
                        {preset.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Custom Date Range Filter Form */}
              <form onSubmit={handleApplyCustomDates} className="pt-3 border-t border-slate-100 flex flex-wrap items-center justify-between gap-3 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-slate-500 font-medium flex items-center gap-1">
                    <Calendar className="h-3.5 w-3.5 text-slate-400" />
                    <span>Khoảng thời gian đo:</span>
                  </span>
                  <div className="flex items-center gap-1.5">
                    <input
                      type="date"
                      value={customFromDate}
                      onChange={(e) => setCustomFromDate(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-slate-200 bg-slate-50/70 text-xs text-slate-800 focus:outline-none focus:ring-1 focus:ring-emerald-500"
                    />
                    <span className="text-slate-400">đến</span>
                    <input
                      type="date"
                      value={customToDate}
                      onChange={(e) => setCustomToDate(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-slate-200 bg-slate-50/70 text-xs text-slate-800 focus:outline-none focus:ring-1 focus:ring-emerald-500"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={isUpdatingMeasurements}
                    className="px-3 py-1.5 rounded-lg text-xs font-semibold text-slate-700 bg-slate-100 hover:bg-slate-200 active:bg-slate-300 transition-colors cursor-pointer disabled:opacity-50"
                  >
                    Áp dụng lọc
                  </button>
                </div>

                <div className="text-slate-400 text-[11px] italic">
                  Đang phân tích thông số: <strong className="text-emerald-700 not-italic font-bold">{currentParamMeta.name}</strong> ({currentParamMeta.unit})
                </div>
              </form>
            </div>

            {/* 4 KPI Cards: Mean, Max, Min, Latest */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              {/* Card 1: Trung bình (Mean) */}
              <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
                <div className="flex items-center justify-between text-slate-500">
                  <span className="text-xs font-medium uppercase tracking-wider">Trung bình (Mean)</span>
                  <div className="p-1.5 rounded-lg bg-emerald-50 text-emerald-600">
                    <Activity className="h-4 w-4" />
                  </div>
                </div>
                <div className="mt-2">
                  <div className="text-2xl font-extrabold text-slate-900 tracking-tight">
                    {kpis ? `${kpis.mean.toFixed(2)}` : '--'}{' '}
                    <span className="text-xs font-medium text-slate-500">{currentParamMeta.unit}</span>
                  </div>
                  <div className="mt-1 text-xs text-slate-500">
                    {kpis ? `Độ lệch chuẩn σ: ${kpis.stddev.toFixed(2)} ${currentParamMeta.unit}` : 'Chưa có chuỗi số liệu'}
                  </div>
                </div>
              </div>

              {/* Card 2: Cực đại (Max) */}
              <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
                <div className="flex items-center justify-between text-slate-500">
                  <span className="text-xs font-medium uppercase tracking-wider">Cực đại (Max)</span>
                  <div className="p-1.5 rounded-lg bg-rose-50 text-rose-600">
                    <TrendingUp className="h-4 w-4" />
                  </div>
                </div>
                <div className="mt-2">
                  <div className="text-2xl font-extrabold text-rose-600 tracking-tight">
                    {kpis ? `${kpis.max.toFixed(2)}` : '--'}{' '}
                    <span className="text-xs font-medium text-slate-500">{currentParamMeta.unit}</span>
                  </div>
                  <div className="mt-1 text-xs text-slate-500">
                    Đỉnh cao nhất trong chu kỳ lọc
                  </div>
                </div>
              </div>

              {/* Card 3: Cực tiểu (Min) */}
              <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
                <div className="flex items-center justify-between text-slate-500">
                  <span className="text-xs font-medium uppercase tracking-wider">Cực tiểu (Min)</span>
                  <div className="p-1.5 rounded-lg bg-blue-50 text-blue-600">
                    <TrendingDown className="h-4 w-4" />
                  </div>
                </div>
                <div className="mt-2">
                  <div className="text-2xl font-extrabold text-blue-600 tracking-tight">
                    {kpis ? `${kpis.min.toFixed(2)}` : '--'}{' '}
                    <span className="text-xs font-medium text-slate-500">{currentParamMeta.unit}</span>
                  </div>
                  <div className="mt-1 text-xs text-slate-500">
                    Mức thấp nhất trong chu kỳ lọc
                  </div>
                </div>
              </div>

              {/* Card 4: Giá trị gần nhất (Latest) */}
              <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
                <div className="flex items-center justify-between text-slate-500">
                  <span className="text-xs font-medium uppercase tracking-wider">Giá trị gần nhất</span>
                  <div className="p-1.5 rounded-lg bg-amber-50 text-amber-600">
                    <Clock className="h-4 w-4" />
                  </div>
                </div>
                <div className="mt-2">
                  <div className="text-2xl font-extrabold text-slate-900 tracking-tight">
                    {kpis && kpis.latest !== null && kpis.latest !== undefined
                      ? `${Number(kpis.latest).toFixed(2)}`
                      : '--'}{' '}
                    <span className="text-xs font-medium text-slate-500">{currentParamMeta.unit}</span>
                  </div>
                  <div className="mt-1 text-xs text-slate-500">
                    {kpis ? `Tổng: ${kpis.total_records.toLocaleString()} bản ghi` : 'Bản ghi quan trắc gần nhất'}
                  </div>
                </div>
              </div>
            </div>

            {/* Apache ECharts Time-Series Visualizer */}
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-xs p-5 space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                <div>
                  <h3 className="text-sm font-bold text-slate-900 flex items-center gap-2">
                    <LineChartIcon className="h-4 w-4 text-emerald-600" />
                    <span>Đồ thị diễn biến thời gian: {currentParamMeta.name}</span>
                  </h3>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Chuỗi số liệu quan trắc liên tục với đường trung bình tham chiếu (đỏ đứt nét) và thanh trượt thu phóng (DataZoom).
                    {selectedStationMeasurements?.resolution === 'daily' &&
                      ' Khoảng thời gian dài nên chuỗi được gộp thành trung bình theo ngày (giờ địa phương); chọn một khoảng ngắn (dưới 60 ngày) để xem từng giờ.'}
                    {' '}Giá trị bị loại bởi kiểm soát chất lượng (qc_flag 2) không được hiển thị.
                  </p>
                </div>
                <div className="text-xs text-slate-500 flex items-center gap-3">
                  <span className="flex items-center gap-1.5">
                    <span className="h-2.5 w-2.5 rounded-full bg-emerald-600" />
                    <span>Giá trị đo ({currentParamMeta.unit})</span>
                  </span>
                  <span className="flex items-center gap-1.5">
                    <span className="h-0.5 w-3 bg-rose-500" />
                    <span>Trung bình ({kpis ? `${kpis.mean.toFixed(2)} ${currentParamMeta.unit}` : '--'})</span>
                  </span>
                </div>
              </div>

              {/* Chart Canvas */}
              <div className="w-full relative min-h-[350px]">
                {isUpdatingMeasurements ? (
                  <div className="h-[350px] w-full flex flex-col items-center justify-center bg-slate-50/70 rounded-xl border border-slate-100">
                    <RefreshCw className="h-6 w-6 text-emerald-600 animate-spin mb-2" />
                    <span className="text-xs font-semibold text-slate-700">Đang cập nhật đồ thị chuỗi thời gian...</span>
                  </div>
                ) : !chartOption ? (
                  <div className="h-[350px] w-full flex flex-col items-center justify-center bg-slate-50/70 rounded-xl border border-slate-100 text-center p-4">
                    <Calendar className="h-8 w-8 text-slate-300 mb-2" />
                    <span className="text-xs font-bold text-slate-700">Không có dữ liệu chuỗi thời gian</span>
                    <span className="text-[11px] text-slate-400 mt-1 max-w-sm">
                      Không tìm thấy bản ghi đo nào cho thông số này trong khoảng thời gian đã chọn. Vui lòng chọn khoảng thời gian khác hoặc kiểm tra lại thông số quan trắc.
                    </span>
                  </div>
                ) : (
                  <ReactECharts
                    ref={echartsRef}
                    option={chartOption}
                    style={{ height: '360px', width: '100%' }}
                    notMerge={true}
                    lazyUpdate={true}
                  />
                )}
              </div>
            </div>

            {/* Hourly Telemetry Measurement Table with Pagination */}
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-xs overflow-hidden">
              <div className="p-4 border-b border-slate-200 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <div>
                  <h3 className="text-sm font-bold text-slate-900 flex items-center gap-2">
                    <TableIcon className="h-4 w-4 text-emerald-600" />
                    <span>Bảng số liệu quan trắc chi tiết theo giờ</span>
                  </h3>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Hiển thị các giá trị đo thực tế theo từng mốc thời gian tại trạm.
                  </p>
                </div>

                <div className="flex items-center gap-2">
                  {exportError && <span className="text-xs text-rose-600">{exportError}</span>}
                  <button
                    type="button"
                    onClick={handleExport}
                    disabled={isExporting}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 shadow-xs transition-colors cursor-pointer disabled:opacity-60"
                  >
                    <Download className="h-3.5 w-3.5 text-slate-500" />
                    <span>{isExporting ? 'Đang xuất...' : 'Xuất CSV toàn bộ số đo của trạm'}</span>
                  </button>
                </div>
              </div>

              {/* Data Table */}
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="bg-slate-50/80 border-b border-slate-200 text-slate-600 font-semibold">
                      <th className="py-3 px-4 w-16">#</th>
                      <th className="py-3 px-4 w-48">Thời gian quan trắc</th>
                      <th className="py-3 px-4">Thông số đo</th>
                      <th className="py-3 px-4 text-right w-44">Giá trị ({currentParamMeta.unit})</th>
                      <th className="py-3 px-4 text-center w-36">Đánh giá so với TB</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 font-medium text-slate-700">
                    {paginatedTimeseries.length === 0 ? (
                      <tr>
                        <td colSpan={5} className="py-10 text-center text-slate-400">
                          Chưa có bản ghi đo nào trong khoảng thời gian đã chọn.
                        </td>
                      </tr>
                    ) : (
                      paginatedTimeseries.map(([timeIso, val], idx) => {
                        const globalIndex = (safeTablePage - 1) * TABLE_PAGE_SIZE + idx + 1;
                        const numVal = val !== null && val !== undefined ? Number(val) : null;
                        const avgVal = kpis?.mean ?? 0;

                        return (
                          <tr key={timeIso} className="hover:bg-slate-50/70 transition-colors">
                            <td className="py-2.5 px-4 text-slate-400 font-mono text-[11px]">
                              {globalIndex}
                            </td>
                            <td className="py-2.5 px-4 font-mono text-[11px] text-slate-800">
                              {formatVietnameseDateTime(timeIso)}
                            </td>
                            <td className="py-2.5 px-4 font-semibold text-slate-900">
                              {currentParamMeta.name}
                            </td>
                            <td className="py-2.5 px-4 text-right font-mono font-bold text-slate-900">
                              {numVal !== null ? (
                                <span>{numVal.toFixed(2)}</span>
                              ) : (
                                <span className="text-slate-400 font-normal italic">--</span>
                              )}
                            </td>
                            <td className="py-2.5 px-4 text-center">
                              {numVal === null ? (
                                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-medium bg-slate-100 text-slate-500">
                                  Thiếu dữ liệu
                                </span>
                              ) : numVal > avgVal * 1.15 ? (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-rose-50 text-rose-700 border border-rose-200">
                                  <span>Cao hơn TB</span>
                                </span>
                              ) : numVal < avgVal * 0.85 ? (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-blue-50 text-blue-700 border border-blue-200">
                                  <span>Thấp hơn TB</span>
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
                                  <span>Tương đương TB</span>
                                </span>
                              )}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>

              {/* Pagination Controls */}
              {totalRecords > TABLE_PAGE_SIZE && (
                <div className="p-3 border-t border-slate-200 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-slate-500">
                  <div>
                    Hiển thị{' '}
                    <strong className="text-slate-800">
                      {(safeTablePage - 1) * TABLE_PAGE_SIZE + 1} -{' '}
                      {Math.min(safeTablePage * TABLE_PAGE_SIZE, totalRecords)}
                    </strong>{' '}
                    trong tổng số <strong className="text-slate-800">{totalRecords.toLocaleString()}</strong> bản ghi
                  </div>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setTablePage((p) => Math.max(1, p - 1))}
                      disabled={safeTablePage === 1}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-40 disabled:hover:bg-white text-slate-700 transition-colors cursor-pointer"
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                      <span>Trang trước</span>
                    </button>
                    <span className="font-semibold text-slate-700 px-2">
                      {safeTablePage} / {totalTablePages}
                    </span>
                    <button
                      type="button"
                      onClick={() => setTablePage((p) => Math.min(totalTablePages, p + 1))}
                      disabled={safeTablePage === totalTablePages}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-40 disabled:hover:bg-white text-slate-700 transition-colors cursor-pointer"
                    >
                      <span>Trang sau</span>
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
