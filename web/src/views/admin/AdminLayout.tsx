import React from 'react';
import {
  ShieldCheck,
  ArrowLeft,
  Activity,
  Database,
  Radio,
  Sliders,
  ExternalLink,
  ShieldAlert,
  Workflow,
} from 'lucide-react';
import { NavLink, Link, Outlet } from 'react-router-dom';
import { useCo2Store } from '../../store/useCo2Store.ts';
import { API_BASE } from '../../services/apiBase.ts';
import { FEATURES } from '../../features.ts';

interface AdminNavTab {
  feature?: keyof typeof FEATURES; // ẩn khi cờ tắt
  path: string;
  label: string;
  subLabel: string;
  icon: React.ComponentType<{ className?: string }>;
}

const ALL_ADMIN_TABS: AdminNavTab[] = [
  {
    path: 'overview',
    label: 'Tổng quan & Telemetry',
    subLabel: 'Tài nguyên host & dịch vụ',
    icon: Activity,
  },
  {
    path: 'satellite',
    label: 'Quản lý CO2 Vệ tinh',
    subLabel: 'Parquet Lake & Ingest',
    icon: Database,
  },
  {
    path: 'stations',
    label: 'Quản lý Trạm mặt đất',
    subLabel: 'Danh mục & Nạp CSV',
    icon: Radio,
    feature: 'stations',
  },
  {
    path: 'processing',
    label: 'Xử lý dữ liệu CO2',
    subLabel: 'Dữ liệu thiếu · CO/XCO2→CO2 · Bản đồ',
    icon: Workflow,
    feature: 'processing',
  },
  {
    path: 'settings',
    label: 'Cấu hình hệ thống',
    subLabel: 'Tham số DuckDB & Ingest',
    icon: Sliders,
    feature: 'settings',
  },
];

const ADMIN_TABS = ALL_ADMIN_TABS.filter((tab) => !tab.feature || FEATURES[tab.feature]);

export const AdminLayout: React.FC = () => {
  const currentUser = useCo2Store((state) => state.currentUser);

  const isSuperuser = Boolean(
    currentUser?.is_superuser || currentUser?.user?.is_superuser || currentUser?.is_staff
  );

  // Nếu không có quyền admin: Hiển thị 403 Forbidden
  if (!isSuperuser) {
    return (
      <div className="h-screen w-screen flex flex-col items-center justify-center bg-slate-50 p-6 select-none">
        <div className="max-w-md w-full bg-white rounded-2xl border border-rose-200 p-8 shadow-sm text-center">
          <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-rose-50 text-rose-600 mb-4 border border-rose-100">
            <ShieldAlert className="h-8 w-8" />
          </div>
          <h2 className="text-lg font-bold text-slate-900">403 Forbidden: Quyền truy cập bị từ chối</h2>
          <p className="mt-2 text-sm text-slate-500 leading-relaxed">
            Bạn cần đăng nhập với tài khoản có quyền Quản trị viên (Admin/Staff) trên GeoNode để truy cập Trung tâm Quản trị.
          </p>
          <div className="mt-6">
            <Link
              to="/"
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold text-white bg-slate-900 hover:bg-slate-800 rounded-xl transition-all shadow-xs cursor-pointer"
            >
              <ArrowLeft className="h-4 w-4" />
              <span>Quay lại Giao diện Tra cứu</span>
            </Link>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="h-screen w-screen flex flex-col bg-slate-50 overflow-hidden font-sans select-none">
      {/* Top Admin Header Banner */}
      <header className="h-14 w-full bg-white border-b border-slate-200 px-6 flex items-center justify-between z-20 shrink-0">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-slate-100 text-white shadow-xs">
            <ShieldCheck className="h-5 w-5 text-emerald-400" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="font-bold text-slate-900 text-sm tracking-tight">
                Hệ Thống Quản Trị Trung Tâm
              </span>
              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">
                Tier 2 Microservice
              </span>
            </div>
            <p className="text-[11px] text-slate-400 font-medium">
              DuckDB OLAP Engine &bull; Apache Parquet Lake &bull; PostgreSQL PostGIS
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <a
            href={`${API_BASE}/docs`}
            target="_blank"
            rel="noopener noreferrer"
            className="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-600 hover:text-slate-900 hover:bg-slate-100 rounded-md border border-slate-200 transition-colors"
          >
            <span>OpenAPI Docs</span>
            <ExternalLink className="h-3 w-3 text-slate-400" />
          </a>

          <Link
            to="/"
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-semibold text-slate-700 bg-slate-100 hover:bg-slate-200 active:bg-slate-300 rounded-lg border border-slate-300 transition-colors cursor-pointer"
          >
            <ArrowLeft className="h-3.5 w-3.5 text-slate-600" />
            <span>Quay lại Trang chủ Explorer</span>
          </Link>
        </div>
      </header>

      {/* Main Admin Workspace (Sidebar + Content) */}
      <div className="flex-1 w-full flex overflow-hidden min-h-0">
        {/* Left Admin Navigation Sidebar */}
        <aside className="w-64 bg-white border-r border-slate-200 p-4 flex flex-col justify-between shrink-0 select-none overflow-y-auto">
          <div className="space-y-1">
            <div className="px-3 py-2 text-[10px] font-bold text-slate-400 uppercase tracking-wider">
              Phân Hệ Quản Trị
            </div>

            {ADMIN_TABS.map((tab) => {
              const Icon = tab.icon;

              return (
                <NavLink
                  key={tab.path}
                  to={tab.path}
                  className={({ isActive }) =>
                    `w-full flex items-start gap-3 px-3.5 py-3 rounded-xl text-left transition-all cursor-pointer ${
                      isActive
                        ? 'bg-emerald-50 text-emerald-800 border border-emerald-200 shadow-xs'
                        : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900 border border-transparent'
                    }`
                  }
                >
                  {({ isActive }) => (
                    <>
                      <div
                        className={`mt-0.5 p-1.5 rounded-lg ${
                          isActive ? 'bg-emerald-600 text-white' : 'bg-slate-100 text-slate-500'
                        }`}
                      >
                        <Icon className="h-4 w-4" />
                      </div>
                      <div>
                        <div className="text-xs font-bold leading-tight">{tab.label}</div>
                        <div
                          className={`text-[11px] mt-0.5 ${
                            isActive ? 'text-emerald-600' : 'text-slate-400'
                          }`}
                        >
                          {tab.subLabel}
                        </div>
                      </div>
                    </>
                  )}
                </NavLink>
              );
            })}
          </div>

          {/* Admin User Footer Card */}
          <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 text-xs">
            <div className="flex items-center gap-2 mb-1">
              <span className="flex h-2 w-2 rounded-full bg-emerald-500" />
              <span className="font-semibold text-slate-800">GeoNode SSO Phiên Admin</span>
            </div>
            <p className="text-[11px] text-slate-500 truncate">
              User: {currentUser?.username || currentUser?.email || 'admin'}
            </p>
          </div>
        </aside>

        {/* Right Admin Content Area */}
        <main className="flex-1 h-full overflow-y-auto bg-slate-50 p-6 lg:p-8 min-h-0 min-w-0">
          <Outlet />
        </main>
      </div>
    </div>
  );
};
