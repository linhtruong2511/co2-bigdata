import React, { useState } from 'react';
import {
  Database,
  HardDrive,
  Cpu,
  Globe2,
  CheckCircle2,
  Clock,
  ShieldCheck,
  Sliders,
  Save,
  Play,
  RotateCcw,
  FileText,
} from 'lucide-react';

interface IngestionJob {
  id: string;
  satellite: string;
  datasetName: string;
  sourceFormat: string;
  filesProcessed: number;
  recordsIngested: string;
  lastRun: string;
  duration: string;
  status: 'completed' | 'running' | 'failed';
}

const RECENT_JOBS: IngestionJob[] = [
  {
    id: 'JOB-2023-OCO2',
    satellite: 'OCO-2 (NASA)',
    datasetName: 'OCO2_L2_Lite_FP_11.1r',
    sourceFormat: 'NetCDF-4 (.nc4)',
    filesProcessed: 365,
    recordsIngested: '18,421,900',
    lastRun: '18/10/2026 02:45',
    duration: '4 phút 12 giây',
    status: 'completed',
  },
  {
    id: 'JOB-2022-GOSAT',
    satellite: 'GOSAT-2 (JAXA)',
    datasetName: 'GOSAT2_FTS-2_SWIR_L2_v02.00',
    sourceFormat: 'HDF5 (.h5)',
    filesProcessed: 240,
    recordsIngested: '14,082,140',
    lastRun: '11/10/2026 03:10',
    duration: '3 phút 45 giây',
    status: 'completed',
  },
  {
    id: 'JOB-2021-GOSAT',
    satellite: 'GOSAT-2 (JAXA)',
    datasetName: 'GOSAT2_FTS-2_SWIR_L2_v02.00',
    sourceFormat: 'HDF5 (.h5)',
    filesProcessed: 360,
    recordsIngested: '16,008,940',
    lastRun: '04/10/2026 02:20',
    duration: '4 phút 30 giây',
    status: 'completed',
  },
];

interface SettingsViewProps {
  isEmbedded?: boolean;
}

export const SettingsView: React.FC<SettingsViewProps> = ({ isEmbedded = false }) => {
  // Form State
  const [duckdbMemory, setDuckdbMemory] = useState<number>(8);
  const [workerThreads, setWorkerThreads] = useState<number>(8);
  const [strictQualityFilter, setStrictQualityFilter] = useState<boolean>(true);
  const [spatialClipAsean, setSpatialClipAsean] = useState<boolean>(true);
  const [autoSyncGeoServer, setAutoSyncGeoServer] = useState<boolean>(true);
  const [isSaved, setIsSaved] = useState<boolean>(false);

  const handleSave = () => {
    setIsSaved(true);
    setTimeout(() => setIsSaved(false), 3000);
  };

  const content = (
    <div className="max-w-7xl mx-auto space-y-6">
        {/* Header Section */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-slate-200">
          <div className="flex items-start gap-3">
            <div className="p-2.5 rounded-xl bg-amber-50 text-amber-600 border border-amber-100 shadow-xs">
              <Database className="h-6 w-6" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-xl font-bold text-slate-900 tracking-tight">
                  Cấu Hình Nạp Dữ Liệu & Quản Trị Hệ Thống
                </h1>
                <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-amber-100 text-amber-800 border border-amber-200">
                  Giai đoạn 2 (Phase 2 Preview)
                </span>
              </div>
              <p className="mt-1 text-sm text-slate-500 max-w-3xl leading-relaxed">
                Giám sát kho lưu trữ Data Lake Parquet, cấu hình bộ nhớ và luồng xử lý DuckDB OLAP engine, đồng bộ cấu hình dịch vụ GeoServer và quản lý tiến trình xarray ETL tự động.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 self-start sm:self-auto">
            <button
              type="button"
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-50 shadow-xs transition-colors"
              title="Kiểm tra trạng thái các endpoint DuckDB và GeoServer"
            >
              <RotateCcw className="h-3.5 w-3.5 text-slate-500" />
              <span>Kiểm tra kết nối</span>
            </button>
            <button
              type="button"
              onClick={handleSave}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold text-white bg-emerald-600 hover:bg-emerald-700 shadow-xs transition-colors"
              title="Lưu cấu hình hệ thống"
            >
              {isSaved ? <CheckCircle2 className="h-3.5 w-3.5" /> : <Save className="h-3.5 w-3.5" />}
              <span>{isSaved ? 'Đã lưu cấu hình!' : 'Lưu cấu hình'}</span>
            </button>
          </div>
        </div>

        {/* System Infrastructure 4 KPI Cards */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {/* Card 1: Data Lake Storage */}
          <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
            <div className="flex items-center justify-between text-slate-500">
              <span className="text-xs font-medium uppercase tracking-wider">Data Lake Storage</span>
              <div className="p-1.5 rounded-lg bg-emerald-50 text-emerald-600">
                <HardDrive className="h-4 w-4" />
              </div>
            </div>
            <div className="mt-2">
              <div className="flex items-baseline gap-1">
                <span className="text-2xl font-extrabold text-slate-900 tracking-tight">124.6 GB</span>
                <span className="text-xs text-slate-500 font-mono">/data/parquet</span>
              </div>
              <div className="mt-1 flex items-center gap-1.5 text-xs text-emerald-700 font-medium">
                <CheckCircle2 className="h-3.5 w-3.5" />
                <span>48.5M+ soundings (Snappy)</span>
              </div>
            </div>
          </div>

          {/* Card 2: DuckDB OLAP Engine */}
          <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
            <div className="flex items-center justify-between text-slate-500">
              <span className="text-xs font-medium uppercase tracking-wider">DuckDB OLAP Engine</span>
              <div className="p-1.5 rounded-lg bg-blue-50 text-blue-600">
                <Cpu className="h-4 w-4" />
              </div>
            </div>
            <div className="mt-2">
              <div className="flex items-baseline gap-1">
                <span className="text-2xl font-extrabold text-slate-900 tracking-tight">v2.0.0</span>
                <span className="text-xs text-slate-500 font-mono">Vectorized</span>
              </div>
              <div className="mt-1 flex items-center gap-1.5 text-xs text-slate-500">
                <span>Bộ nhớ: <strong className="text-slate-800">{duckdbMemory} GB</strong> • Luồng: <strong className="text-slate-800">{workerThreads} threads</strong></span>
              </div>
            </div>
          </div>

          {/* Card 3: GeoServer / GeoNode Integration */}
          <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
            <div className="flex items-center justify-between text-slate-500">
              <span className="text-xs font-medium uppercase tracking-wider">GeoServer Dịch Vụ WMS</span>
              <div className="p-1.5 rounded-lg bg-indigo-50 text-indigo-600">
                <Globe2 className="h-4 w-4" />
              </div>
            </div>
            <div className="mt-2">
              <div className="flex items-baseline gap-1">
                <span className="text-2xl font-extrabold text-slate-900 tracking-tight">HTTP 200</span>
                <span className="text-xs text-emerald-600 font-semibold">Active</span>
              </div>
              <div className="mt-1 flex items-center gap-1.5 text-xs text-slate-500">
                <span>Workspace: <strong className="text-slate-800">geonode, co2_coverage</strong></span>
              </div>
            </div>
          </div>

          {/* Card 4: ETL Ingestion Pipeline */}
          <div className="p-4 rounded-2xl bg-white border border-slate-200/90 shadow-xs flex flex-col justify-between">
            <div className="flex items-center justify-between text-slate-500">
              <span className="text-xs font-medium uppercase tracking-wider">Lịch Ingest Tự Động</span>
              <div className="p-1.5 rounded-lg bg-purple-50 text-purple-600">
                <Clock className="h-4 w-4" />
              </div>
            </div>
            <div className="mt-2">
              <div className="flex items-baseline gap-1">
                <span className="text-2xl font-extrabold text-slate-900 tracking-tight">Chủ nhật</span>
                <span className="text-xs text-slate-500 font-mono">02:00 AM UTC</span>
              </div>
              <div className="mt-1 text-xs text-slate-500">
                Chu kỳ: <strong className="text-slate-800">Hàng tuần</strong> (Celery Beat)
              </div>
            </div>
          </div>
        </div>

        {/* Main Settings Grid: Configuration & Pipeline History */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* Left Column: Parameter Form (1/3) */}
          <div className="bg-white rounded-2xl border border-slate-200 shadow-xs p-5 space-y-5">
            <div className="flex items-center gap-2 pb-3 border-b border-slate-200">
              <Sliders className="h-4 w-4 text-slate-600" />
              <h3 className="font-bold text-sm text-slate-900">Tham Số Động Cơ & ETL</h3>
            </div>

            {/* DuckDB Memory Limit */}
            <div className="space-y-2">
              <div className="flex items-center justify-between text-xs font-medium">
                <span className="text-slate-700">Giới hạn RAM DuckDB</span>
                <span className="font-mono font-bold text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded border border-emerald-200">
                  {duckdbMemory} GB
                </span>
              </div>
              <input
                type="range"
                min={2}
                max={32}
                step={2}
                value={duckdbMemory}
                onChange={(e) => setDuckdbMemory(Number(e.target.value))}
                className="w-full accent-emerald-600 cursor-pointer"
              />
              <span className="text-[11px] text-slate-400">Khuyến nghị: 8 GB cho bộ dữ liệu 50 triệu điểm</span>
            </div>

            {/* Parallel CPU Threads */}
            <div className="space-y-2">
              <div className="flex items-center justify-between text-xs font-medium">
                <span className="text-slate-700">Số luồng CPU song song</span>
                <span className="font-mono font-bold text-blue-700 bg-blue-50 px-2 py-0.5 rounded border border-blue-200">
                  {workerThreads} Threads
                </span>
              </div>
              <input
                type="range"
                min={2}
                max={16}
                step={2}
                value={workerThreads}
                onChange={(e) => setWorkerThreads(Number(e.target.value))}
                className="w-full accent-blue-600 cursor-pointer"
              />
              <span className="text-[11px] text-slate-400">Tối ưu hóa vector hóa AVX2 / NEON</span>
            </div>

            <div className="h-px bg-slate-200" />

            {/* Toggles */}
            <div className="space-y-3">
              <label className="flex items-start gap-2.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={strictQualityFilter}
                  onChange={(e) => setStrictQualityFilter(e.target.checked)}
                  className="mt-0.5 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500"
                />
                <div className="text-xs">
                  <span className="font-semibold text-slate-800">Chỉ nạp điểm đo chất lượng cao (QF = 0)</span>
                  <p className="text-[11px] text-slate-500 mt-0.5">
                    Tự động loại bỏ các điểm mây nhiễu và tán xạ aerosol ngay trong bước tiền xử lý xarray.
                  </p>
                </div>
              </label>

              <label className="flex items-start gap-2.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={spatialClipAsean}
                  onChange={(e) => setSpatialClipAsean(e.target.checked)}
                  className="mt-0.5 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500"
                />
                <div className="text-xs">
                  <span className="font-semibold text-slate-800">Giới hạn không gian Đông Nam Á & Việt Nam</span>
                  <p className="text-[11px] text-slate-500 mt-0.5">
                    Chỉ lưu các điểm đo nằm trong Bounding Box [8-24°N, 102-110°E] vào Parquet Lake.
                  </p>
                </div>
              </label>

              <label className="flex items-start gap-2.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={autoSyncGeoServer}
                  onChange={(e) => setAutoSyncGeoServer(e.target.checked)}
                  className="mt-0.5 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500"
                />
                <div className="text-xs">
                  <span className="font-semibold text-slate-800">Tự động làm mới GeoServer Cache WMS</span>
                  <p className="text-[11px] text-slate-500 mt-0.5">
                    Gửi yêu cầu REST POST làm mới tile cache sau mỗi đợt nạp tệp raster thành công.
                  </p>
                </div>
              </label>
            </div>

            <div className="pt-2">
              <button
                type="button"
                className="w-full py-2.5 px-3 rounded-xl bg-slate-100 hover:bg-slate-200/80 text-slate-700 text-xs font-semibold flex items-center justify-center gap-1.5 transition-colors border border-slate-200"
              >
                <Play className="h-3.5 w-3.5 text-emerald-600" />
                <span>Kích hoạt nạp thử nghiệm (Dry-Run ETL)</span>
              </button>
            </div>
          </div>

          {/* Right Column: Ingestion Pipeline Jobs Table (2/3) */}
          <div className="lg:col-span-2 bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden flex flex-col justify-between">
            <div>
              <div className="p-4 border-b border-slate-200 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <FileText className="h-4 w-4 text-slate-600" />
                  <h3 className="font-bold text-sm text-slate-900">Lịch Sử Nạp Dữ Liệu Vệ Tinh (xarray ETL Jobs)</h3>
                </div>
                <span className="text-[11px] font-mono text-slate-500">Parquet Partition Engine: PyArrow</span>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="bg-slate-50/80 border-b border-slate-200 text-slate-600 font-semibold tracking-tight">
                      <th className="py-3 px-4">Mã tác vụ & Vệ tinh</th>
                      <th className="py-3 px-4">Tập dữ liệu nguồn</th>
                      <th className="py-3 px-4 text-center">Định dạng</th>
                      <th className="py-3 px-4 text-right">Tệp xử lý</th>
                      <th className="py-3 px-4 text-right">Số bản ghi nạp</th>
                      <th className="py-3 px-4 text-center">Trạng thái</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 font-medium text-slate-700">
                    {RECENT_JOBS.map((job) => (
                      <tr key={job.id} className="hover:bg-slate-50/60 transition-colors">
                        <td className="py-3 px-4">
                          <div className="flex flex-col">
                            <span className="font-mono font-bold text-slate-900">{job.id}</span>
                            <span className="text-[11px] text-slate-500">{job.satellite}</span>
                          </div>
                        </td>
                        <td className="py-3 px-4 font-mono text-slate-800">
                          {job.datasetName}
                        </td>
                        <td className="py-3 px-4 text-center">
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-100 text-slate-700 border border-slate-200">
                            {job.sourceFormat}
                          </span>
                        </td>
                        <td className="py-3 px-4 text-right font-mono font-semibold text-slate-800">
                          {job.filesProcessed} files
                        </td>
                        <td className="py-3 px-4 text-right">
                          <div className="flex flex-col items-end">
                            <span className="font-mono font-bold text-slate-900">{job.recordsIngested}</span>
                            <span className="text-[10px] text-slate-400">{job.duration}</span>
                          </div>
                        </td>
                        <td className="py-3 px-4 text-center">
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
                            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                            Hoàn tất
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Architecture Tip / Warning Callout */}
            <div className="p-4 bg-slate-50/80 border-t border-slate-200 flex items-start gap-3 text-xs text-slate-600">
              <ShieldCheck className="h-4 w-4 text-emerald-600 mt-0.5 shrink-0" />
              <div>
                <p className="font-semibold text-slate-800">
                  Quy ước Kiến trúc: Không lưu trực tiếp điểm đo vệ tinh vào PostgreSQL / PostGIS.
                </p>
                <p className="text-[11px] text-slate-500 mt-0.5">
                  Tất cả các bản ghi sounding viễn thám thô được lưu trữ dạng Apache Parquet phân vùng theo năm/tháng (<code className="font-mono bg-white px-1 py-0.2 rounded border border-slate-200 text-slate-700">year=YYYY/month=MM/</code>) và được truy vấn trực tiếp qua DuckDB OLAP engine nhằm đảm bảo tốc độ đáp ứng dưới 1 giây và bảo vệ cơ sở dữ liệu GeoNode khỏi quá tải.
                </p>
              </div>
            </div>
          </div>
        </div>
      </div>
  );

  if (isEmbedded) {
    return content;
  }

  return (
    <div className="flex-1 w-full h-full overflow-y-auto bg-slate-50 p-6 lg:p-8 font-sans select-none text-slate-800">
      {content}
    </div>
  );
};
