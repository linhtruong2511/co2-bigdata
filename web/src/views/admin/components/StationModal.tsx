import React, { useState, useEffect } from 'react';
import { X, Save, Radio } from 'lucide-react';
import { co2Service } from '../../../services/co2Api.ts';
import { apiError } from '../../../services/adminApi.ts';
import { AOI } from '../../../config/domain.ts';
import type { IGroundStationItem, IStationCreatePayload, IStationUpdatePayload } from '../../../types/co2.ts';

interface Props {
  isOpen: boolean;
  onClose: () => void;
  station: IGroundStationItem | null; // null => Add mode, object => Edit mode
  onSuccess: () => void;
}

export const StationModal: React.FC<Props> = ({ isOpen, onClose, station, onSuccess }) => {
  const isEdit = Boolean(station);

  const [code, setCode] = useState<string>('');
  const [name, setName] = useState<string>('');
  const [lat, setLat] = useState<string>('');
  const [lon, setLon] = useState<string>('');
  const [address, setAddress] = useState<string>('');
  const [province, setProvince] = useState<string>('');
  const [stationType, setStationType] = useState<string>('');
  const [active, setActive] = useState<boolean>(true);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (station) {
      setCode(station.station_code);
      setName(station.name);
      setLat(station.latitude == null ? '' : String(station.latitude));
      setLon(station.longitude == null ? '' : String(station.longitude));
      setAddress(station.address || '');
      setProvince(station.province || '');
      setStationType(station.station_type || '');
      setActive(station.active);
    } else {
      setCode('');
      setName('');
      setLat('');
      setLon('');
      setAddress('');
      setProvince('');
      setStationType('');
      setActive(true);
    }
    setErrorMsg(null);
  }, [station, isOpen]);

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);

    // Sửa trạm chưa có tọa độ hợp lệ: được để trống cả hai ô (không đổi tọa độ)
    const keepCoords = isEdit && !lat.trim() && !lon.trim();
    const latNum = parseFloat(lat);
    const lonNum = parseFloat(lon);

    if (!keepCoords) {
      if (isNaN(latNum) || latNum < AOI.min_lat || latNum > AOI.max_lat) {
        setErrorMsg(`Vĩ độ không hợp lệ (vùng nghiên cứu: ${AOI.min_lat}–${AOI.max_lat}°N).`);
        return;
      }
      if (isNaN(lonNum) || lonNum < AOI.min_lon || lonNum > AOI.max_lon) {
        setErrorMsg(`Kinh độ không hợp lệ (vùng nghiên cứu: ${AOI.min_lon}–${AOI.max_lon}°E).`);
        return;
      }
    }
    if (!name.trim()) {
      setErrorMsg('Tên trạm không được để trống.');
      return;
    }

    setIsSubmitting(true);
    try {
      if (isEdit && station) {
        const payload: IStationUpdatePayload = {
          name: name.trim(),
          ...(keepCoords ? {} : { latitude: latNum, longitude: lonNum }),
          address: address.trim() || null,
          province: province.trim() || null,
          station_type: stationType.trim() || null,
          active,
        };
        await co2Service.updateGroundStation(station.station_code, payload);
      } else {
        if (!code.trim()) {
          setErrorMsg('Mã trạm không được để trống.');
          setIsSubmitting(false);
          return;
        }
        const payload: IStationCreatePayload = {
          station_code: code.trim(),
          name: name.trim(),
          latitude: latNum,
          longitude: lonNum,
          address: address.trim() || undefined,
          province: province.trim() || undefined,
          station_type: stationType.trim() || undefined,
          active,
        };
        await co2Service.createGroundStation(payload);
      }
      onSuccess();
      onClose();
    } catch (err) {
      setErrorMsg(apiError(err));
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-xs p-4">
      <div className="bg-white rounded-2xl border border-slate-200 shadow-xl max-w-lg w-full overflow-hidden select-none">
        {/* Modal Header */}
        <div className="px-6 py-4 border-b border-slate-100 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-emerald-50 text-emerald-600 flex items-center justify-center text-sm border border-emerald-100">
              <Radio className="h-4 w-4" />
            </div>
            <div>
              <h3 className="text-sm font-bold text-slate-900">
                {isEdit ? 'Chỉnh Sửa Trạm Quan Trắc' : 'Thêm Mới Trạm Quan Trắc'}
              </h3>
              <p className="text-[11px] text-slate-500">Chỉ sửa danh mục trạm (PostgreSQL/PostGIS); số đo không sửa được ở đây</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-slate-400 hover:text-slate-600 p-1.5 rounded-lg hover:bg-slate-50 transition"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Modal Form */}
        <form onSubmit={handleSubmit} className="p-6 space-y-4">
          {errorMsg && (
            <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-700">
              {errorMsg}
            </div>
          )}

          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-bold text-slate-700 mb-1">Mã Trạm (station_code)</label>
              <input
                type="text"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                disabled={isEdit}
                placeholder="VD: QN_TRAM_01"
                className="w-full bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 text-xs font-mono font-semibold focus:outline-none focus:border-emerald-500 disabled:opacity-60"
                required
              />
            </div>
            <div>
              <label className="block text-xs font-bold text-slate-700 mb-1">Trạng Thái Hoạt Động</label>
              <select
                value={active ? 'active' : 'inactive'}
                onChange={(e) => setActive(e.target.value === 'active')}
                className="w-full bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 text-xs font-semibold focus:outline-none focus:border-emerald-500"
              >
                <option value="active">Bình thường (Active)</option>
                <option value="inactive">Tạm dừng / Bảo trì</option>
              </select>
            </div>
          </div>

          <div>
            <label className="block text-xs font-bold text-slate-700 mb-1">Tên Trạm Quan Trắc</label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="VD: Trạm quan trắc Hạ Long"
              className="w-full bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 text-xs focus:outline-none focus:border-emerald-500"
              required
            />
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-bold text-slate-700 mb-1">Tỉnh / Thành phố</label>
              <input
                type="text"
                value={province}
                onChange={(e) => setProvince(e.target.value)}
                placeholder="VD: Quảng Ninh"
                className="w-full bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 text-xs focus:outline-none focus:border-emerald-500"
              />
            </div>
            <div>
              <label className="block text-xs font-bold text-slate-700 mb-1">Loại trạm</label>
              <input
                type="text"
                value={stationType}
                onChange={(e) => setStationType(e.target.value)}
                placeholder="VD: Khí thải"
                className="w-full bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 text-xs focus:outline-none focus:border-emerald-500"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-bold text-slate-700 mb-1">Vĩ Độ (Latitude)</label>
              <input
                type="number"
                step="any"
                value={lat}
                onChange={(e) => setLat(e.target.value)}
                placeholder="VD: 20.95"
                className="w-full bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 text-xs font-mono focus:outline-none focus:border-emerald-500"
                required={!isEdit}
              />
            </div>
            <div>
              <label className="block text-xs font-bold text-slate-700 mb-1">Kinh Độ (Longitude)</label>
              <input
                type="number"
                step="any"
                value={lon}
                onChange={(e) => setLon(e.target.value)}
                placeholder="VD: 107.07"
                className="w-full bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 text-xs font-mono focus:outline-none focus:border-emerald-500"
                required={!isEdit}
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-bold text-slate-700 mb-1">Địa Chỉ / Vị Trí Lắp Đặt</label>
            <input
              type="text"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              placeholder="VD: Hạ Long, Quảng Ninh"
              className="w-full bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 text-xs focus:outline-none focus:border-emerald-500"
            />
          </div>

          {/* Form Actions */}
          <div className="pt-4 border-t border-slate-100 flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={isSubmitting}
              className="px-4 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-100 rounded-xl transition"
            >
              Hủy
            </button>
            <button
              type="submit"
              disabled={isSubmitting}
              className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold text-white bg-emerald-600 hover:bg-emerald-700 rounded-xl shadow-xs transition disabled:opacity-50"
            >
              <Save className="h-4 w-4" />
              <span>{isSubmitting ? 'Đang lưu...' : 'Lưu Thay Đổi'}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
