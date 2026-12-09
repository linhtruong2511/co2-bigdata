import React from 'react';
import {
  Globe,
  Radio,
  ExternalLink,
  Activity,
  Database,
  Workflow,
  Archive,
  Users,
  ListChecks,
  Cpu,
} from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { FEATURES } from '../../features.ts';

interface NavItem {
  path: string;
  label: string;
  shortLabel: string;
  icon: React.ComponentType<{ className?: string }>;
  end?: boolean;
  feature?: keyof typeof FEATURES; // ẩn khi cờ tắt
}

const ALL_NAV_ITEMS: NavItem[] = [
  { path: '/', label: 'CO2 Explorer', shortLabel: 'Explorer', icon: Globe, end: true },
  {
    path: '/stations',
    label: 'Trạm quan trắc mặt đất',
    shortLabel: 'Trạm',
    icon: Radio,
    feature: 'stations',
  },
  { path: '/overview', label: 'Tổng quan hệ thống', shortLabel: 'Tổng quan', icon: Activity },
  { path: '/satellite', label: 'Kho dữ liệu vệ tinh', shortLabel: 'Kho dữ liệu', icon: Database },
  { path: '/pipelines', label: 'Pipeline (Airflow)', shortLabel: 'Pipeline', icon: Workflow },
  { path: '/processing', label: 'Xử lý dữ liệu CO2', shortLabel: 'Xử lý', icon: Cpu, feature: 'processing' },
  {
    path: '/station-manager',
    label: 'Quản lý danh mục trạm',
    shortLabel: 'QL Trạm',
    icon: ListChecks,
    feature: 'stations',
  },
  { path: '/backups', label: 'Sao lưu CSDL & tệp S3', shortLabel: 'Sao lưu', icon: Archive },
  { path: '/users', label: 'Người dùng', shortLabel: 'Người dùng', icon: Users },
];

const NAV_ITEMS = ALL_NAV_ITEMS.filter((item) => !item.feature || FEATURES[item.feature]);

export const Sidebar: React.FC = () => {
  return (
    <aside className="w-16 h-full bg-white border-r border-slate-200 flex flex-col justify-between py-3 items-center select-none z-20 shrink-0">
      {/* Navigation tabs */}
      <nav className="w-full flex-1 min-h-0 overflow-y-auto flex flex-col items-center gap-1">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;

          return (
            <div key={item.path} className="relative group w-full flex justify-center">
              <NavLink
                to={item.path}
                end={item.end}
                className={({ isActive }) =>
                  `w-full py-3 flex flex-col items-center justify-center transition-all relative ${
                    isActive
                      ? 'text-emerald-700 bg-emerald-50/70 border-l-4 border-emerald-600'
                      : 'text-slate-500 hover:text-slate-900 hover:bg-slate-50 border-l-4 border-transparent'
                  }`
                }
                aria-label={item.label}
              >
                {({ isActive }) => (
                  <>
                    <div className="relative">
                      <Icon
                        className={`h-5 w-5 transition-transform duration-200 ${
                          isActive
                            ? 'text-emerald-600 scale-110'
                            : 'text-slate-500 group-hover:text-slate-700'
                        }`}
                      />
                    </div>
                    <span
                      className={`mt-1 text-[10px] tracking-tight leading-none ${
                        isActive ? 'font-semibold text-emerald-800' : 'font-medium text-slate-500'
                      }`}
                    >
                      {item.shortLabel}
                    </span>
                  </>
                )}
              </NavLink>
            </div>
          );
        })}
      </nav>

      {/* Bottom utility & status section */}
      <div className="w-full flex flex-col items-center gap-3 pb-2 pt-2 shrink-0">
        {/* GeoNode external link */}
        <div className="relative group flex justify-center">
          <a
            href="/catalogue/"
            target="_blank"
            rel="noopener noreferrer"
            className="p-2.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors"
            aria-label="GeoNode Catalogue"
          >
            <ExternalLink className="h-4 w-4" />
          </a>
          <div className="pointer-events-none absolute left-full ml-3 top-1/2 -translate-y-1/2 hidden group-hover:flex items-center px-2.5 py-1.5 rounded-md bg-slate-900 text-white text-xs font-medium shadow-lg whitespace-nowrap z-50">
            <span>Mở GeoNode Catalogue</span>
            <div className="absolute top-1/2 -left-1 -mt-1 h-2 w-2 rotate-45 bg-slate-900" />
          </div>
        </div>

        {/* Engine status indicator */}
        <div className="relative group flex justify-center">
          <div className="flex items-center justify-center p-2 rounded-lg text-emerald-600 hover:bg-emerald-50 transition-colors cursor-default">
            <span className="relative flex h-2.5 w-2.5">
              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
              <span className="relative inline-flex rounded-full h-2.5 w-2.5 bg-emerald-500" />
            </span>
          </div>
          <div className="pointer-events-none absolute left-full ml-3 top-1/2 -translate-y-1/2 hidden group-hover:flex items-center gap-1.5 px-2.5 py-1.5 rounded-md bg-slate-900 text-white text-xs font-medium shadow-lg whitespace-nowrap z-50">
            <Activity className="h-3.5 w-3.5 text-emerald-400" />
            <span>DuckDB Engine: Sẵn sàng</span>
            <div className="absolute top-1/2 -left-1 -mt-1 h-2 w-2 rotate-45 bg-slate-900" />
          </div>
        </div>
      </div>
    </aside>
  );
};
