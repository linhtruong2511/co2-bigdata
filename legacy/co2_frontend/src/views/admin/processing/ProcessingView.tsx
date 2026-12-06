import React from 'react';
import { NavLink, Navigate, Route, Routes } from 'react-router-dom';
import { CoTab } from './CoTab.tsx';
import { DataInputsTab } from './DataInputsTab.tsx';
import { ImputationTab } from './ImputationTab.tsx';
import { MapTab } from './MapTab.tsx';
import { JobsTab, ModelsTab } from './ModelsJobsTabs.tsx';
import { XcoTab } from './XcoTab.tsx';

const TABS = [
  { path: 'data', label: '1. Dữ liệu đầu vào' },
  { path: 'imputation', label: '2. Khôi phục dữ liệu thiếu' },
  { path: 'co', label: '3. CO → CO2' },
  { path: 'xco2', label: '4. XCO2 → CO2' },
  { path: 'map', label: '5. Bản đồ CO2' },
  { path: 'models', label: 'Mô hình' },
  { path: 'jobs', label: 'Tác vụ & kết quả' },
];

export const ProcessingView: React.FC = () => (
  <div className="space-y-5 max-w-7xl mx-auto">
    <div className="pb-3 border-b border-slate-200">
      <h1 className="text-xl font-bold text-slate-900 tracking-tight">Quy trình xử lý dữ liệu CO2</h1>
      <p className="mt-1 text-xs text-slate-500">
        Khôi phục dữ liệu thiếu (thống kê, học máy, học sâu, Meta-Ensemble đề xuất) → chuyển đổi CO → CO2 tại trạm → chuyển đổi
        XCO2 → CO2 theo vùng → nội suy bản đồ CO2 mặt đất. Đồng bộ với quy trình trong báo cáo tổng kết đề tài.
      </p>
      <nav className="mt-4 flex flex-wrap gap-1.5">
        {TABS.map((t) => (
          <NavLink
            key={t.path}
            to={`/admin/processing/${t.path}`}
            className={({ isActive }) =>
              `px-3 py-1.5 rounded-lg text-xs font-semibold border transition-colors ${
                isActive
                  ? 'bg-emerald-600 text-white border-emerald-600'
                  : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'
              }`
            }
          >
            {t.label}
          </NavLink>
        ))}
      </nav>
    </div>
    <Routes>
      <Route index element={<Navigate to="/admin/processing/data" replace />} />
      <Route path="data" element={<DataInputsTab />} />
      <Route path="imputation" element={<ImputationTab />} />
      <Route path="co" element={<CoTab />} />
      <Route path="xco2" element={<XcoTab />} />
      <Route path="map" element={<MapTab />} />
      <Route path="models" element={<ModelsTab />} />
      <Route path="jobs" element={<JobsTab />} />
    </Routes>
  </div>
);
