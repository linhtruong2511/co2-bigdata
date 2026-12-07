import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, RotateCw } from 'lucide-react';
import { adminService, apiError } from '../../services/adminApi.ts';
import type { IPage, IProcessingRun, IRawFile, ProcessingState } from '../../types/admin.ts';
import { fmtBytes, fmtDate } from '../../utils/format.ts';
import { StatusBadge } from './components/StatusBadge.tsx';

const PAGE = 50;
type Tab = 'files' | 'runs';

const input =
  'rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs text-slate-700 focus:outline-none focus:ring-2 focus:ring-blue-200';
const th = 'px-3 py-2 text-left text-[10px] font-bold uppercase tracking-wider text-slate-500';
const td = 'px-3 py-2 align-top text-xs text-slate-700';

/** Tải một trang, chống kết quả cũ ghi đè kết quả mới (đổi bộ lọc nhanh) bằng số thứ tự yêu cầu. */
function usePaged<T>(load: (offset: number) => Promise<IPage<T>>, deps: unknown[]) {
  const [page, setPage] = useState<IPage<T> | null>(null);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const seq = useRef(0);
  const loadRef = useRef(load);
  useEffect(() => {
    loadRef.current = load;
  });

  const run = useCallback(async (off: number) => {
    const my = ++seq.current;
    setLoading(true);
    try {
      const p = await loadRef.current(off);
      if (my === seq.current) {
        setPage(p);
        setError(null);
      }
    } catch (e) {
      if (my === seq.current) setError(apiError(e));
    } finally {
      if (my === seq.current) setLoading(false);
    }
  }, []);

  // Đổi bộ lọc → về trang đầu
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => {
    setOffset(0);
    const t = setTimeout(() => run(0), 0);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  const go = (off: number) => {
    setOffset(off);
    run(off);
  };
  return { page, offset, error, loading, go, reload: () => run(offset) };
}

const Pager: React.FC<{
  total: number;
  offset: number;
  loading: boolean;
  onGo: (offset: number) => void;
}> = ({ total, offset, loading, onGo }) => {
  const from = total === 0 ? 0 : offset + 1;
  const to = Math.min(offset + PAGE, total);
  return (
    <div className="flex items-center justify-between px-3 py-2 text-xs text-slate-500">
      <span>
        {from}–{to} / {total.toLocaleString('vi-VN')}
      </span>
      <div className="flex gap-1">
        <button
          type="button"
          aria-label="Trang trước"
          disabled={offset === 0 || loading}
          onClick={() => onGo(Math.max(0, offset - PAGE))}
          className="rounded-lg border border-slate-200 p-1 disabled:opacity-40 cursor-pointer"
        >
          <ChevronLeft className="h-4 w-4" />
        </button>
        <button
          type="button"
          aria-label="Trang sau"
          disabled={offset + PAGE >= total || loading}
          onClick={() => onGo(offset + PAGE)}
          className="rounded-lg border border-slate-200 p-1 disabled:opacity-40 cursor-pointer"
        >
          <ChevronRight className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
};

const ErrorLine: React.FC<{ error: string | null }> = ({ error }) =>
  error ? (
    <p role="alert" className="mx-3 mb-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
      {error}
    </p>
  ) : null;

const RawFilesTab: React.FC = () => {
  const [status, setStatus] = useState('');
  const [processing, setProcessing] = useState<ProcessingState | ''>('');
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const badRange = !!start && !!end && start > end;

  const { page, offset, error, loading, go, reload } = usePaged<IRawFile>(
    (off) =>
      adminService.rawFiles({
        status: status || undefined,
        processing: processing || undefined,
        start: start || undefined,
        end: end || undefined,
        limit: PAGE,
        offset: off,
      }),
    [status, processing, start, end],
  );

  return (
    <div>
      <div className="flex flex-wrap items-end gap-3 p-3 border-b border-slate-100">
        <label className="text-[11px] font-semibold text-slate-500">
          Trạng thái RAW
          <select className={`${input} block mt-1`} value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Tất cả</option>
            <option value="REGISTERED">REGISTERED</option>
            <option value="REJECTED">REJECTED</option>
          </select>
        </label>
        <label className="text-[11px] font-semibold text-slate-500">
          Xử lý
          <select
            className={`${input} block mt-1`}
            value={processing}
            onChange={(e) => setProcessing(e.target.value as ProcessingState | '')}
          >
            <option value="">Tất cả</option>
            <option value="OK">OK</option>
            <option value="ERROR">ERROR</option>
            <option value="STALE">STALE (tham số cũ)</option>
            <option value="PENDING">PENDING (chưa xử lý)</option>
          </select>
        </label>
        <label className="text-[11px] font-semibold text-slate-500">
          Từ ngày
          <input type="date" className={`${input} block mt-1`} value={start} onChange={(e) => setStart(e.target.value)} />
        </label>
        <label className="text-[11px] font-semibold text-slate-500">
          Đến ngày
          <input type="date" className={`${input} block mt-1`} value={end} onChange={(e) => setEnd(e.target.value)} />
        </label>
        <button
          type="button"
          onClick={reload}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 cursor-pointer disabled:opacity-50"
        >
          <RotateCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} /> Làm mới
        </button>
        {badRange && <span className="text-xs text-rose-700">Ngày bắt đầu phải trước ngày kết thúc.</span>}
      </div>

      <ErrorLine error={error} />
      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-100">
          <thead className="bg-slate-50">
            <tr>
              <th className={th}>Tệp</th>
              <th className={th}>Thời gian</th>
              <th className={th}>Dung lượng</th>
              <th className={th}>RAW</th>
              <th className={th}>Xử lý</th>
              <th className={th}>Ghi chú / lỗi</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(page?.items ?? []).map((f) => (
              <tr key={f.id}>
                <td className={td}>
                  <div className="font-mono text-[11px] break-all">{f.file_name}</div>
                  <div className="text-[10px] text-slate-400">
                    {f.source} • {f.product} {f.version}
                  </div>
                </td>
                <td className={td}>{fmtDate(f.time_start)}</td>
                <td className={td}>{fmtBytes(f.size_bytes)}</td>
                <td className={td}>
                  <StatusBadge state={f.status} />
                </td>
                <td className={td}>
                  <StatusBadge state={f.processing} />
                </td>
                <td className={`${td} max-w-sm break-words`}>
                  {f.processing_error ? (
                    <span className="text-rose-700">{f.processing_error}</span>
                  ) : f.reject_reason ? (
                    <span className="text-rose-700">{f.reject_reason}</span>
                  ) : !f.has_footprint && f.status === 'REGISTERED' ? (
                    <span className="text-slate-400">Không có sounding trong AOI</span>
                  ) : (
                    ''
                  )}
                </td>
              </tr>
            ))}
            {page && page.items.length === 0 && (
              <tr>
                <td className={`${td} text-center text-slate-400 py-8`} colSpan={6}>
                  Không có tệp nào khớp bộ lọc.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {page && <Pager total={page.total} offset={offset} loading={loading} onGo={go} />}
      {page && (
        <p className="px-3 pb-3 text-[10px] text-slate-400 font-mono">params_hash hiện hành: {page.params_hash}</p>
      )}
    </div>
  );
};

const RunsTab: React.FC = () => {
  const [status, setStatus] = useState('');
  const { page, offset, error, loading, go, reload } = usePaged<IProcessingRun>(
    (off) => adminService.processingRuns({ status: status || undefined, limit: PAGE, offset: off }),
    [status],
  );

  return (
    <div>
      <div className="flex flex-wrap items-end gap-3 p-3 border-b border-slate-100">
        <label className="text-[11px] font-semibold text-slate-500">
          Kết quả
          <select className={`${input} block mt-1`} value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Tất cả</option>
            <option value="OK">OK</option>
            <option value="ERROR">ERROR</option>
          </select>
        </label>
        <button
          type="button"
          onClick={reload}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 cursor-pointer disabled:opacity-50"
        >
          <RotateCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} /> Làm mới
        </button>
      </div>

      <ErrorLine error={error} />
      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-100">
          <thead className="bg-slate-50">
            <tr>
              <th className={th}>Tệp</th>
              <th className={th}>Công đoạn</th>
              <th className={th}>Kết quả</th>
              <th className={th}>Sounding (tổng / AOI / QC)</th>
              <th className={th}>Ô lưới</th>
              <th className={th}>Thời gian</th>
              <th className={th}>Xử lý lúc</th>
              <th className={th}>Lỗi</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(page?.items ?? []).map((r) => (
              <tr key={r.id}>
                <td className={`${td} font-mono text-[11px] break-all`}>{r.file_name}</td>
                <td className={td}>
                  {r.stage}
                  {!r.is_current && (
                    <span className="ml-1 text-[10px] text-amber-700" title={`params_hash ${r.params_hash} ≠ hiện hành`}>
                      (tham số cũ)
                    </span>
                  )}
                </td>
                <td className={td}>
                  <StatusBadge state={r.status} />
                </td>
                <td className={td}>
                  {[r.n_total, r.n_aoi, r.n_qc].map((n) => (n == null ? '—' : n.toLocaleString('vi-VN'))).join(' / ')}
                </td>
                <td className={td}>{r.n_cells == null ? '—' : r.n_cells.toLocaleString('vi-VN')}</td>
                <td className={td}>{r.elapsed_s == null ? '—' : `${r.elapsed_s.toFixed(1)} s`}</td>
                <td className={td}>{fmtDate(r.processed_at)}</td>
                <td className={`${td} max-w-sm break-words text-rose-700`}>{r.error ?? ''}</td>
              </tr>
            ))}
            {page && page.items.length === 0 && (
              <tr>
                <td className={`${td} text-center text-slate-400 py-8`} colSpan={8}>
                  Chưa có lần xử lý nào.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {page && <Pager total={page.total} offset={offset} loading={loading} onGo={go} />}
    </div>
  );
};

/** Kho dữ liệu (U2.16): tệp RAW đã đăng ký + trạng thái xử lý, và lịch sử `processing_runs`. */
export const DataLakeView: React.FC = () => {
  const [tab, setTab] = useState<Tab>('files');
  const tabBtn = (id: Tab, label: string) => (
    <button
      type="button"
      onClick={() => setTab(id)}
      className={`px-4 py-2 text-xs font-semibold border-b-2 cursor-pointer ${
        tab === id ? 'border-blue-600 text-blue-700' : 'border-transparent text-slate-500 hover:text-slate-700'
      }`}
    >
      {label}
    </button>
  );

  return (
    <div className="space-y-4 max-w-7xl mx-auto">
      <div className="pb-4 border-b border-slate-200">
        <h1 className="text-xl font-bold text-slate-900 tracking-tight">Kho Dữ Liệu</h1>
        <p className="mt-1 text-xs text-slate-500">
          Tệp RAW đã thu nhận và trạng thái xử lý so với tham số hiện hành. Thu nhận/xử lý chạy ở trang Pipeline.
        </p>
      </div>
      <div className="rounded-2xl border border-slate-200 bg-white shadow-xs">
        <div className="flex border-b border-slate-200 px-2">
          {tabBtn('files', 'Tệp RAW')}
          {tabBtn('runs', 'Lịch sử xử lý')}
        </div>
        {tab === 'files' ? <RawFilesTab /> : <RunsTab />}
      </div>
    </div>
  );
};
