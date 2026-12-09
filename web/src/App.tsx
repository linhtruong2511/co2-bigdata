import React, { useEffect } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AppShell } from './components/layout/AppShell.tsx';
import { useCo2Store } from './store/useCo2Store.ts';
import { useAuthStore } from './store/useAuthStore.ts';
import { RequireAuth } from './components/auth/RequireAuth.tsx';
import { FEATURES } from './features.ts';
import {
  ExplorerView,
  StationsView,
  StationDetailView,
  SettingsView,
  AdminLayout,
  AdminOverviewView,
  DataLakeView,
  GroundStationManager,
  AdminSettingsView,
  ProcessingView,
  LoginView,
  UsersManager,
  PipelinesView,
  BackupsView,
} from './views/index.ts';

export default function App(): React.ReactElement {
  const loadSession = useAuthStore((state) => state.loadSession);
  const authStatus = useAuthStore((state) => state.status);
  const fetchMetadata = useCo2Store((state) => state.fetchMetadata);

  // Xác nhận token đang lưu trong phiên với server (U2a.11)
  useEffect(() => {
    loadSession();
  }, [loadSession]);

  // Chỉ tải siêu dữ liệu sau khi đã đăng nhập (mọi endpoint dữ liệu cần token)
  useEffect(() => {
    if (authStatus === 'authenticated') fetchMetadata();
  }, [authStatus, fetchMetadata]);

  return (
    <BrowserRouter basename={import.meta.env.BASE_URL}>
      <Routes>
        <Route path="/login" element={<LoginView />} />

        {/* Mọi route còn lại cần đăng nhập (U2a.13) */}
        <Route element={<RequireAuth />}>
        {/* Client Routes inside AppShell */}
        <Route path="/" element={<AppShell />}>
          <Route index element={<ExplorerView />} />
          {FEATURES.stations && <Route path="stations" element={<StationsView />} />}
          {FEATURES.stations && <Route path="stations/:stationCode" element={<StationDetailView />} />}
          {FEATURES.settings && <Route path="settings" element={<SettingsView />} />}
        </Route>

        {/* Administrative Routes inside AdminLayout */}
        <Route path="/admin" element={<AdminLayout />}>
          <Route index element={<Navigate to="overview" replace />} />
          <Route path="overview" element={<AdminOverviewView />} />
          <Route path="satellite" element={<DataLakeView />} />
          <Route path="pipelines" element={<PipelinesView />} />
          <Route path="backups" element={<BackupsView />} />
          <Route path="users" element={<UsersManager />} />
          {FEATURES.stations && <Route path="stations" element={<GroundStationManager />} />}
          {FEATURES.processing && <Route path="processing/*" element={<ProcessingView />} />}
          {FEATURES.settings && <Route path="settings" element={<AdminSettingsView />} />}
        </Route>
        </Route>

        {/* Fallback Catch-all: Redirect unknown routes to home */}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
