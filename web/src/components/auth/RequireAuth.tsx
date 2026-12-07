import React from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { Loader2 } from 'lucide-react';
import { useAuthStore } from '../../store/useAuthStore.ts';

/** Chặn mọi route con khi chưa đăng nhập (U2a.13); đăng nhập xong quay lại trang đang mở. */
export const RequireAuth: React.FC = () => {
  const status = useAuthStore((s) => s.status);
  const location = useLocation();

  if (status === 'checking') {
    return (
      <div className="h-screen w-screen flex items-center justify-center bg-slate-50 text-slate-400">
        <Loader2 className="h-6 w-6 animate-spin" />
      </div>
    );
  }
  if (status === 'anonymous') {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }
  return <Outlet />;
};
