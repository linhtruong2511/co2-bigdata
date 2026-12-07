import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  Layers,
  CheckCircle2,
  AlertTriangle,
  RotateCw,
  FileCheck,
  HardDrive,
  Database,
  FileBox,
  FolderSync,
  Loader2,
  X,
  Sparkles,
} from 'lucide-react';
import { co2Service } from '../../services/co2Api.ts';
import type { IPartitionTreeYear } from '../../types/co2.ts';
import { ParquetTreeCatalog } from './components/ParquetTreeCatalog.tsx';
import { RawFilesModal } from './components/RawFilesModal.tsx';

export const SatelliteDataManager: React.FC = () => {
  const [treeData, setTreeData] = useState<IPartitionTreeYear[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [searchSat, setSearchSat] = useState<string>('all');
  const [isVerifying, setIsVerifying] = useState<boolean>(false);
  const [verifyResult, setVerifyResult] = useState<{
    status: string;
    total_files: number;
    errors: any[];
  } | null>(null);

  // Raw files stats & modal state
  const [isRawModalOpen, setIsRawModalOpen] = useState<boolean>(false);
  const [rawStats, setRawStats] = useState<{
    total: number;
    unprocessed: number;
    imported: number;
  }>({ total: 0, unprocessed: 0, imported: 0 });

  // Live Ingest State & Progress Management
  const [ingestState, setIngestState] = useState<any>(null);
  const [isStatusDismissed, setIsStatusDismissed] = useState<boolean>(false);
  const pollingRef = useRef<any>(null);

  const checkIngestStatus = useCallback(async () => {
    try {
      const state = await co2Service.getIngestStatus();
      setIngestState(state);

      if (state.status === 'running') {
        setIsStatusDismissed(false);
        if (!pollingRef.current) {
          pollingRef.current = setInterval(checkIngestStatus, 1000);
        }
      } else {
        if (pollingRef.current) {
          clearInterval(pollingRef.current);
          pollingRef.current = null;
        }
        // If completed or failed, refresh data once
        if (state.status === 'completed' || state.status === 'completed_with_errors') {
          fetchTreeData();
          fetchRawStats();
        }
      }
    } catch (err) {
      console.warn('Error polling ingest status:', err);
    }
  }, []);

  const startPolling = useCallback(() => {
    setIsStatusDismissed(false);
    checkIngestStatus();
    if (!pollingRef.current) {
      pollingRef.current = setInterval(checkIngestStatus, 1000);
    }
  }, [checkIngestStatus]);

  const fetchTreeData = useCallback(async () => {
    setIsLoading(true);
    try {
      const satParam = searchSat === 'all' ? undefined : searchSat;
      const data = await co2Service.getSatellitePartitionsTree(satParam);
      setTreeData(data);
    } catch (err) {
      console.warn('Failed to load satellite partitions tree:', err);
    } finally {
      setIsLoading(false);
    }
  }, [searchSat]);

  const fetchRawStats = useCallback(async () => {
    try {
      const sat = searchSat === 'all' ? 'OCO2' : searchSat;
      const res = await co2Service.getSatelliteRawFiles(sat, 'all');
      setRawStats({
        total: res.total_raw,
        unprocessed: res.unprocessed_count,
        imported: res.imported_count,
      });
    } catch (err) {
      console.warn('Failed to fetch raw files stats:', err);
    }
  }, [searchSat]);

  useEffect(() => {
    fetchTreeData();
    fetchRawStats();
    checkIngestStatus();
    return () => {
      if (pollingRef.current) clearInterval(pollingRef.current);
    };
  }, [fetchTreeData, fetchRawStats, checkIngestStatus]);

  const handleVerifyLake = async () => {
    setIsVerifying(true);
    try {
      const res = await co2Service.verifySatelliteLake();
      setVerifyResult(res);
    } catch (err: any) {
      alert('Lỗi kiểm tra toàn vẹn: ' + (err.response?.data?.detail || err.message));
    } finally {
      setIsVerifying(false);
    }
  };

  const handleRefreshAll = () => {
    fetchTreeData();
    fetchRawStats();
    checkIngestStatus();
  };

  const handleIngestStarted = () => {
    setIsStatusDismissed(false);
    startPolling();
    fetchRawStats();
  };

  // Computed summary values for KPI cards
  const totalSoundings = useMemo(() => {
    return treeData.reduce((sum, y) => sum + (y.total_soundings || 0), 0);
  }, [treeData]);

  const totalSizeMb = useMemo(() => {
    return treeData.reduce((sum, y) => sum + (y.total_size_mb || 0), 0);
  }, [treeData]);

  const totalFiles = useMemo(() => {
    return treeData.reduce((sum, y) => sum + (y.total_files || 0), 0);
  }, [treeData]);

  const totalMonths = useMemo(() => {
    return treeData.reduce((sum, y) => sum + (y.months?.length || 0), 0);
  }, [treeData]);

  const progressPercent = useMemo(() => {
    if (!rawStats.total || rawStats.total === 0) return 0;
    return Math.min(100, Math.round((rawStats.imported / rawStats.total) * 100));
  }, [rawStats]);

  // Ingest status computation
  const isIngesting = ingestState?.status === 'running';
  const isIngestCompleted = ingestState?.status === 'completed' || ingestState?.status === 'completed_with_errors';
  const isIngestFailed = ingestState?.status === 'failed';
  const showIngestStatus = !isStatusDismissed && (isIngesting || isIngestCompleted || isIngestFailed);

  const ingestTotalFiles = ingestState?.total_files || 1;
  const ingestProcessed = (ingestState?.processed_files || 0) + (ingestState?.skipped_files || 0);
  const ingestPercent = Math.min(100, Math.round((ingestProcessed / ingestTotalFiles) * 100));

  return (
    <div className="space-y-6 max-w-7xl mx-auto pb-12">
      {/* Title & Top Toolbar with strictly aligned single-row buttons */}
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4 pb-5 border-b border-slate-200">
        <div>
          <h1 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            Quản Trị Dữ Liệu CO2 Vệ Tinh
          </h1>
          <p className="mt-1 text-xs text-slate-500">
            Quản lý kho phân vùng Parquet, quét và nạp dữ liệu thô NetCDF4/HDF5, kiểm tra toàn vẹn và trích xuất dữ liệu đa cấp.
          </p>
        </div>

        {/* 3 Action Buttons in a single, perfectly aligned horizontal row */}
        <div className="flex items-center gap-2.5 shrink-0 flex-nowrap">
          <button
            type="button"
            onClick={() => setIsRawModalOpen(true)}
            className="h-9 px-4 rounded-xl bg-emerald-600 hover:bg-emerald-700 active:bg-emerald-800 text-white text-xs font-semibold shadow-xs transition inline-flex items-center justify-center gap-2 whitespace-nowrap cursor-pointer"
            title="Quét thư mục raw và hiển thị danh sách các tệp chưa được xử lý"
          >
            <FolderSync className="h-4 w-4 shrink-0" />
            <span>Quét Tệp Thô ({rawStats.unprocessed} chưa nạp)</span>
          </button>

          <button
            type="button"
            onClick={handleVerifyLake}
            disabled={isVerifying}
            className="h-9 px-4 rounded-xl bg-white hover:bg-slate-50 active:bg-slate-100 text-slate-700 text-xs font-semibold border border-slate-200 transition shadow-2xs inline-flex items-center justify-center gap-2 whitespace-nowrap cursor-pointer disabled:opacity-50"
            title="Quét toàn bộ file Parquet bằng DuckDB để kiểm tra lỗi hoặc hỏng hóc"
          >
            <FileCheck className={`h-4 w-4 text-blue-600 shrink-0 ${isVerifying ? 'animate-spin' : ''}`} />
            <span>{isVerifying ? 'Đang kiểm tra...' : 'Kiểm tra toàn vẹn'}</span>
          </button>

          <button
            type="button"
            onClick={handleRefreshAll}
            className="h-9 px-4 rounded-xl bg-white hover:bg-slate-50 active:bg-slate-100 text-slate-700 text-xs font-semibold border border-slate-200 transition shadow-2xs inline-flex items-center justify-center gap-2 whitespace-nowrap cursor-pointer"
          >
            <RotateCw className="h-4 w-4 text-slate-600 shrink-0" />
            <span>Làm mới</span>
          </button>
        </div>
      </div>

      {/* Verify Result Alert */}
      {verifyResult && (
        <div
          className={`p-4.5 rounded-2xl border flex items-center justify-between text-xs ${
            verifyResult.status === 'ok'
              ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
              : 'bg-amber-50 border-amber-200 text-amber-800'
          }`}
        >
          <div className="flex items-center gap-3">
            {verifyResult.status === 'ok' ? (
              <CheckCircle2 className="h-4.5 w-4.5 text-emerald-600 shrink-0" />
            ) : (
              <AlertTriangle className="h-4.5 w-4.5 text-amber-600 shrink-0" />
            )}
            <span>
              {verifyResult.status === 'ok'
                ? `Kiểm tra toàn vẹn thành công: Đã quét ${verifyResult.total_files} file Parquet trong kho, không phát hiện lỗi cấu trúc nào.`
                : `Phát hiện ${verifyResult.errors?.length || 0} file Parquet bị lỗi cấu trúc dữ liệu.`}
            </span>
          </div>
          <button
            type="button"
            onClick={() => setVerifyResult(null)}
            className="p-1 rounded-lg text-slate-400 hover:text-slate-600 hover:bg-slate-200/50 transition cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {/* 3 KPI CARDS SECTION (Generous padding p-6 for a clean, non-cramped look) */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
        {/* Card 1: Total Soundings */}
        <div className="bg-white rounded-2xl border border-slate-200/90 p-6 shadow-xs flex items-center justify-between transition-all hover:border-slate-300">
          <div>
            <span className="text-[11px] font-bold text-slate-400 uppercase tracking-wider block mb-2">
              Tổng Điểm Đo CO2 (Soundings)
            </span>
            <div className="text-2xl font-extrabold font-mono text-slate-900 tracking-tight">
              {isLoading ? '...' : totalSoundings.toLocaleString()}
            </div>
            <p className="mt-2 text-[11px] text-emerald-600 flex items-center gap-1.5 font-medium">
              <CheckCircle2 className="h-3.5 w-3.5" />
              <span>Sẵn sàng phân tích OLAP DuckDB</span>
            </p>
          </div>
          <div className="w-13 h-13 rounded-2xl bg-emerald-50 text-emerald-600 flex items-center justify-center border border-emerald-100 shadow-2xs shrink-0">
            <Database className="h-6 w-6" />
          </div>
        </div>

        {/* Card 2: Lake Storage & Partitions */}
        <div className="bg-white rounded-2xl border border-slate-200/90 p-6 shadow-xs flex items-center justify-between transition-all hover:border-slate-300">
          <div>
            <span className="text-[11px] font-bold text-slate-400 uppercase tracking-wider block mb-2">
              Dung Lượng & Kho Parquet
            </span>
            <div className="text-2xl font-extrabold font-mono text-purple-700 tracking-tight">
              {isLoading
                ? '...'
                : totalSizeMb >= 1024
                ? `${(totalSizeMb / 1024).toFixed(2)} GB`
                : `${totalSizeMb.toFixed(1)} MB`}
            </div>
            <p className="mt-2 text-[11px] text-slate-500 font-medium">
              {totalFiles} tệp ({treeData.length} năm &bull; {totalMonths} phân vùng)
            </p>
          </div>
          <div className="w-13 h-13 rounded-2xl bg-purple-50 text-purple-600 flex items-center justify-center border border-purple-100 shadow-2xs shrink-0">
            <HardDrive className="h-6 w-6" />
          </div>
        </div>

        {/* Card 3: Raw Ingestion Progress */}
        <div className="bg-white rounded-2xl border border-slate-200/90 p-6 shadow-xs flex items-center justify-between transition-all hover:border-slate-300">
          <div className="flex-1 pr-3">
            <div className="flex items-center justify-between mb-2">
              <span className="text-[11px] font-bold text-slate-400 uppercase tracking-wider">
                Tiến Độ Xử Lý Dữ Liệu Thô
              </span>
              <span className="text-xs font-mono font-bold text-amber-600">
                {progressPercent}%
              </span>
            </div>
            <div className="text-2xl font-extrabold font-mono text-slate-900 tracking-tight">
              {rawStats.imported}/{rawStats.total}
              <span className="text-xs font-normal text-slate-500 ml-1.5">files</span>
            </div>
            <div className="w-full h-1.5 bg-slate-100 rounded-full mt-2.5 overflow-hidden">
              <div
                className="h-full bg-gradient-to-r from-amber-500 to-emerald-500 rounded-full transition-all duration-300"
                style={{ width: `${progressPercent}%` }}
              />
            </div>
            <div className="mt-2 text-[11px] text-amber-700 font-medium flex items-center justify-between">
              <span>Còn {rawStats.unprocessed} tệp chưa xử lý</span>
              <button
                type="button"
                onClick={() => setIsRawModalOpen(true)}
                className="underline hover:text-amber-800 cursor-pointer font-bold"
              >
                Xem & Nạp
              </button>
            </div>
          </div>
          <div className="w-13 h-13 rounded-2xl bg-amber-50 text-amber-600 flex items-center justify-center border border-amber-100 shadow-2xs shrink-0">
            <FileBox className="h-6 w-6" />
          </div>
        </div>
      </div>

      {/* LIVE INGESTION STATUS BANNER (Replaces redundant Ingest Console form) */}
      {showIngestStatus && (
        <div
          className={`p-5 rounded-2xl border transition-all animate-in fade-in duration-200 ${
            isIngesting
              ? 'bg-slate-50 border-amber-200 shadow-xs'
              : isIngestCompleted
              ? 'bg-emerald-50/70 border-emerald-200 text-emerald-900 shadow-xs'
              : 'bg-rose-50 border-rose-200 text-rose-900 shadow-xs'
          }`}
        >
          <div className="flex items-center justify-between mb-2.5">
            <div className="flex items-center gap-3">
              <span
                className={`px-3 py-1 rounded-full text-[11px] font-bold border flex items-center gap-1.5 ${
                  isIngesting
                    ? 'bg-amber-100/90 text-amber-800 border-amber-300 animate-pulse'
                    : isIngestCompleted
                    ? 'bg-emerald-100 text-emerald-800 border-emerald-300'
                    : 'bg-rose-100 text-rose-800 border-rose-300'
                }`}
              >
                {isIngesting ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    <span>Đang Ingest dữ liệu ngầm...</span>
                  </>
                ) : isIngestCompleted ? (
                  <>
                    <Sparkles className="h-3.5 w-3.5 text-emerald-600" />
                    <span>Nạp Dữ Liệu Thành Công!</span>
                  </>
                ) : (
                  <>
                    <AlertTriangle className="h-3.5 w-3.5 text-rose-600" />
                    <span>Nạp Dữ Liệu Thất Bại</span>
                  </>
                )}
              </span>

              <span className="text-xs font-semibold text-slate-800">
                {isIngesting
                  ? `Đã xử lý ${ingestProcessed}/${ingestTotalFiles} files (${ingestState?.processed_files || 0} mới, ${ingestState?.skipped_files || 0} bỏ qua)`
                  : `Đã hoàn tất xử lý ${ingestState?.total_files || 0} files (${ingestState?.processed_files || 0} nén mới, ${ingestState?.skipped_files || 0} bỏ qua) — Tổng ${(ingestState?.total_records || 0).toLocaleString()} soundings trong ${ingestState?.elapsed_seconds || 0}s.`}
              </span>
            </div>

            <div className="flex items-center gap-3">
              {isIngesting && (
                <span className="text-sm font-mono font-bold text-emerald-700">
                  {ingestPercent}%
                </span>
              )}
              <button
                type="button"
                onClick={() => setIsStatusDismissed(true)}
                className="text-slate-400 hover:text-slate-600 font-bold p-1 rounded-lg hover:bg-slate-200/50 transition cursor-pointer"
                title="Đóng thông báo"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>

          {/* Progress Bar when running */}
          {isIngesting && (
            <div className="w-full h-2 bg-slate-200 rounded-full overflow-hidden mb-3">
              <div
                className="h-full bg-gradient-to-r from-emerald-500 via-teal-400 to-blue-500 rounded-full transition-all duration-300"
                style={{ width: `${ingestPercent}%` }}
              />
            </div>
          )}

          {/* Details row */}
          <div className="flex flex-wrap items-center justify-between text-[11px] text-slate-500 font-mono gap-2 pt-1 border-t border-slate-200/60">
            <div className="truncate max-w-lg text-slate-700">
              {isIngesting ? (
                <>File đang nén: <strong className="text-slate-900">{ingestState?.current_file || 'Đang chuẩn bị...'}</strong></>
              ) : (
                <span className="text-emerald-700 font-sans font-medium">
                  Dữ liệu Parquet Lake và các thẻ KPI đã được tự động làm mới đồng bộ.
                </span>
              )}
            </div>
            <div className="flex items-center gap-4">
              <span>Soundings: {(ingestState?.total_records || 0).toLocaleString()}</span>
              <span>Thời gian: {ingestState?.elapsed_seconds || 0}s</span>
            </div>
          </div>
        </div>
      )}

      {/* PARQUET TREE CATALOG SECTION */}
      <div className="space-y-3.5">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-blue-50 text-blue-600 flex items-center justify-center border border-blue-100 shadow-2xs">
              <Layers className="h-4.5 w-4.5" />
            </div>
            <div>
              <h2 className="text-sm font-bold text-slate-900 uppercase tracking-wider">
                Danh Mục Cây Phân Vùng Parquet
              </h2>
              <p className="text-[11px] text-slate-500">
                Nhấp vào từng thư mục để mở rộng và thực hiện trích xuất dữ liệu linh hoạt.
              </p>
            </div>
          </div>

          {/* Satellite Filter */}
          <div className="flex items-center gap-2">
            <span className="text-xs text-slate-500 font-medium">Lọc vệ tinh:</span>
            <select
              value={searchSat}
              onChange={(e) => setSearchSat(e.target.value)}
              className="bg-slate-50 border border-slate-200 rounded-xl px-3 py-1.5 text-xs text-slate-800 font-semibold focus:outline-none focus:border-emerald-500"
            >
              <option value="all">Tất cả nguồn</option>
              <option value="OCO2">NASA OCO-2</option>
              <option value="GOSAT2">JAXA GOSAT-2</option>
            </select>
          </div>
        </div>

        {/* Tree Catalog Table Component */}
        <ParquetTreeCatalog
          tree={treeData}
          isLoading={isLoading}
          satellite={searchSat}
        />
      </div>

      {/* MODAL: Quét & Chọn Tệp Thô */}
      <RawFilesModal
        isOpen={isRawModalOpen}
        onClose={() => setIsRawModalOpen(false)}
        onIngestStarted={handleIngestStarted}
      />
    </div>
  );
};
