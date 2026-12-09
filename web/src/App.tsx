import React, { useEffect } from 'react';
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { AppShell } from './components/layout/AppShell.tsx';
import { ScrollPage } from './components/layout/ScrollPage.tsx';
import { useCo2Store } from './store/useCo2Store.ts';
import { useAuthStore } from './store/useAuthStore.ts';
import { RequireAuth } from './components/auth/RequireAuth.tsx';
import { FEATURES } from './features.ts';
import {
  ExplorerView,
  StationsView,
  StationDetailView,
  SettingsView,
  AdminOverviewView,
  DataLakeView,
  GroundStationManager,
  ProcessingView,
  LoginView,
  UsersManager,
  PipelinesView,
  BackupsView,
} from './views/index.ts';

/** `/admin/<x>` → `/<x>` (giữ phần đuôi và query). */
function AdminRedirect(): React.ReactElement {
  const { pathname, search } = useLocation();
  return <Navigate to={pathname.replace(/^\/admin/, '') + search} replace />;
}

export default function App(): React.ReactElement {
  const loadSession = useAuthStore((state) => state.loadSession);
  const authStatus = useAuthStore((state) => state.status);
  const fetchMetadata = useCo2Store((state) => state.fetchMetadata);
  const fetchProvinces = useCo2Store((state) => state.fetchProvinces);

  // Xác nhận token đang lưu trong phiên với server (U2a.11)
  useEffect(() => {
    loadSession();
  }, [loadSession]);

  // Chỉ tải siêu dữ liệu sau khi đã đăng nhập (mọi endpoint dữ liệu cần token)
  useEffect(() => {
    if (authStatus === 'authenticated') {
      fetchMetadata();
      fetchProvinces();
    }
  }, [authStatus, fetchMetadata, fetchProvinces]);

  return (
    <BrowserRouter basename={import.meta.env.BASE_URL}>
      <Routes>
        <Route path="/login" element={<LoginView />} />

        {/* Mọi route còn lại cần đăng nhập (U2a.13) */}
        <Route element={<RequireAuth />}>
          {/* Một giao diện duy nhất: mọi màn nằm trong AppShell (Header + Sidebar) */}
          <Route path="/" element={<AppShell />}>
            <Route index element={<ExplorerView />} />
            {FEATURES.stations && <Route path="stations" element={<StationsView />} />}
            {FEATURES.stations && <Route path="stations/:stationCode" element={<StationDetailView />} />}
            {FEATURES.settings && <Route path="settings" element={<SettingsView />} />}

            {/* Các màn dạng trang (cuộn, có đệm) */}
            <Route element={<ScrollPage />}>
              <Route path="overview" element={<AdminOverviewView />} />
              <Route path="satellite" element={<DataLakeView />} />
              <Route path="pipelines" element={<PipelinesView />} />
              <Route path="backups" element={<BackupsView />} />
              <Route path="users" element={<UsersManager />} />
              {FEATURES.stations && <Route path="station-manager" element={<GroundStationManager />} />}
              {FEATURES.processing && <Route path="processing/*" element={<ProcessingView />} />}
            </Route>
          </Route>

          {/* Đường dẫn cũ /admin/... (đã bỏ tiền tố): chuyển về đường dẫn mới để không gãy bookmark */}
          <Route path="/admin" element={<Navigate to="/overview" replace />} />
          <Route path="/admin/stations" element={<Navigate to="/station-manager" replace />} />
          <Route path="/admin/settings" element={<Navigate to="/settings" replace />} />
          <Route path="/admin/*" element={<AdminRedirect />} />
        </Route>

        {/* Fallback Catch-all: Redirect unknown routes to home */}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
