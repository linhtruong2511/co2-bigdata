import React, { useState, useEffect, useMemo } from 'react';
import { createPortal } from 'react-dom';
import {
  X,
  Search,
  RotateCw,
  FileBox,
  CheckCircle2,
  AlertCircle,
  Play,
  Loader2,
} from 'lucide-react';
import { co2Service } from '../../../services/co2Api.ts';
import type { IRawFilesResponse } from '../../../types/co2.ts';

interface Props {
  isOpen: boolean;
  onClose: () => void;
  onIngestStarted: () => void;
}

export const RawFilesModal: React.FC<Props> = ({
  isOpen,
  onClose,
  onIngestStarted,
}) => {
  const [satellite, setSatellite] = useState<string>('OCO2');
  const [statusFilter, setStatusFilter] = useState<'all' | 'unprocessed'>('unprocessed');
  const [searchTerm, setSearchTerm] = useState<string>('');
  const [data, setData] = useState<IRawFilesResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [selectedPaths, setSelectedPaths] = useState<Set<string>>(new Set());
  const [force, setForce] = useState<boolean>(false);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const fetchRawFiles = async () => {
    setIsLoading(true);
    setErrorMsg(null);
    try {
      const res = await co2Service.getSatelliteRawFiles(satellite, 'all');
      setData(res);
      setSelectedPaths(new Set());
    } catch (err: any) {
      setErrorMsg(err.response?.data?.detail || 'Không thể tải danh sách tệp thô từ máy chủ.');
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    if (isOpen) {
      fetchRawFiles();
    }
  }, [isOpen, satellite]);

  const filteredFiles = useMemo(() => {
    if (!data?.files) return [];
    return data.files.filter((f) => {
      if (statusFilter === 'unprocessed' && f.status !== 'unprocessed') {
        return false;
      }
      if (searchTerm.trim()) {
        const term = searchTerm.toLowerCase();
        return (
          f.filename.toLowerCase().includes(term) ||
          String(f.year).includes(term) ||
          f.month.includes(term)
        );
      }
      return true;
    });
  }, [data, statusFilter, searchTerm]);

  const handleToggleSelectAll = () => {
    if (selectedPaths.size === filteredFiles.length && filteredFiles.length > 0) {
      setSelectedPaths(new Set());
    } else {
      const allPaths = new Set(filteredFiles.map((f) => f.full_path));
      setSelectedPaths(allPaths);
    }
  };

  const handleToggleFile = (path: string) => {
    const next = new Set(selectedPaths);
    if (next.has(path)) {
      next.delete(path);
    } else {
      next.add(path);
    }
    setSelectedPaths(next);
  };

  const selectedSizeMb = useMemo(() => {
    if (!data?.files) return 0;
    return data.files
      .filter((f) => selectedPaths.has(f.full_path))
      .reduce((sum, f) => sum + f.size_mb, 0);
  }, [data, selectedPaths]);

  const handleStartIngest = async () => {
    if (selectedPaths.size === 0) return;
    setIsSubmitting(true);
    setErrorMsg(null);
    try {
      await co2Service.ingestSelectedFiles({
        satellite,
        file_paths: Array.from(selectedPaths),
        force,
      });
      onIngestStarted();
      onClose();
    } catch (err: any) {
      setErrorMsg(err.response?.data?.detail || 'Lỗi khi kích hoạt tiến trình nạp tệp.');
    } finally {
      setIsSubmitting(false);
    }
  };

  if (!isOpen) return null;

  const modalNode = (
    <div className="fixed inset-0 z-[9999] flex items-center justify-center p-4 sm:p-6 bg-slate-900/75 backdrop-blur-xs transition-opacity animate-in fade-in duration-150">
      <div className="bg-white rounded-3xl shadow-2xl border border-slate-200/80 w-full max-w-5xl max-h-[92vh] flex flex-col overflow-hidden">
        {/* Modal Header with generous padding */}
        <div className="px-8 py-4 border-b border-slate-100 flex items-center justify-between bg-slate-50/80">
          <div className="flex items-center gap-3.5">
            <div className="w-11 h-11 rounded-2xl bg-emerald-50 text-emerald-600 flex items-center justify-center border border-emerald-100/80 shadow-xs">
              <FileBox className="h-6 w-6" />
            </div>
            <div>
              <h2 className="text-base font-bold text-slate-900 tracking-tight">
                Quét & Nạp Dữ Liệu Thô
              </h2>
              <p className="text-xs text-slate-500 mt-0.5">
                Tự động đối chiếu với Parquet Lake để nhận diện các tệp chưa được xử lý.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="w-9 h-9 rounded-xl text-slate-400 hover:text-slate-700 hover:bg-slate-200/60 flex items-center justify-center transition cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Filters and Controls Bar with generous padding */}
        <div className="px-8 py-5 border-b border-slate-100 bg-white space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-12 gap-3.5 items-end">
            {/* Satellite Source */}
            <div className="sm:col-span-3">
              <label className="block text-[11px] font-bold text-slate-500 uppercase tracking-wider mb-1.5">
                Nguồn Vệ Tinh
              </label>
              <select
                value={satellite}
                onChange={(e) => setSatellite(e.target.value)}
                disabled={isLoading || isSubmitting}
                className="w-full bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 text-xs text-slate-900 font-semibold focus:outline-none focus:border-emerald-500"
              >
                <option value="OCO2">NASA OCO-2 (.nc4)</option>
                <option value="GOSAT2">JAXA GOSAT-2 (.h5)</option>
              </select>
            </div>

            {/* Status Filter */}
            <div className="sm:col-span-3">
              <label className="block text-[11px] font-bold text-slate-500 uppercase tracking-wider mb-1.5">
                Trạng Thái Tệp
              </label>
              <div className="flex rounded-xl bg-slate-100 p-0.5 border border-slate-200">
                <button
                  type="button"
                  onClick={() => setStatusFilter('unprocessed')}
                  className={`flex-1 py-1.5 text-[11px] font-bold rounded-lg transition ${
                    statusFilter === 'unprocessed'
                      ? 'bg-white text-slate-900 shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Chưa xử lý
                </button>
                <button
                  type="button"
                  onClick={() => setStatusFilter('all')}
                  className={`flex-1 py-1.5 text-[11px] font-bold rounded-lg transition ${
                    statusFilter === 'all'
                      ? 'bg-white text-slate-900 shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Tất cả ({data?.total_raw || 0})
                </button>
              </div>
            </div>

            {/* Search Input */}
            <div className="sm:col-span-4">
              <label className="block text-[11px] font-bold text-slate-500 uppercase tracking-wider mb-1.5">
                Tìm kiếm tên tệp / Năm
              </label>
              <div className="relative">
                <Search className="absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
                <input
                  type="text"
                  placeholder="Lọc tên file, 2023, 11..."
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                  className="w-full pl-9 pr-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 focus:outline-none focus:border-emerald-500"
                />
              </div>
            </div>

            {/* Refresh Button */}
            <div className="sm:col-span-2 flex items-end">
              <button
                type="button"
                onClick={fetchRawFiles}
                disabled={isLoading || isSubmitting}
                className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold rounded-xl border border-slate-200 transition cursor-pointer"
              >
                <RotateCw className={`h-3 w-3 text-slate-600 ${isLoading ? 'animate-spin' : ''}`} />
                <span>Quét lại</span>
              </button>
            </div>
          </div>

          {/* Quick Counter Banner */}
          <div className="flex flex-wrap items-center justify-between text-xs py-2.5 px-4 rounded-xl bg-slate-50 border border-slate-200/80">
            <div className="flex items-center gap-4 text-slate-600">
              <span>
                Tổng số file quét được:{' '}
                <strong className="text-slate-900 font-mono">{data?.total_raw || 0}</strong>
              </span>
              <span>
                Chưa xử lý:{' '}
                <strong className="text-amber-600 font-mono font-bold">
                  {data?.unprocessed_count || 0}
                </strong>
              </span>
              <span>
                Đã nạp Parquet:{' '}
                <strong className="text-emerald-600 font-mono font-bold">
                  {data?.imported_count || 0}
                </strong>
              </span>
            </div>

            <div className="text-xs">
              <span className="text-slate-500">Đã chọn: </span>
              <strong className="text-emerald-700 font-mono font-bold">
                {selectedPaths.size} tệp ({selectedSizeMb.toFixed(1)} MB)
              </strong>
            </div>
          </div>
        </div>

        {/* Error Alert */}
        {errorMsg && (
          <div className="mx-8 mt-3 p-3.5 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-xs flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
            <span>{errorMsg}</span>
          </div>
        )}

        {/* Table Content */}
        <div className="flex-1 overflow-y-auto px-8 py-3">
          <table className="w-full text-left border-collapse text-xs">
            <thead className="sticky top-0 bg-white z-10">
              <tr className="border-b border-slate-200 text-slate-500 font-bold uppercase text-[10px] tracking-wider">
                <th className="py-3 px-3 w-10 text-center">
                  <input
                    type="checkbox"
                    checked={
                      filteredFiles.length > 0 &&
                      selectedPaths.size === filteredFiles.length
                    }
                    onChange={handleToggleSelectAll}
                    disabled={filteredFiles.length === 0}
                    className="rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 cursor-pointer"
                  />
                </th>
                <th className="py-3 px-3">Tên Tệp Dữ Liệu Thô</th>
                <th className="py-3 px-3 w-28">Năm/Tháng</th>
                <th className="py-3 px-3 w-28">Dung Lượng</th>
                <th className="py-3 px-3 w-40">Ngày Sửa Đổi</th>
                <th className="py-3 px-3 w-28 text-center">Trạng Thái</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {isLoading ? (
                <tr>
                  <td colSpan={6} className="py-14 text-center text-slate-400">
                    <Loader2 className="h-6 w-6 animate-spin mx-auto mb-2.5 text-emerald-600" />
                    Đang quét kho dữ liệu thô và đối chiếu Parquet Lake...
                  </td>
                </tr>
              ) : filteredFiles.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-14 text-center text-slate-400">
                    {statusFilter === 'unprocessed'
                      ? 'Tuyệt vời! Tất cả các tệp thô trong thư mục đã được nạp vào Parquet Lake.'
                      : 'Không tìm thấy tệp thô nào phù hợp với bộ lọc.'}
                  </td>
                </tr>
              ) : (
                filteredFiles.map((file) => {
                  const isSelected = selectedPaths.has(file.full_path);
                  const isImported = file.status === 'imported';
                  return (
                    <tr
                      key={file.full_path}
                      onClick={() => handleToggleFile(file.full_path)}
                      className={`cursor-pointer transition-colors ${
                        isSelected
                          ? 'bg-emerald-50/60 hover:bg-emerald-50'
                          : 'hover:bg-slate-50/80'
                      }`}
                    >
                      <td
                        className="py-2.5 px-3 text-center"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <input
                          type="checkbox"
                          checked={isSelected}
                          onChange={() => handleToggleFile(file.full_path)}
                          className="rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 cursor-pointer"
                        />
                      </td>
                      <td className="py-2.5 px-3 font-mono text-slate-800 font-medium truncate max-w-md">
                        <span title={file.filename}>{file.filename}</span>
                      </td>
                      <td className="py-2.5 px-3 font-mono text-slate-600">
                        {file.year ? `${file.year}/${file.month}` : 'Chưa rõ'}
                      </td>
                      <td className="py-2.5 px-3 font-mono font-semibold text-slate-700">
                        {file.size_mb} MB
                      </td>
                      <td className="py-2.5 px-3 text-slate-500 font-mono text-[11px]">
                        {file.modified_time}
                      </td>
                      <td className="py-2.5 px-3 text-center">
                        {isImported ? (
                          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">
                            <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                            Đã nạp
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-amber-50 text-amber-700 border border-amber-200">
                            <AlertCircle className="h-3 w-3 text-amber-600" />
                            Chưa xử lý
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Modal Footer with generous padding */}
        <div className="px-8 py-4 border-t border-slate-200 bg-slate-50 flex flex-col sm:flex-row items-center justify-between gap-3.5">
          <div className="flex items-center gap-2">
            <label className="inline-flex items-center gap-2 text-xs text-slate-700 cursor-pointer font-medium">
              <input
                type="checkbox"
                checked={force}
                onChange={(e) => setForce(e.target.checked)}
                className="rounded border-slate-300 text-emerald-600 focus:ring-emerald-500"
              />
              <span>Ghi đè file Parquet nếu đã tồn tại</span>
            </label>
          </div>

          <div className="flex items-center gap-3 w-full sm:w-auto">
            <button
              type="button"
              onClick={onClose}
              disabled={isSubmitting}
              className="px-4 py-2 rounded-xl bg-white hover:bg-slate-100 text-slate-700 font-bold text-xs border border-slate-200 transition cursor-pointer"
            >
              Đóng
            </button>
            <button
              type="button"
              onClick={handleStartIngest}
              disabled={selectedPaths.size === 0 || isSubmitting}
              className="flex-1 sm:flex-initial inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white font-bold text-xs shadow-sm transition cursor-pointer"
            >
              {isSubmitting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin text-white" />
                  <span>Đang khởi động...</span>
                </>
              ) : (
                <>
                  <Play className="h-3.5 w-3.5 fill-white" />
                  <span>Bắt Đầu Import ({selectedPaths.size}) Tệp Đã Chọn</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );

  return createPortal(modalNode, document.body);
};
