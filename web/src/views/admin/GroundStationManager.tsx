import React, { useState, useEffect, useCallback } from 'react';
import {
  Plus,
  Download,
  Search,
  Edit,
  RotateCw,
  MapPin,
} from 'lucide-react';
import { co2Service } from '../../services/co2Api.ts';
import type { IGroundStationItem } from '../../types/co2.ts';
import { StationModal } from './components/StationModal.tsx';
import { apiError } from '../../services/adminApi.ts';

export const GroundStationManager: React.FC = () => {
  const [stations, setStations] = useState<IGroundStationItem[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<string>('all');

  // Modals state
  const [isStationModalOpen, setIsStationModalOpen] = useState<boolean>(false);
  const [editingStation, setEditingStation] = useState<IGroundStationItem | null>(null);
  const [exportingCode, setExportingCode] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const fetchStations = useCallback(async () => {
    setIsLoading(true);
    try {
      const data = await co2Service.getGroundStations();
      setStations(data);
    } catch (err) {
      console.warn('Failed to fetch stations:', err);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchStations();
  }, [fetchStations]);

  const handleOpenAdd = () => {
    setEditingStation(null);
    setIsStationModalOpen(true);
  };

  const handleOpenEdit = (st: IGroundStationItem) => {
    setEditingStation(st);
    setIsStationModalOpen(true);
  };

  const handleExport = async (code: string) => {
    setExportingCode(code);
    setExportError(null);
    try {
      await co2Service.downloadStationExport(code);
    } catch (err) {
      setExportError(`Xuất ${code} thất bại: ${apiError(err)}`);
    } finally {
      setExportingCode(null);
    }
  };

  const filteredStations = stations.filter((st) => {
    if (statusFilter === 'active' && !st.active) return false;
    if (statusFilter === 'inactive' && st.active) return false;
    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase();
      const matchCode = st.station_code.toLowerCase().includes(q);
      const matchName = st.name.toLowerCase().includes(q);
      const matchAddr = st.address?.toLowerCase().includes(q);
      if (!matchCode && !matchName && !matchAddr) return false;
    }
    return true;
  });

  return (
    <div className="space-y-6 max-w-7xl mx-auto">
      {/* Title & Action Buttons */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-slate-200">
        <div>
          <h1 className="text-xl font-bold text-slate-900 tracking-tight">
            Quản Trị Dữ Liệu Trạm Quan Trắc Mặt Đất
          </h1>
          <p className="mt-1 text-xs text-slate-500">
            Quản lý danh mục trạm và tọa độ PostGIS. Số đo là tập CSV cố định, nhập một lần bằng lệnh `python -m co2.stations` (không nạp qua giao diện).
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleOpenAdd}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 active:bg-emerald-800 text-white text-xs font-semibold shadow-xs transition cursor-pointer"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>Thêm Trạm Mới</span>
          </button>

          <button
            type="button"
            onClick={fetchStations}
            className="p-2 rounded-xl bg-white hover:bg-slate-50 text-slate-600 border border-slate-200 transition shadow-xs cursor-pointer"
            title="Làm mới danh sách"
          >
            <RotateCw className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {exportError && (
        <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-700">{exportError}</div>
      )}

      {/* Filter & Search Bar */}
      <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div className="relative flex-1 max-w-md">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-slate-400" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Tìm theo mã trạm, tên trạm hoặc địa chỉ..."
            className="w-full bg-slate-50 border border-slate-200 rounded-xl pl-9 pr-3 py-1.5 text-xs text-slate-800 focus:outline-none focus:border-emerald-500"
          />
        </div>

        <div className="flex items-center gap-3">
          <span className="text-xs text-slate-500 font-medium">Trạng thái:</span>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="bg-slate-50 border border-slate-200 rounded-xl px-3 py-1.5 text-xs font-semibold text-slate-800 focus:outline-none"
          >
            <option value="all">Tất cả ({stations.length})</option>
            <option value="active">Bình thường (Active)</option>
            <option value="inactive">Tạm dừng (Maintenance)</option>
          </select>
        </div>
      </div>

      {/* Stations Table */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse text-xs">
            <thead>
              <tr className="border-b border-slate-100 bg-slate-50 text-slate-600 font-bold">
                <th className="py-3 px-4">Mã Trạm</th>
                <th className="py-3 px-4">Tên Trạm Quan Trắc</th>
                <th className="py-3 px-4">Tọa Độ (Lat, Lon)</th>
                <th className="py-3 px-4">Địa Chỉ</th>
                <th className="py-3 px-4">Trạng Thái</th>
                <th className="py-3 px-4">Số Bản Ghi</th>
                <th className="py-3 px-4 text-right">Thao Tác</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {isLoading ? (
                <tr>
                  <td colSpan={7} className="py-8 text-center text-slate-400">
                    Đang tải danh sách trạm quan trắc...
                  </td>
                </tr>
              ) : filteredStations.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-8 text-center text-slate-400">
                    Không tìm thấy trạm quan trắc nào phù hợp.
                  </td>
                </tr>
              ) : (
                filteredStations.map((st) => (
                  <tr key={st.station_code} className="hover:bg-slate-50/80 transition-colors">
                    <td className="py-3 px-4 font-mono font-bold text-slate-900">
                      {st.station_code}
                    </td>
                    <td className="py-3 px-4 font-semibold text-slate-800">
                      {st.name}
                    </td>
                    <td className="py-3 px-4 font-mono text-slate-600">
                      <div className="flex items-center gap-1">
                        <MapPin className="h-3 w-3 text-slate-400 shrink-0" />
                        <span>
                          {st.latitude != null && st.longitude != null
                            ? `${st.latitude.toFixed(4)}, ${st.longitude.toFixed(4)}`
                            : 'Chưa có tọa độ'}
                        </span>
                      </div>
                    </td>
                    <td className="py-3 px-4 text-slate-500 max-w-[200px] truncate">
                      {st.address || '—'}
                    </td>
                    <td className="py-3 px-4">
                      {st.active ? (
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">
                          <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
                          Hoạt động
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-50 text-amber-700 border border-amber-200">
                          <span className="w-1.5 h-1.5 rounded-full bg-amber-500" />
                          Tạm dừng
                        </span>
                      )}
                    </td>
                    <td className="py-3 px-4 font-mono font-semibold text-slate-700">
                      {st.records_count ? st.records_count.toLocaleString() : (st.has_data ? 'Có DL' : '0')}
                    </td>
                    <td className="py-3 px-4 text-right">
                      <div className="flex items-center justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => handleOpenEdit(st)}
                          className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-600 hover:text-slate-900 transition"
                          title="Chỉnh sửa trạm"
                        >
                          <Edit className="h-3.5 w-3.5" />
                        </button>
                        {st.has_data && (
                          <button
                            type="button"
                            onClick={() => handleExport(st.station_code)}
                            disabled={exportingCode === st.station_code}
                            className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-600 hover:text-slate-900 transition disabled:opacity-50"
                            title="Xuất CSV chuỗi đo đạc"
                          >
                            <Download className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Modals */}
      <StationModal
        isOpen={isStationModalOpen}
        onClose={() => setIsStationModalOpen(false)}
        station={editingStation}
        onSuccess={fetchStations}
      />
    </div>
  );
};
