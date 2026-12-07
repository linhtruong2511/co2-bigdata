import React, { useState, useEffect, useRef } from 'react';
import { Play, Loader2 } from 'lucide-react';
import { co2Service } from '../../../services/co2Api.ts';

interface Props {
  onIngestComplete?: () => void;
}

export const SatelliteIngestConsole: React.FC<Props> = ({ onIngestComplete }) => {
  const [satellite, setSatellite] = useState<string>('OCO2');
  const [limit, setLimit] = useState<number>(5);
  const [force, setForce] = useState<boolean>(false);
  const [isStarting, setIsStarting] = useState<boolean>(false);
  const [ingestState, setIngestState] = useState<any>(null);
  const pollingRef = useRef<any>(null);

  const checkStatus = async () => {
    try {
      const state = await co2Service.getIngestStatus();
      setIngestState(state);
      if (state.status === 'running') {
        if (!pollingRef.current) {
          pollingRef.current = setInterval(checkStatus, 1000);
        }
      } else {
        if (pollingRef.current) {
          clearInterval(pollingRef.current);
          pollingRef.current = null;
        }
        if (state.status === 'completed' && onIngestComplete) {
          onIngestComplete();
        }
      }
    } catch (e) {
      console.warn('Error checking ingest status:', e);
    }
  };

  useEffect(() => {
    checkStatus();
    return () => {
      if (pollingRef.current) clearInterval(pollingRef.current);
    };
  }, []);

  const handleStartIngest = async () => {
    setIsStarting(true);
    try {
      await co2Service.startIngest({
        satellite,
        limit: limit > 0 ? limit : null,
        force,
      });
      checkStatus();
    } catch (err: any) {
      alert(err.response?.data?.detail || 'Lỗi khởi chạy tiến trình import vệ tinh');
    } finally {
      setIsStarting(false);
    }
  };

  const isRunning = ingestState?.status === 'running';
  const totalFiles = ingestState?.total_files || 1;
  const processed = (ingestState?.processed_files || 0) + (ingestState?.skipped_files || 0);
  const percent = Math.min(100, Math.round((processed / totalFiles) * 100));

  return (
    <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-xs">
      <div className="flex items-center justify-between pb-4 border-b border-slate-100">
        <div>
          <h2 className="text-sm font-bold text-slate-900 uppercase tracking-wider">
            Bảng Điều Khiển Nạp Dữ Liệu Vệ Tinh (Ingest Console)
          </h2>
          <p className="text-[11px] text-slate-500">
            Chuyển đổi dữ liệu NetCDF-4/HDF-5 sang Parquet phân vùng (`year=YYYY/month=MM/`)
          </p>
        </div>
      </div>

      {/* Ingest Control Form */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 mt-5">
        <div>
          <label className="block text-[11px] font-bold text-slate-600 uppercase tracking-wider mb-1.5">
            Nguồn Vệ Tinh
          </label>
          <select
            value={satellite}
            onChange={(e) => setSatellite(e.target.value)}
            disabled={isRunning}
            className="w-full bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 text-xs text-slate-900 font-semibold focus:outline-none focus:border-emerald-500"
          >
            <option value="OCO2">NASA OCO-2 (.nc4)</option>
            <option value="GOSAT2">JAXA GOSAT-2 (.h5)</option>
          </select>
        </div>

        <div>
          <label className="block text-[11px] font-bold text-slate-600 uppercase tracking-wider mb-1.5">
            Số Lượng File Import
          </label>
          <select
            value={limit}
            onChange={(e) => setLimit(Number(e.target.value))}
            disabled={isRunning}
            className="w-full bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 text-xs text-slate-900 font-semibold focus:outline-none focus:border-emerald-500"
          >
            <option value={5}>5 file (Thử nghiệm nhanh)</option>
            <option value={20}>20 file (~2.5 triệu điểm)</option>
            <option value={100}>100 file (~13 triệu điểm)</option>
            <option value={0}>Toàn bộ kho dữ liệu (/data/raw)</option>
          </select>
        </div>

        <div className="flex items-center pt-5">
          <label className="inline-flex items-center gap-2 text-xs text-slate-700 cursor-pointer font-medium">
            <input
              type="checkbox"
              checked={force}
              onChange={(e) => setForce(e.target.checked)}
              disabled={isRunning}
              className="rounded border-slate-300 text-emerald-600 focus:ring-emerald-500"
            />
            <span>Ghi đè file Parquet cũ</span>
          </label>
        </div>

        <div className="flex items-end">
          <button
            type="button"
            onClick={handleStartIngest}
            disabled={isRunning || isStarting}
            className="w-full px-4 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs shadow-sm transition flex items-center justify-center gap-2 cursor-pointer disabled:opacity-50"
          >
            {isRunning ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin text-white" />
                <span>Đang xử lý ngầm...</span>
              </>
            ) : (
              <>
                <Play className="h-4 w-4 fill-white" />
                <span>Bắt Đầu Import Ngầm</span>
              </>
            )}
          </button>
        </div>
      </div>

      {/* Ingestion Live Progress Banner */}
      {ingestState && ingestState.status !== 'idle' && (
        <div className="mt-5 p-5 rounded-2xl bg-slate-50 border border-slate-200">
          <div className="flex items-center justify-between mb-2">
            <div className="flex items-center gap-2.5">
              <span
                className={`px-2.5 py-0.5 rounded-full text-[10px] font-bold border ${
                  isRunning
                    ? 'bg-amber-50 text-amber-700 border-amber-200 animate-pulse'
                    : ingestState.status === 'completed'
                    ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                    : 'bg-rose-50 text-rose-700 border-rose-200'
                }`}
              >
                {isRunning ? 'Đang Ingest...' : ingestState.status === 'completed' ? 'Hoàn tất!' : 'Thất bại'}
              </span>
              <span className="text-xs text-slate-700 font-medium">
                Đã xử lý {processed}/{totalFiles} files ({ingestState.processed_files || 0} nén mới, {ingestState.skipped_files || 0} bỏ qua)
              </span>
            </div>
            <span className="text-sm font-mono font-bold text-emerald-700">{percent}%</span>
          </div>

          <div className="w-full h-2 bg-slate-200 rounded-full overflow-hidden mb-3">
            <div
              className="h-full bg-gradient-to-r from-emerald-500 to-teal-400 rounded-full transition-all duration-300"
              style={{ width: `${percent}%` }}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between text-[11px] text-slate-500 font-mono gap-2">
            <div className="truncate max-w-md text-slate-700">
              File: {ingestState.current_file || 'Chờ tác vụ...'}
            </div>
            <div className="flex items-center gap-4">
              <span>Soundings: {(ingestState.total_records || 0).toLocaleString()}</span>
              <span>Thời gian: {ingestState.elapsed_seconds || 0}s</span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
