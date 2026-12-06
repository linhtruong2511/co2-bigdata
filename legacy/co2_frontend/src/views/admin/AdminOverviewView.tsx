import React, { useState, useEffect, useCallback } from 'react';
import { RotateCw } from 'lucide-react';
import { co2Service } from '../../services/co2Api.ts';
import type { ISystemMetrics, ILakeOverview } from '../../types/co2.ts';
import { SystemKpiCards } from './components/SystemKpiCards.tsx';
import { HardwareTelemetry } from './components/HardwareTelemetry.tsx';
import { ServiceTopology } from './components/ServiceTopology.tsx';

export const AdminOverviewView: React.FC = () => {
  const [metrics, setMetrics] = useState<ISystemMetrics | null>(null);
  const [overview, setOverview] = useState<ILakeOverview | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);

  const fetchData = useCallback(async () => {
    try {
      const [m, ov] = await Promise.all([
        co2Service.getSystemMetrics().catch(() => null),
        co2Service.getLakeOverview().catch(() => null),
      ]);
      if (m) setMetrics(m);
      if (ov) setOverview(ov);
    } catch (err) {
      console.warn('Failed to fetch admin overview telemetry:', err);
    } finally {
      setIsLoading(false);
      setIsRefreshing(false);
    }
  }, []);

  useEffect(() => {
    fetchData();
    // Auto-poll metrics every 4s
    const timer = setInterval(fetchData, 4000);
    return () => clearInterval(timer);
  }, [fetchData]);

  const handleManualRefresh = () => {
    setIsRefreshing(true);
    fetchData();
  };

  return (
    <div className="space-y-6 max-w-7xl mx-auto">
      {/* Title & Refresh Action */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-slate-200">
        <div>
          <h1 className="text-xl font-bold text-slate-900 tracking-tight">
            Tổng Quan Hệ Thống &amp; Telemetry
          </h1>
          <p className="mt-1 text-xs text-slate-500">
            Giám sát tài nguyên phần cứng, dung lượng kho Parquet Lake và tình trạng các dịch vụ nền tảng.
          </p>
        </div>

        <button
          type="button"
          onClick={handleManualRefresh}
          disabled={isRefreshing}
          className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-xl bg-white hover:bg-slate-50 active:bg-slate-100 text-slate-700 text-xs font-semibold border border-slate-200 transition-all shadow-xs cursor-pointer disabled:opacity-50"
        >
          <RotateCw className={`h-3.5 w-3.5 text-slate-600 ${isRefreshing ? 'animate-spin' : ''}`} />
          <span>{isRefreshing ? 'Đang cập nhật...' : 'Làm mới số liệu'}</span>
        </button>
      </div>

      {/* Row 1: KPI Cards */}
      <SystemKpiCards overview={overview} isLoading={isLoading} />

      {/* Row 2: Hardware Telemetry & Services Topology */}
      <section className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2">
          <HardwareTelemetry metrics={metrics} isLoading={isLoading} />
        </div>
        <div>
          <ServiceTopology />
        </div>
      </section>
    </div>
  );
};
