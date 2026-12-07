import React, { useState, useRef } from 'react';
import { X, Upload, Download, FileText, CheckCircle2, AlertCircle, Loader2 } from 'lucide-react';
import { API_BASE } from '../../../services/apiBase.ts';
import { co2Service } from '../../../services/co2Api.ts';
import type { IImportCsvResult } from '../../../types/co2.ts';

interface Props {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: () => void;
}

export const StationCsvImportModal: React.FC<Props> = ({ isOpen, onClose, onSuccess }) => {
  const [file, setFile] = useState<File | null>(null);
  const [previewRows, setPreviewRows] = useState<string[][]>([]);
  const [headers, setHeaders] = useState<string[]>([]);
  const [totalRowsCount, setTotalRowsCount] = useState<number>(0);
  const [isUploading, setIsUploading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [result, setResult] = useState<IImportCsvResult | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);

  if (!isOpen) return null;

  const handleFileChange = (selectedFile: File) => {
    setErrorMsg(null);
    setResult(null);

    if (!selectedFile.name.endsWith('.csv')) {
      setErrorMsg('Vui lòng chọn file có định dạng .csv');
      return;
    }

    setFile(selectedFile);

    const reader = new FileReader();
    reader.onload = (e) => {
      const text = e.target?.result as string;
      if (!text) return;

      const lines = text.trim().split(/\r\n|\n/).filter((l) => l.trim().length > 0);
      if (lines.length > 0) {
        const headerCols = lines[0].split(',').map((h) => h.trim());
        setHeaders(headerCols);

        const rows = lines.slice(1, 6).map((line) => line.split(',').map((c) => c.trim()));
        setPreviewRows(rows);
        setTotalRowsCount(lines.length - 1);
      }
    };
    reader.readAsText(selectedFile);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      handleFileChange(e.dataTransfer.files[0]);
    }
  };

  const handleUploadSubmit = async () => {
    if (!file) return;
    setIsUploading(true);
    setErrorMsg(null);

    try {
      const res = await co2Service.importStationMeasurementsCsv(file);
      setResult(res);
      onSuccess();
    } catch (err: any) {
      setErrorMsg(err.response?.data?.detail || 'Lỗi khi tải lên và lưu dữ liệu trạm.');
    } finally {
      setIsUploading(false);
    }
  };

  const handleReset = () => {
    setFile(null);
    setPreviewRows([]);
    setHeaders([]);
    setTotalRowsCount(0);
    setErrorMsg(null);
    setResult(null);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-xs p-4">
      <div className="bg-white rounded-2xl border border-slate-200 shadow-xl max-w-2xl w-full overflow-hidden select-none">
        {/* Header */}
        <div className="px-6 py-4 border-b border-slate-100 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-purple-50 text-purple-600 flex items-center justify-center text-sm border border-purple-100">
              <Upload className="h-4 w-4" />
            </div>
            <div>
              <h3 className="text-sm font-bold text-slate-900">
                Nạp Chuỗi Dữ Liệu Đo Đạc Từ File CSV
              </h3>
              <p className="text-[11px] text-slate-500">
                Nhập số liệu quan trắc khí và thông số khí tượng định kỳ vào PostgreSQL
              </p>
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

        {/* Content */}
        <div className="p-6 space-y-4">
          {/* Download Template Banner */}
          <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 flex items-center justify-between text-xs">
            <div className="flex items-center gap-2 text-slate-700 font-medium">
              <FileText className="h-4 w-4 text-emerald-600" />
              <span>Chưa có mẫu file chuẩn? Hãy tải file CSV mẫu đã chuẩn hóa cột:</span>
            </div>
            <a
              href={`${API_BASE}/admin/stations/template-csv`}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-50 hover:bg-emerald-100 text-emerald-800 font-bold border border-emerald-200 transition"
            >
              <Download className="h-3.5 w-3.5" />
              <span>Tải file CSV Mẫu</span>
            </a>
          </div>

          {/* Success Banner */}
          {result && (
            <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 space-y-1">
              <div className="flex items-center gap-2 font-bold text-sm">
                <CheckCircle2 className="h-5 w-5 text-emerald-600" />
                <span>Nạp Dữ Liệu Thành Công!</span>
              </div>
              <p>
                Đã thêm <strong className="font-mono text-emerald-900">{result.imported_records}</strong> bản ghi đo đạc vào CSDL cho các trạm: {result.affected_stations.join(', ')}.
              </p>
            </div>
          )}

          {/* Error Banner */}
          {errorMsg && (
            <div className="p-3.5 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-700 flex items-start gap-2">
              <AlertCircle className="h-4 w-4 text-rose-600 shrink-0 mt-0.5" />
              <span>{errorMsg}</span>
            </div>
          )}

          {/* Dropzone */}
          {!file ? (
            <div
              onDragOver={(e) => e.preventDefault()}
              onDrop={handleDrop}
              onClick={() => fileInputRef.current?.click()}
              className="border-2 border-dashed border-slate-300 hover:border-emerald-500 rounded-2xl p-8 text-center cursor-pointer transition bg-slate-50/50 hover:bg-emerald-50/20"
            >
              <input
                ref={fileInputRef}
                type="file"
                accept=".csv"
                className="hidden"
                onChange={(e) => e.target.files?.[0] && handleFileChange(e.target.files[0])}
              />
              <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-white border border-slate-200 text-slate-500 mb-3 shadow-xs">
                <Upload className="h-6 w-6 text-emerald-600" />
              </div>
              <div className="text-xs font-bold text-slate-800">
                Kéo thả file CSV vào đây hoặc click để chọn file
              </div>
              <div className="text-[11px] text-slate-400 mt-1">
                Yêu cầu các cột: <code className="text-emerald-700 font-mono">station_code, time</code> và các thông số đo
              </div>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="flex items-center justify-between p-3 rounded-xl bg-slate-50 border border-slate-200">
                <div className="flex items-center gap-2 text-xs">
                  <FileText className="h-4 w-4 text-emerald-600" />
                  <span className="font-bold text-slate-800">{file.name}</span>
                  <span className="text-slate-400">({(file.size / 1024).toFixed(1)} KB)</span>
                  <span className="px-2 py-0.5 rounded font-mono text-[10px] bg-emerald-100 text-emerald-800 font-semibold">
                    {totalRowsCount} dòng dữ liệu
                  </span>
                </div>
                <button
                  type="button"
                  onClick={handleReset}
                  className="text-xs text-rose-600 hover:underline font-medium"
                >
                  Chọn file khác
                </button>
              </div>

              {/* Preview Table */}
              {previewRows.length > 0 && (
                <div>
                  <div className="text-xs font-bold text-slate-700 mb-1.5 flex items-center justify-between">
                    <span>Xem trước dữ liệu (5 dòng đầu tiên):</span>
                    <span className="text-[10px] text-slate-400 font-normal">
                      Cột nhận diện: {headers.length} cột
                    </span>
                  </div>
                  <div className="max-h-48 overflow-auto border border-slate-200 rounded-xl">
                    <table className="w-full text-left text-[11px] font-mono">
                      <thead className="bg-slate-100 border-b border-slate-200 text-slate-600 sticky top-0">
                        <tr>
                          {headers.slice(0, 8).map((h, i) => (
                            <th key={i} className="py-1.5 px-2.5 truncate max-w-[100px]">
                              {h}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 bg-white">
                        {previewRows.map((row, rIdx) => (
                          <tr key={rIdx} className="hover:bg-slate-50">
                            {row.slice(0, 8).map((cell, cIdx) => (
                              <td key={cIdx} className="py-1 px-2.5 text-slate-700 truncate max-w-[100px]">
                                {cell || '-'}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Footer Actions */}
          <div className="pt-4 border-t border-slate-100 flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={isUploading}
              className="px-4 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-100 rounded-xl transition"
            >
              Đóng
            </button>
            <button
              type="button"
              onClick={handleUploadSubmit}
              disabled={!file || isUploading || Boolean(result)}
              className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold text-white bg-emerald-600 hover:bg-emerald-700 rounded-xl shadow-xs transition disabled:opacity-50 cursor-pointer"
            >
              {isUploading ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  <span>Đang xử lý & lưu...</span>
                </>
              ) : (
                <>
                  <Upload className="h-4 w-4" />
                  <span>Xác Nhận Lưu Vào CSDL</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
