import React, { useState } from 'react';
import { FEATURES } from '../../features.ts';
import { Orbit, Upload, ExternalLink, KeyRound, LogOut, ShieldCheck } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useCo2Store } from '../../store/useCo2Store.ts';
import { useAuthStore } from '../../store/useAuthStore.ts';
import { ChangePasswordModal } from '../auth/ChangePasswordModal.tsx';

export const Header: React.FC = () => {
  const user = useAuthStore((state) => state.user);
  const logout = useAuthStore((state) => state.logout);
  const openPublishModal = useCo2Store((state) => state.openPublishModal);
  const [showPassword, setShowPassword] = useState(false);

  const username = user?.username ?? '';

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

      {/* Actions & tài khoản */}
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

        {/* Lối tắt Quản trị: mọi người dùng đăng nhập được đều là admin (một vai trò) */}
        {user && (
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

        {/* Người dùng hiện tại, đổi mật khẩu, đăng xuất */}
        {user && (
          <div className="pl-2 border-l border-slate-200">
            <div className="flex items-center gap-2">
              <div className="flex items-center gap-2 px-2.5 py-1 rounded-lg bg-slate-50 border border-slate-200">
                <div className="h-7 w-7 rounded-full bg-emerald-100 text-emerald-700 flex items-center justify-center font-bold text-xs uppercase">
                  {username.charAt(0) || 'U'}
                </div>
                <span className="text-xs font-semibold text-slate-800 max-w-[110px] truncate">{username}</span>
              </div>
              <button
                type="button"
                onClick={() => setShowPassword(true)}
                className="p-1.5 text-slate-400 hover:text-slate-700 hover:bg-slate-100 rounded-md transition-colors cursor-pointer"
                title="Đổi mật khẩu"
              >
                <KeyRound className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={logout}
                className="p-1.5 text-slate-400 hover:text-rose-600 hover:bg-rose-50 rounded-md transition-colors cursor-pointer"
                title="Đăng xuất"
              >
                <LogOut className="h-4 w-4" />
              </button>
            </div>
          </div>
        )}
        {showPassword && <ChangePasswordModal onClose={() => setShowPassword(false)} />}
      </div>
    </header>
  );
};
