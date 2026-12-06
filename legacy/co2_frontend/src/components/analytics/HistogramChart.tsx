import React, { useMemo } from 'react';
import ReactECharts from 'echarts-for-react';
import type { EChartsOption } from 'echarts-for-react';
import { BarChart3, Loader2 } from 'lucide-react';
import type { IHistogramBin, ICo2Stats } from '../../types/co2.ts';
import { getColorHex, getXco2Category } from '../../utils/colorScale.ts';

export interface HistogramChartProps {
  histogram?: IHistogramBin[];
  stats?: ICo2Stats | null;
  isLoading?: boolean;
  className?: string;
}

export const HistogramChart: React.FC<HistogramChartProps> = ({
  histogram = [],
  stats,
  isLoading = false,
  className = '',
}) => {
  const chartOption = useMemo<EChartsOption | null>(() => {
    if (!histogram || histogram.length === 0) return null;

    const totalCount = histogram.reduce((acc, b) => acc + (b.count || 0), 0);
    if (totalCount === 0) return null;

    // Xây dựng danh sách nhãn trục X và các thanh cột
    const xLabels = histogram.map((b) => `${b.bin_start.toFixed(0)}-${b.bin_end.toFixed(0)}`);

    const barData = histogram.map((bin) => {
      const mid = (bin.bin_start + bin.bin_end) / 2;
      const hexColor = getColorHex(mid);

      return {
        value: bin.count,
        binStart: bin.bin_start,
        binEnd: bin.bin_end,
        midPoint: mid,
        itemStyle: {
          color: hexColor,
          borderRadius: [3, 3, 0, 0],
        },
      };
    });

    // Xác định vị trí vạch nồng độ trung bình nếu có stats
    let markLineConfig: any = undefined;
    if (stats && stats.mean_xco2 > 0) {
      const meanIdx = histogram.findIndex(
        (b) => stats.mean_xco2 >= b.bin_start && stats.mean_xco2 <= b.bin_end
      );

      if (meanIdx !== -1) {
        markLineConfig = {
          symbol: ['none', 'none'],
          silent: false,
          data: [
            {
              xAxis: meanIdx,
              name: 'TB',
              lineStyle: {
                color: '#334155',
                type: 'dashed',
                width: 1.5,
              },
              label: {
                show: true,
                formatter: `TB: ${stats.mean_xco2.toFixed(1)}`,
                position: 'insideEndTop',
                fontSize: 10,
                color: '#0f172a',
                fontWeight: 600,
                backgroundColor: 'rgba(255, 255, 255, 0.92)',
                borderColor: '#e2e8f0',
                borderWidth: 1,
                padding: [2, 5],
                borderRadius: 4,
              },
            },
          ],
        };
      }
    }

    return {
      backgroundColor: 'transparent',
      animationDuration: 500,
      tooltip: {
        trigger: 'axis',
        axisPointer: {
          type: 'shadow',
          shadowStyle: {
            color: 'rgba(226, 232, 240, 0.4)',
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
          const item = params[0].data;
          if (!item) return '';

          const pct = totalCount > 0 ? ((item.value / totalCount) * 100).toFixed(1) : '0';
          const cat = getXco2Category(item.midPoint);

          return `<div style="font-size: 11px; line-height: 1.45;">
            <div style="font-weight: 600; color: #1e293b; margin-bottom: 6px; display: flex; align-items: center; justify-content: space-between; gap: 8px; border-bottom: 1px solid #f1f5f9; padding-bottom: 4px;">
              <span>Dải ${item.binStart.toFixed(1)} – ${item.binEnd.toFixed(1)} ppm</span>
              <span style="font-size: 10px; font-weight: normal; color: ${cat.dotColor};">${cat.title}</span>
            </div>
            <div style="display: flex; align-items: center; justify-content: space-between; gap: 14px;">
              <span style="display: flex; align-items: center; gap: 6px; color: #475569;">
                <span style="display: inline-block; width: 8px; height: 8px; border-radius: 2px; background: ${params[0].color};"></span>
                <span>Số lượng:</span>
              </span>
              <span style="font-family: monospace; font-weight: bold; color: #0f172a;">
                ${item.value.toLocaleString('vi-VN')} điểm
              </span>
            </div>
            <div style="display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-top: 2px; color: #64748b; font-size: 10px;">
              <span>Tỷ trọng mẫu:</span>
              <span style="font-family: monospace; font-weight: 600; color: #334155;">${pct}%</span>
            </div>
          </div>`;
        },
      },
      grid: {
        top: 24,
        right: 12,
        bottom: 24,
        left: 42,
        containLabel: false,
      },
      xAxis: {
        type: 'category',
        data: xLabels,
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
          fontSize: 9.5,
          interval: 'auto',
          hideOverlap: true,
        },
      },
      yAxis: {
        type: 'value',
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
          formatter: (val: number) => {
            if (val >= 1_000_000) return `${(val / 1_000_000).toFixed(1)}M`;
            if (val >= 1_000) return `${(val / 1_000).toFixed(0)}k`;
            return `${val}`;
          },
        },
      },
      series: [
        {
          name: 'Tần suất',
          type: 'bar',
          barMaxWidth: 26,
          barGap: '10%',
          data: barData,
          markLine: markLineConfig,
        },
      ],
    };
  }, [histogram, stats]);

  if (isLoading) {
    return (
      <div className={`h-[180px] w-full flex flex-col items-center justify-center bg-slate-50/60 rounded-xl border border-slate-200/80 p-4 ${className}`}>
        <Loader2 className="h-5 w-5 text-emerald-600 animate-spin mb-2" />
        <span className="text-xs text-slate-500 font-medium">Đang tính toán phân bố tần suất...</span>
      </div>
    );
  }

  if (!chartOption) {
    return (
      <div className={`h-[160px] w-full flex flex-col items-center justify-center bg-slate-50/60 rounded-xl border border-slate-200/80 p-4 text-center ${className}`}>
        <BarChart3 className="h-6 w-6 text-slate-300 mb-1.5" />
        <span className="text-xs font-semibold text-slate-600">Không có dữ liệu phân bố tần suất</span>
        <span className="text-[11px] text-slate-400 mt-0.5">
          Chưa có điểm quan trắc nào trong vùng lọc hiện tại.
        </span>
      </div>
    );
  }

  return (
    <div className={`w-full relative ${className}`}>
      <ReactECharts
        option={chartOption}
        style={{ height: '180px', width: '100%' }}
        notMerge={true}
        lazyUpdate={true}
      />
    </div>
  );
};
