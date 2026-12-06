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

/**
 * Định nghĩa danh mục các thông số quan trắc được nhóm logic
 */
interface ParameterDef {
  key: string;
  name: string;
  unit: string;
  group: 'pollutant' | 'meteorological';
}

const PARAMETER_CATALOG: ParameterDef[] = [
  // Khí ô nhiễm & Khí nhà kính
  { key: 'co', name: 'Carbon Monoxide (CO)', unit: 'µg/m³', group: 'pollutant' },
  { key: 'pm2_5', name: 'Bụi mịn PM2.5', unit: 'µg/m³', group: 'pollutant' },
  { key: 'pm10', name: 'Bụi mịn PM10', unit: 'µg/m³', group: 'pollutant' },
  { key: 'no2', name: 'Nitrogen Dioxide (NO2)', unit: 'µg/m³', group: 'pollutant' },
  { key: 'o3', name: 'Ozone (O3)', unit: 'µg/m³', group: 'pollutant' },
  { key: 'so2', name: 'Sulfur Dioxide (SO2)', unit: 'µg/m³', group: 'pollutant' },
  { key: 'tsp', name: 'Tổng bụi lơ lửng (TSP)', unit: 'µg/m³', group: 'pollutant' },
  { key: 'no', name: 'Nitrogen Oxide (NO)', unit: 'µg/m³', group: 'pollutant' },
  { key: 'nox', name: 'Oxit Nitơ (NOx)', unit: 'ppb', group: 'pollutant' },
  { key: 'pm1', name: 'Bụi siêu mịn PM1', unit: 'µg/m³', group: 'pollutant' },

  // Khí tượng & Môi trường
  { key: 'temperature', name: 'Nhiệt độ không khí', unit: '°C', group: 'meteorological' },
  { key: 'humidity', name: 'Độ ẩm không khí', unit: '%', group: 'meteorological' },
  { key: 'pressure', name: 'Áp suất khí quyển', unit: 'hPa', group: 'meteorological' },
  { key: 'wind_speed', name: 'Tốc độ gió', unit: 'm/s', group: 'meteorological' },
  { key: 'wind_direction', name: 'Hướng gió', unit: '°', group: 'meteorological' },
  { key: 'radiation', name: 'Bức xạ mặt trời', unit: 'W/m²', group: 'meteorological' },
  { key: 'rainfall', name: 'Lượng mưa', unit: 'mm', group: 'meteorological' },
];

/**
 * Các thiết lập mốc thời gian mẫu (Quick Presets)
 */
interface DatePreset {
  id: string;
  label: string;
  fromDate: string;
  toDate: string;
}

const DATE_PRESETS: DatePreset[] = [
  { id: 'ALL_2025', label: 'Toàn bộ năm 2025', fromDate: '2025-01-01', toDate: '2025-12-31' },
  { id: 'Q1_2025', label: 'Quý 1', fromDate: '2025-01-01', toDate: '2025-03-31' },
  { id: 'Q2_2025', label: 'Quý 2', fromDate: '2025-04-01', toDate: '2025-06-30' },
  { id: 'Q3_2025', label: 'Quý 3', fromDate: '2025-07-01', toDate: '2025-09-30' },
  { id: 'Q4_2025', label: 'Quý 4', fromDate: '2025-10-01', toDate: '2025-12-31' },
];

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

  // Bộ lọc thời gian
  const [activePresetId, setActivePresetId] = useState<string>('ALL_2025');
  const [customFromDate, setCustomFromDate] = useState<string>('2025-01-01');
  const [customToDate, setCustomToDate] = useState<string>('2025-12-31');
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

  // Lấy đơn vị và tên thông số đo hiện tại
  const currentParamMeta = useMemo(() => {
    const fromApi = selectedStationMeasurements?.parameter;
    if (fromApi && fromApi.key === activeParamKey) {
      return fromApi;
    }
    const found = PARAMETER_CATALOG.find((p) => p.key === activeParamKey);
    return {
      key: activeParamKey,
      name: found ? found.name : activeParamKey.toUpperCase(),
      unit: found ? found.unit : 'đơn vị',
    };
  }, [selectedStationMeasurements, activeParamKey]);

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
            <span className="text-xs text-slate-400">Đang kết nối cơ sở dữ liệu telemetry và khởi tạo phân tích chuỗi thời gian.</span>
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
  const exportUrl = co2Service.getStationExportUrl(selectedStationDetail.station_code);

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
              {selectedStationDetail.station_name}
            </span>
          </div>

          {/* Nút thao tác nhanh phía trên (Làm mới & Xuất CSV) */}
          <div className="flex items-center gap-2 self-start sm:self-auto">
            {hasData && (
              <a
                href={exportUrl}
                download={`station_${selectedStationDetail.station_code}_measurements.csv`}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold text-white bg-emerald-600 hover:bg-emerald-700 active:bg-emerald-800 shadow-xs transition-colors cursor-pointer"
                title="Tải chuỗi số liệu định dạng CSV"
              >
                <Download className="h-3.5 w-3.5" />
                <span>Xuất CSV</span>
              </a>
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
                    selectedStationDetail.status === 0
                      ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                      : 'bg-slate-100 text-slate-600 border border-slate-200'
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      selectedStationDetail.status === 0 ? 'bg-emerald-500' : 'bg-slate-400'
                    }`}
                  />
                  <span>{selectedStationDetail.status === 0 ? 'Đang hoạt động' : 'Tạm dừng'}</span>
                </span>
                <span
                  className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold ${
                    hasData
                      ? 'bg-emerald-100 text-emerald-800 border border-emerald-200'
                      : 'bg-amber-50 text-amber-700 border border-amber-200'
                  }`}
                >
                  {hasData ? <Sparkles className="h-3 w-3 text-emerald-600" /> : <Clock className="h-3 w-3 text-amber-500" />}
                  <span>{hasData ? 'Có chuỗi số liệu đo' : 'Chờ đồng bộ dữ liệu'}</span>
                </span>
              </div>
              <h1 className="text-xl font-bold text-slate-900 tracking-tight leading-snug">
                {selectedStationDetail.station_name}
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
                    {selectedStationDetail.latitude.toFixed(4)}°N, {selectedStationDetail.longitude.toFixed(4)}°E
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
                  {formatVietnameseDateTime(selectedStationDetail.latest_time || selectedStationDetail.end_time)}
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
                Trạm quan trắc mặt đất này đã được ghi nhận trong danh mục giám sát mạng lưới khí tượng & môi trường quốc gia và kích hoạt vị trí không gian. Hiện chuỗi số liệu đo lường liên tục (telemetry) đang chờ cơ quan quản lý môi trường địa phương kết nối đường truyền dữ liệu quan trắc tự động định kỳ.
              </p>
            </div>

            <div className="max-w-md mx-auto pt-2">
              <div className="bg-slate-50 rounded-xl p-4 border border-slate-200/80 text-left space-y-2 text-xs">
                <div className="flex items-center justify-between pb-2 border-b border-slate-200">
                  <span className="text-slate-500">Mã định danh trạm:</span>
                  <span className="font-mono font-bold text-slate-800">{selectedStationDetail.station_code}</span>
                </div>
                <div className="flex items-center justify-between pb-2 border-b border-slate-200">
                  <span className="text-slate-500">Mã hệ thống nội bộ:</span>
                  <span className="font-mono text-slate-700">{selectedStationDetail.station_id || 'Chưa gán'}</span>
                </div>
                <div className="flex items-center justify-between pb-2 border-b border-slate-200">
                  <span className="text-slate-500">Tọa độ mặt đất:</span>
                  <span className="font-mono text-slate-700">
                    {selectedStationDetail.latitude.toFixed(4)}°N, {selectedStationDetail.longitude.toFixed(4)}°E
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-500">Trạng thái kết nối:</span>
                  <span className="font-semibold text-amber-600">Sẵn sàng tiếp nhận luồng IoT / CSV</span>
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
                      {PARAMETER_CATALOG.filter((p) => p.group === 'pollutant').map((param) => (
                        <option key={param.key} value={param.key}>
                          {param.name} ({param.unit})
                        </option>
                      ))}
                    </optgroup>
                    <optgroup label="Khí tượng & Môi trường">
                      {PARAMETER_CATALOG.filter((p) => p.group === 'meteorological').map((param) => (
                        <option key={param.key} value={param.key}>
                          {param.name} ({param.unit})
                        </option>
                      ))}
                    </optgroup>
                  </select>
                </div>

                {/* Quick Date Presets */}
                <div className="flex flex-wrap items-center gap-1.5 bg-slate-100 p-1 rounded-xl text-xs">
                  {DATE_PRESETS.map((preset) => {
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
                  <a
                    href={exportUrl}
                    download={`station_${selectedStationDetail.station_code}_measurements.csv`}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 shadow-xs transition-colors cursor-pointer"
                  >
                    <Download className="h-3.5 w-3.5 text-slate-500" />
                    <span>Xuất CSV toàn bộ ({totalRecords.toLocaleString()} dòng)</span>
                  </a>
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
