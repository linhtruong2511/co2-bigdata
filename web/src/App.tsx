import React, { useEffect } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AppShell } from './components/layout/AppShell.tsx';
import { useCo2Store } from './store/useCo2Store.ts';
import { FEATURES } from './features.ts';
import {
  ExplorerView,
  StationsView,
  StationDetailView,
  SettingsView,
  AdminLayout,
  AdminOverviewView,
  SatelliteDataManager,
  GroundStationManager,
  AdminSettingsView,
  ProcessingView,
} from './views/index.ts';

export default function App(): React.ReactElement {
  const fetchCurrentUser = useCo2Store((state) => state.fetchCurrentUser);
  const fetchMetadata = useCo2Store((state) => state.fetchMetadata);

  useEffect(() => {
    // Tự động kiểm tra phiên GeoNode SSO và tải siêu dữ liệu vệ tinh ban đầu
    fetchCurrentUser();
    fetchMetadata();
  }, [fetchCurrentUser, fetchMetadata]);

  return (
    <BrowserRouter basename={import.meta.env.BASE_URL}>
      <Routes>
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
          <Route path="satellite" element={<SatelliteDataManager />} />
          {FEATURES.stations && <Route path="stations" element={<GroundStationManager />} />}
          {FEATURES.processing && <Route path="processing/*" element={<ProcessingView />} />}
          {FEATURES.settings && <Route path="settings" element={<AdminSettingsView />} />}
        </Route>

        {/* Fallback Catch-all: Redirect unknown routes to home */}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
