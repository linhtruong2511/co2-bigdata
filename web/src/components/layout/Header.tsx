import React from 'react';
import { FEATURES } from '../../features.ts';
import { Orbit, Upload, ExternalLink, LogIn, LogOut, ShieldCheck } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useCo2Store } from '../../store/useCo2Store.ts';

export const Header: React.FC = () => {
  const currentUser = useCo2Store((state) => state.currentUser);
  const openPublishModal = useCo2Store((state) => state.openPublishModal);

  const username =
    currentUser?.username ||
    currentUser?.user?.username ||
    currentUser?.name ||
    (currentUser ? 'GeoNode User' : null);

  const isSuperuser = Boolean(
    currentUser?.is_superuser || currentUser?.user?.is_superuser || currentUser?.is_staff
  );

  return (
    <header className="h-14 w-full border-b border-slate-200 bg-white px-4 flex items-center justify-between select-none z-30 shadow-xs">
      {/* Brand & Subtitle */}
      <div className="flex items-center gap-3">
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600 border border-emerald-200 shadow-xs">
          <Orbit className="h-5 w-5 animate-[spin_12s_linear_infinite]" />
        </div>
        <div className="flex flex-col">
          <div className="flex items-center gap-2">
            <span className="font-bold text-slate-900 text-base tracking-tight leading-tight">
              CO2 Spatiotemporal Platform
            </span>
            <span className="hidden sm:inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
              Tier 2 Engine
            </span>
          </div>
          <span className="text-[11px] text-slate-500 font-medium">
            NASA OCO-2 &amp; JAXA GOSAT-2 • DuckDB Lake
          </span>
        </div>
      </div>

      {/* Actions & GeoNode SSO Section */}
      <div className="flex items-center gap-3">
        {/* GeoNode Portal Link (Same tab navigation) */}
        <a
          href="/catalogue/"
          target="_self"
          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-600 hover:text-slate-900 hover:bg-slate-100 rounded-md border border-slate-200 transition-colors"
          title="Quay về Danh mục Bản đồ GeoNode"
        >
          <ExternalLink className="h-3.5 w-3.5 text-slate-400" />
          <span>Về GeoNode</span>
        </a>

        {/* Superuser Admin Shortcuts */}
        {isSuperuser && (
          <Link
            to="/admin"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold text-emerald-700 bg-emerald-50 hover:bg-emerald-100 rounded-md border border-emerald-200 transition-colors cursor-pointer"
            title="Mở Bảng điều khiển Quản trị hệ thống"
          >
            <ShieldCheck className="h-4 w-4 text-emerald-600" />
            <span>Quản trị hệ thống</span>
          </Link>
        )}

        {/* Action Button: Publish to GeoNode (TODO(U4.3): cờ publish) */}
        {FEATURES.publish && (
        <button
          type="button"
          onClick={openPublishModal}
          className="inline-flex items-center gap-1.5 px-3.5 py-1.5 bg-emerald-600 hover:bg-emerald-700 active:bg-emerald-800 text-white text-xs font-semibold rounded-lg shadow-sm transition-all focus:outline-none focus:ring-2 focus:ring-emerald-500 focus:ring-offset-1 cursor-pointer"
        >
          <Upload className="h-3.5 w-3.5" />
          <span>Xuất bản</span>
        </button>
        )}

        {/* SSO Badge & Profile / Login */}
        <div className="pl-2 border-l border-slate-200">
          {currentUser ? (
            <div className="flex items-center gap-2">
              <div className="flex items-center gap-2 px-2.5 py-1 rounded-lg bg-slate-50 border border-slate-200">
                <div className="relative">
                  <div className="h-7 w-7 rounded-full bg-emerald-100 text-emerald-700 flex items-center justify-center font-bold text-xs uppercase">
                    {username ? username.charAt(0) : 'U'}
                  </div>
                  <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full bg-emerald-500 ring-2 ring-white" />
                </div>
                <div className="flex flex-col text-left">
                  <div className="flex items-center gap-1">
                    <span className="text-xs font-semibold text-slate-800 max-w-[110px] truncate">
                      {username}
                    </span>
                    {isSuperuser && (
                      <span title="Superuser">
                        <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
                      </span>
                    )}
                  </div>
                  <span className="text-[10px] text-slate-400 font-medium">
                    {isSuperuser ? 'admin (GeoNode)' : 'user (GeoNode)'}
                  </span>
                </div>
              </div>
              <a
                href="/account/logout/"
                className="p-1.5 text-slate-400 hover:text-rose-600 hover:bg-rose-50 rounded-md transition-colors"
                title="Đăng xuất khỏi GeoNode"
              >
                <LogOut className="h-4 w-4" />
              </a>
            </div>
          ) : (
            <a
              href="/account/login/?next=/co2/"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-700 bg-slate-100 hover:bg-slate-200 rounded-md transition-colors"
              title="Đăng nhập tài khoản GeoNode SSO"
            >
              <LogIn className="h-3.5 w-3.5 text-slate-500" />
              <span>Đăng nhập</span>
            </a>
          )}
        </div>
      </div>
    </header>
  );
};
