import React, { useState } from 'react';
import {
  Folder,
  FolderOpen,
  ChevronRight,
  ChevronDown,
  Download,
  FileDown,
  FileCode,
} from 'lucide-react';
import type {
  IPartitionTreeYear,
} from '../../../types/co2.ts';
import { co2Service } from '../../../services/co2Api.ts';

interface Props {
  tree: IPartitionTreeYear[];
  isLoading: boolean;
  satellite: string;
}

export const ParquetTreeCatalog: React.FC<Props> = ({
  tree,
  isLoading,
  satellite,
}) => {
  // Sets of expanded IDs (collapsed by default)
  const [expandedYears, setExpandedYears] = useState<Set<number>>(new Set());
  const [expandedMonths, setExpandedMonths] = useState<Set<string>>(new Set());

  // Export limit dropdown state: { id: string, type: 'year'|'month'|'file' }
  const [activeExportMenu, setActiveExportMenu] = useState<string | null>(null);

  const toggleYear = (year: number) => {
    const next = new Set(expandedYears);
    if (next.has(year)) {
      next.delete(year);
    } else {
      next.add(year);
    }
    setExpandedYears(next);
  };

  const toggleMonth = (yearMonthKey: string) => {
    const next = new Set(expandedMonths);
    if (next.has(yearMonthKey)) {
      next.delete(yearMonthKey);
    } else {
      next.add(yearMonthKey);
    }
    setExpandedMonths(next);
  };

  const handleExport = (params: {
    year?: number;
    month?: string;
    file_name?: string;
    format?: string;
    limit?: number;
  }) => {
    const sat = satellite === 'all' ? 'OCO2' : satellite;
    const url = co2Service.getSatelliteExportUrl({
      satellite: sat,
      ...params,
    });
    window.open(url, '_blank');
    setActiveExportMenu(null);
  };

  return (
    <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden shadow-xs">
      {/* Catalog Table */}
      <div className="overflow-x-auto">
        <table className="w-full text-left border-collapse text-xs">
          <thead>
            <tr className="border-b border-slate-200 bg-slate-50 text-slate-600 font-bold">
              <th className="py-3 px-4">Thư Mục / Phân Vùng Dữ Liệu</th>
              <th className="py-3 px-4 w-32">Số Tệp</th>
              <th className="py-3 px-4 w-36">Dung Lượng</th>
              <th className="py-3 px-4 w-44">Điểm Đo (Soundings)</th>
              <th className="py-3 px-4 w-48 text-right">Tác Vụ Xuất</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {isLoading ? (
              <tr>
                <td colSpan={5} className="py-12 text-center text-slate-400">
                  Đang quét và dựng cây phân vùng Parquet Data Lake...
                </td>
              </tr>
            ) : tree.length === 0 ? (
              <tr>
                <td colSpan={5} className="py-12 text-center text-slate-400">
                  Chưa có phân vùng dữ liệu Parquet nào cho bộ lọc này. Hãy sử dụng bảng điều khiển phía trên để Import dữ liệu.
                </td>
              </tr>
            ) : (
              tree.map((yearItem) => {
                const isYearExpanded = expandedYears.has(yearItem.year);
                const yearMenuId = `year_${yearItem.year}`;

                return (
                  <React.Fragment key={yearItem.year}>
                    {/* LEVEL 1: YEAR ROW */}
                    <tr
                      onClick={() => toggleYear(yearItem.year)}
                      className={`cursor-pointer transition-colors font-semibold ${
                        isYearExpanded ? 'bg-slate-50/90' : 'hover:bg-slate-50/60'
                      }`}
                    >
                      <td className="py-3 px-4">
                        <div className="flex items-center gap-2.5">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              toggleYear(yearItem.year);
                            }}
                            className="p-1 rounded hover:bg-slate-200 text-slate-600 transition"
                          >
                            {isYearExpanded ? (
                              <ChevronDown className="h-4 w-4" />
                            ) : (
                              <ChevronRight className="h-4 w-4" />
                            )}
                          </button>
                          {isYearExpanded ? (
                            <FolderOpen className="h-4 w-4 text-amber-500 shrink-0" />
                          ) : (
                            <Folder className="h-4 w-4 text-amber-500 shrink-0" />
                          )}
                          <span className="font-mono text-slate-900 text-sm">
                            Năm {yearItem.year}
                          </span>
                          <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-slate-200 text-slate-700">
                            {yearItem.months.length} tháng
                          </span>
                        </div>
                      </td>
                      <td className="py-3 px-4 font-mono text-slate-700">
                        {yearItem.total_files} files
                      </td>
                      <td className="py-3 px-4 font-mono font-bold text-purple-700">
                        {yearItem.total_size_mb >= 1024
                          ? `${(yearItem.total_size_mb / 1024).toFixed(2)} GB`
                          : `${yearItem.total_size_mb.toFixed(1)} MB`}
                      </td>
                      <td className="py-3 px-4 font-mono font-bold text-emerald-700">
                        {yearItem.total_soundings.toLocaleString()}
                      </td>
                      <td className="py-3 px-4 text-right relative" onClick={(e) => e.stopPropagation()}>
                        <div className="inline-block text-left">
                          <button
                            type="button"
                            onClick={() =>
                              setActiveExportMenu(activeExportMenu === yearMenuId ? null : yearMenuId)
                            }
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white hover:bg-slate-100 text-slate-700 text-xs font-semibold border border-slate-200 shadow-2xs transition cursor-pointer"
                          >
                            <Download className="h-3 w-3 text-emerald-600" />
                            <span>Xuất Năm {yearItem.year}</span>
                            <ChevronDown className="h-3 w-3 text-slate-400" />
                          </button>

                          {/* Export Popover Menu */}
                          {activeExportMenu === yearMenuId && (
                            <div className="absolute right-4 mt-1 w-44 bg-white rounded-xl shadow-lg border border-slate-200 py-1.5 z-30 animate-in fade-in zoom-in-95 duration-100 text-left">
                              <div className="px-3 py-1 text-[10px] font-bold text-slate-400 uppercase tracking-wider">
                                Chọn giới hạn dòng CSV
                              </div>
                              <button
                                type="button"
                                onClick={() => handleExport({ year: yearItem.year, limit: 10000 })}
                                className="w-full px-3 py-1.5 text-xs text-slate-700 hover:bg-emerald-50 hover:text-emerald-700 flex items-center justify-between font-mono"
                              >
                                <span>10,000 dòng</span>
                                <span className="text-[10px] text-slate-400">Nhanh</span>
                              </button>
                              <button
                                type="button"
                                onClick={() => handleExport({ year: yearItem.year, limit: 50000 })}
                                className="w-full px-3 py-1.5 text-xs text-slate-700 hover:bg-emerald-50 hover:text-emerald-700 flex items-center justify-between font-mono"
                              >
                                <span>50,000 dòng</span>
                                <span className="text-[10px] text-slate-400">Chuẩn</span>
                              </button>
                              <button
                                type="button"
                                onClick={() => handleExport({ year: yearItem.year, limit: 100000 })}
                                className="w-full px-3 py-1.5 text-xs text-slate-700 hover:bg-emerald-50 hover:text-emerald-700 flex items-center justify-between font-mono"
                              >
                                <span>100,000 dòng</span>
                                <span className="text-[10px] text-slate-400">Lớn</span>
                              </button>
                            </div>
                          )}
                        </div>
                      </td>
                    </tr>

                    {/* LEVEL 2: MONTH ROWS */}
                    {isYearExpanded &&
                      yearItem.months.map((monthItem) => {
                        const monthKey = `${yearItem.year}_${monthItem.month}`;
                        const isMonthExpanded = expandedMonths.has(monthKey);
                        const monthMenuId = `month_${monthKey}`;

                        return (
                          <React.Fragment key={monthKey}>
                            <tr
                              onClick={() => toggleMonth(monthKey)}
                              className={`cursor-pointer transition-colors ${
                                isMonthExpanded ? 'bg-slate-50/60' : 'hover:bg-slate-50/40'
                              }`}
                            >
                              <td className="py-2.5 px-4 pl-10">
                                <div className="flex items-center gap-2">
                                  <button
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      toggleMonth(monthKey);
                                    }}
                                    className="p-1 rounded hover:bg-slate-200 text-slate-500 transition"
                                  >
                                    {isMonthExpanded ? (
                                      <ChevronDown className="h-3.5 w-3.5" />
                                    ) : (
                                      <ChevronRight className="h-3.5 w-3.5" />
                                    )}
                                  </button>
                                  {isMonthExpanded ? (
                                    <FolderOpen className="h-4 w-4 text-blue-500 shrink-0" />
                                  ) : (
                                    <Folder className="h-4 w-4 text-blue-500 shrink-0" />
                                  )}
                                  <span className="font-mono text-slate-800 font-semibold">
                                    Tháng {monthItem.month}
                                  </span>
                                </div>
                              </td>
                              <td className="py-2.5 px-4 font-mono text-slate-600">
                                {monthItem.file_count} files
                              </td>
                              <td className="py-2.5 px-4 font-mono font-semibold text-purple-700">
                                {monthItem.size_mb} MB
                              </td>
                              <td className="py-2.5 px-4 font-mono font-semibold text-emerald-700">
                                {monthItem.soundings.toLocaleString()}
                              </td>
                              <td
                                className="py-2.5 px-4 text-right relative"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <div className="inline-block text-left">
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setActiveExportMenu(
                                        activeExportMenu === monthMenuId ? null : monthMenuId
                                      )
                                    }
                                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-[11px] font-semibold transition cursor-pointer"
                                  >
                                    <Download className="h-3 w-3 text-slate-600" />
                                    <span>Xuất Tháng {monthItem.month}</span>
                                    <ChevronDown className="h-2.5 w-2.5 text-slate-400" />
                                  </button>

                                  {activeExportMenu === monthMenuId && (
                                    <div className="absolute right-4 mt-1 w-44 bg-white rounded-xl shadow-lg border border-slate-200 py-1.5 z-30 animate-in fade-in zoom-in-95 duration-100 text-left">
                                      <div className="px-3 py-1 text-[10px] font-bold text-slate-400 uppercase tracking-wider">
                                        Giới hạn dòng CSV
                                      </div>
                                      <button
                                        type="button"
                                        onClick={() =>
                                          handleExport({
                                            year: yearItem.year,
                                            month: monthItem.month,
                                            limit: 10000,
                                          })
                                        }
                                        className="w-full px-3 py-1.5 text-xs text-slate-700 hover:bg-emerald-50 hover:text-emerald-700 flex items-center justify-between font-mono"
                                      >
                                        <span>10,000 dòng</span>
                                        <span className="text-[10px] text-slate-400">Nhanh</span>
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() =>
                                          handleExport({
                                            year: yearItem.year,
                                            month: monthItem.month,
                                            limit: 50000,
                                          })
                                        }
                                        className="w-full px-3 py-1.5 text-xs text-slate-700 hover:bg-emerald-50 hover:text-emerald-700 flex items-center justify-between font-mono"
                                      >
                                        <span>50,000 dòng</span>
                                        <span className="text-[10px] text-slate-400">Chuẩn</span>
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() =>
                                          handleExport({
                                            year: yearItem.year,
                                            month: monthItem.month,
                                            limit: 100000,
                                          })
                                        }
                                        className="w-full px-3 py-1.5 text-xs text-slate-700 hover:bg-emerald-50 hover:text-emerald-700 flex items-center justify-between font-mono"
                                      >
                                        <span>100,000 dòng</span>
                                        <span className="text-[10px] text-slate-400">Lớn</span>
                                      </button>
                                    </div>
                                  )}
                                </div>
                              </td>
                            </tr>

                            {/* LEVEL 3: FILE ROWS */}
                            {isMonthExpanded &&
                              monthItem.files.map((file) => {
                                const fileMenuId = `file_${file.filename}`;

                                return (
                                  <tr
                                    key={file.path}
                                    className="bg-slate-50/20 hover:bg-slate-100/60 transition-colors"
                                  >
                                    <td className="py-2 px-4 pl-20">
                                      <div className="flex items-center gap-2">
                                        <FileCode className="h-3.5 w-3.5 text-purple-600 shrink-0" />
                                        <span
                                          className="font-mono text-slate-700 text-[11px] truncate max-w-sm"
                                          title={file.filename}
                                        >
                                          {file.filename}
                                        </span>
                                        <span className="text-[9px] font-mono px-1.5 py-0.2 rounded bg-purple-100 text-purple-700 border border-purple-200">
                                          {file.satellite}
                                        </span>
                                      </div>
                                    </td>
                                    <td className="py-2 px-4 font-mono text-[11px] text-slate-500">
                                      1 file
                                    </td>
                                    <td className="py-2 px-4 font-mono text-[11px] font-medium text-slate-600">
                                      {file.size_mb} MB
                                    </td>
                                    <td className="py-2 px-4 font-mono text-[11px] font-medium text-emerald-600">
                                      {file.soundings.toLocaleString()}
                                    </td>
                                    <td className="py-2 px-4 text-right relative">
                                      <div className="inline-flex items-center gap-1.5">
                                        {/* Download Parquet direct */}
                                        <button
                                          type="button"
                                          onClick={() =>
                                            handleExport({
                                              file_name: file.filename,
                                              format: 'parquet',
                                            })
                                          }
                                          className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-purple-50 hover:bg-purple-100 text-purple-700 border border-purple-200 text-[10px] font-semibold transition cursor-pointer"
                                          title="Tải trực tiếp tệp Parquet gốc"
                                        >
                                          <FileDown className="h-2.5 w-2.5" />
                                          <span>.parquet</span>
                                        </button>

                                        {/* Export CSV for file */}
                                        <button
                                          type="button"
                                          onClick={() =>
                                            setActiveExportMenu(
                                              activeExportMenu === fileMenuId ? null : fileMenuId
                                            )
                                          }
                                          className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-slate-100 hover:bg-slate-200 text-slate-700 text-[10px] font-semibold transition cursor-pointer"
                                        >
                                          <Download className="h-2.5 w-2.5 text-slate-500" />
                                          <span>CSV</span>
                                          <ChevronDown className="h-2 w-2 text-slate-400" />
                                        </button>

                                        {activeExportMenu === fileMenuId && (
                                          <div className="absolute right-4 mt-6 w-40 bg-white rounded-xl shadow-lg border border-slate-200 py-1.5 z-30 animate-in fade-in zoom-in-95 duration-100 text-left">
                                            <button
                                              type="button"
                                              onClick={() =>
                                                handleExport({
                                                  file_name: file.filename,
                                                  limit: 0,
                                                })
                                              }
                                              className="w-full px-3 py-1.5 text-xs text-slate-700 hover:bg-emerald-50 hover:text-emerald-700 flex items-center justify-between font-mono"
                                            >
                                              <span>Toàn bộ tệp</span>
                                              <span className="text-[10px] text-emerald-600 font-bold">100%</span>
                                            </button>
                                            <button
                                              type="button"
                                              onClick={() =>
                                                handleExport({
                                                  file_name: file.filename,
                                                  limit: 10000,
                                                })
                                              }
                                              className="w-full px-3 py-1.5 text-xs text-slate-700 hover:bg-emerald-50 hover:text-emerald-700 flex items-center justify-between font-mono"
                                            >
                                              <span>10,000 dòng</span>
                                            </button>
                                          </div>
                                        )}
                                      </div>
                                    </td>
                                  </tr>
                                );
                              })}
                          </React.Fragment>
                        );
                      })}
                  </React.Fragment>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
