import React, { useMemo } from 'react';
import ReactECharts from 'echarts-for-react';
import type { EChartsOption } from 'echarts-for-react';
import { Calendar, Loader2 } from 'lucide-react';
import type { ITimeSeriesPoint } from '../../types/co2.ts';
import { SOURCE_IDS, sourceFullLabel, sourceInfo } from '../../config/sources.ts';

export interface TimeSeriesChartProps {
  timeseries?: ITimeSeriesPoint[];
  isLoading?: boolean;
  className?: string;
}

/**
 * Format nhãn chuỗi thời gian hiển thị gọn gàng trên trục X
 * VD: "2023-02" -> "T02/23"
 */
function formatPeriodAxisLabel(periodKey: string): string {
  const parts = periodKey.split('-');
  if (parts.length === 2) {
    const yearShort = parts[0].slice(-2);
    return `T${parts[1]}/${yearShort}`;
  }
  return periodKey;
}

export const TimeSeriesChart: React.FC<TimeSeriesChartProps> = ({
  timeseries = [],
  isLoading = false,
  className = '',
}) => {
  // Chuẩn hóa và tổng hợp dữ liệu theo chuỗi thời gian
  const chartOption = useMemo<EChartsOption | null>(() => {
    if (!timeseries || timeseries.length === 0) return null;

    // 1. Tập hợp các mốc thời gian YYYY-MM duy nhất và sắp xếp tăng dần
    const periodMap = new Map<string, { year: number; month: string }>();
    timeseries.forEach((pt) => {
      const m = String(pt.month).padStart(2, '0');
      const key = `${pt.year}-${m}`;
      if (!periodMap.has(key)) {
        periodMap.set(key, { year: pt.year, month: m });
      }
    });

    const sortedPeriods = Array.from(periodMap.keys()).sort();
    if (sortedPeriods.length === 0) return null;

    // 2. Nhóm điểm theo nguồn (chuẩn hóa tên: OCO2/OCO-2/oco2 cùng một nguồn); nguồn lạ giữ tên gốc
    const keyOf = (name: string) => sourceInfo(name)?.id ?? name;
    const pointLookup = new Map<string, ITimeSeriesPoint>(); // `${nguồn}_${YYYY-MM}` -> điểm
    const seen: string[] = []; // thứ tự xuất hiện trong bảng nguồn, nguồn lạ xếp cuối
    timeseries.forEach((pt) => {
      const sat = keyOf(pt.satellite);
      if (!seen.includes(sat)) seen.push(sat);
      pointLookup.set(`${sat}_${pt.year}-${String(pt.month).padStart(2, '0')}`, pt);
    });
    const order = (id: string) => {
      const i = SOURCE_IDS.indexOf(id);
      return i < 0 ? SOURCE_IDS.length : i;
    };
    seen.sort((x, y) => order(x) - order(y));

    // 3. Mỗi nguồn một chuỗi (màu/nhãn từ bảng nguồn dùng chung)
    const seriesList: any[] = [];
    const legendData: string[] = [];
    seen.forEach((sat, i) => {
      const info = sourceInfo(sat);
      const color = info?.color ?? '#475569';
      const name = sourceFullLabel(sat);
      legendData.push(name);
      seriesList.push({
        name,
        type: 'line',
        smooth: 0.3,
        connectNulls: true,
        symbol: ['circle', 'diamond', 'triangle', 'rect', 'roundRect'][i % 5],
        symbolSize: 6,
        showSymbol: true,
        itemStyle: { color, borderColor: '#ffffff', borderWidth: 1.5 },
        lineStyle: { width: 2.2, color },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: `${color}38` }, // ~22% alpha
              { offset: 1, color: `${color}03` },
            ],
          },
        },
        data: sortedPeriods.map((period) => {
          const pt = pointLookup.get(`${sat}_${period}`);
          return pt && pt.mean_xco2 > 0 ? Number(pt.mean_xco2.toFixed(2)) : null;
        }),
        _sat: sat,
      });
    });

    return {
      backgroundColor: 'transparent',
      animationDuration: 500,
      tooltip: {
        trigger: 'axis',
        axisPointer: {
          type: 'line',
          lineStyle: {
            color: '#94a3b8',
            type: 'dashed',
            width: 1,
          },
        },
        backgroundColor: 'rgba(255, 255, 255, 0.98)',
        borderColor: '#e2e8f0',
        borderWidth: 1,
        padding: [8, 12],
        textStyle: {
          color: '#0f172a',
          fontSize: 12,
        },
        extraCssText: 'box-shadow: 0 4px 14px rgba(0,0,0,0.08); border-radius: 8px;',
        formatter: (params: any) => {
          if (!params || !params.length) return '';
          const periodIndex = params[0].dataIndex;
          const rawPeriod = sortedPeriods[periodIndex] || '';
          const [yr, mo] = rawPeriod.split('-');

          let html = `<div style="font-weight: 600; margin-bottom: 6px; font-size: 12px; color: #1e293b; display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid #f1f5f9; padding-bottom: 4px;">
            <span>Tháng ${mo}/${yr}</span>
            <span style="font-size: 10px; color: #64748b; font-weight: normal;">Trung bình tháng</span>
          </div>`;

          params.forEach((item: any) => {
            if (item.value !== null && item.value !== undefined) {
              const satKey = seriesList[item.seriesIndex]?._sat;
              const pt = pointLookup.get(`${satKey}_${rawPeriod}`);
              const countText = pt ? `${pt.count.toLocaleString('vi-VN')} điểm` : '';

              html += `<div style="display: flex; align-items: center; justify-content: space-between; gap: 16px; font-size: 11px; margin-top: 4px;">
                <span style="display: flex; align-items: center; gap: 6px; color: #475569;">
                  <span style="display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: ${item.color};"></span>
                  <span>${item.seriesName}</span>
                </span>
                <span style="font-family: monospace; font-weight: bold; color: #0f172a;">
                  ${Number(item.value).toFixed(2)} ppm
                  ${countText ? `<span style="font-size: 10px; font-weight: normal; color: #94a3b8; margin-left: 4px;">(${countText})</span>` : ''}
                </span>
              </div>`;
            }
          });
          return html;
        },
      },
      legend: {
        data: legendData,
        top: 0,
        right: 0,
        icon: 'roundRect',
        itemWidth: 12,
        itemHeight: 7,
        textStyle: {
          fontSize: 10.5,
          color: '#475569',
          fontWeight: 500,
        },
      },
      grid: {
        top: 26,
        right: 12,
        bottom: 22,
        left: 36,
        containLabel: false,
      },
      xAxis: {
        type: 'category',
        data: sortedPeriods.map(formatPeriodAxisLabel),
        boundaryGap: false,
        axisLine: {
          lineStyle: {
            color: '#e2e8f0',
          },
        },
        axisTick: {
          show: false,
        },
        axisLabel: {
          color: '#64748b',
          fontSize: 10,
          interval: 'auto',
          hideOverlap: true,
        },
      },
      yAxis: {
        type: 'value',
        scale: true,
        min: (value: { min: number; max: number }) => Math.max(380, Math.floor(value.min - 1)),
        max: (value: { min: number; max: number }) => Math.ceil(value.max + 1),
        splitLine: {
          lineStyle: {
            color: '#f1f5f9',
            type: 'dashed',
          },
        },
        axisLine: {
          show: false,
        },
        axisTick: {
          show: false,
        },
        axisLabel: {
          color: '#64748b',
          fontSize: 10,
          formatter: (val: number) => `${val.toFixed(0)}`,
        },
      },
      series: seriesList,
    };
  }, [timeseries]);

  if (isLoading) {
    return (
      <div className={`h-[190px] w-full flex flex-col items-center justify-center bg-slate-50/60 rounded-xl border border-slate-200/80 p-4 ${className}`}>
        <Loader2 className="h-5 w-5 text-emerald-600 animate-spin mb-2" />
        <span className="text-xs text-slate-500 font-medium">Đang tải chuỗi dữ liệu thời gian...</span>
      </div>
    );
  }

  if (!chartOption) {
    return (
      <div className={`h-[170px] w-full flex flex-col items-center justify-center bg-slate-50/60 rounded-xl border border-slate-200/80 p-4 text-center ${className}`}>
        <Calendar className="h-6 w-6 text-slate-300 mb-1.5" />
        <span className="text-xs font-semibold text-slate-600">Không có dữ liệu chuỗi thời gian</span>
        <span className="text-[11px] text-slate-400 mt-0.5">
          Vui lòng thử điều chỉnh bộ lọc năm, tháng hoặc vệ tinh.
        </span>
      </div>
    );
  }

  return (
    <div className={`w-full relative ${className}`}>
      <ReactECharts
        option={chartOption}
        style={{ height: '190px', width: '100%' }}
        notMerge={true}
        lazyUpdate={true}
      />
    </div>
  );
};
