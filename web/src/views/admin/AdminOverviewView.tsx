import React, { useState, useEffect, useCallback } from 'react';
import { RotateCw } from 'lucide-react';
import { adminService, apiError } from '../../services/adminApi.ts';
import type { IOverview, IServiceStatus } from '../../types/admin.ts';
import { SystemKpiCards } from './components/SystemKpiCards.tsx';
import { ServiceTopology } from './components/ServiceTopology.tsx';

const POLL_MS = 5000;

/** Tổng quan (U2.15): số liệu kho từ `/admin/overview`, trạng thái dịch vụ từ `/admin/services`. */
export const AdminOverviewView: React.FC = () => {
  const [overview, setOverview] = useState<IOverview | null>(null);
  const [services, setServices] = useState<IServiceStatus[] | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [servicesError, setServicesError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);

  const fetchData = useCallback(async () => {
    // Hai nguồn độc lập: một bên lỗi (vd Postgres tắt) không làm mất bên kia
    const [ov, sv] = await Promise.allSettled([adminService.overview(), adminService.services()]);
    if (ov.status === 'fulfilled') {
      setOverview(ov.value);
      setOverviewError(null);
    } else {
      setOverviewError(apiError(ov.reason));
    }
    if (sv.status === 'fulfilled') {
      setServices(sv.value);
      setServicesError(null);
    } else {
      setServicesError(apiError(sv.reason));
    }
    setIsLoading(false);
    setIsRefreshing(false);
  }, []);

  useEffect(() => {
    const first = setTimeout(fetchData, 0);
    const timer = setInterval(() => {
      if (!document.hidden) fetchData();
    }, POLL_MS);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [fetchData]);

  const handleManualRefresh = () => {
    setIsRefreshing(true);
    fetchData();
  };

  return (
    <div className="space-y-6 max-w-7xl mx-auto">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-slate-200">
        <div>
          <h1 className="text-xl font-bold text-slate-900 tracking-tight">Tổng Quan Hệ Thống</h1>
          <p className="mt-1 text-xs text-slate-500">
            Số liệu kho dữ liệu và tình trạng các dịch vụ nền tảng. Tự làm mới mỗi {POLL_MS / 1000} giây.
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

      {overviewError && (
        <p role="alert" className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
          Không đọc được số liệu kho: {overviewError}
        </p>
      )}
      <SystemKpiCards overview={overview} isLoading={isLoading} />
      <ServiceTopology services={services} error={servicesError} />
    </div>
  );
};
