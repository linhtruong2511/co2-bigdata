import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, Loader2, Pause, Play, RefreshCw, Rocket } from 'lucide-react';
import { apiError, pipelineService } from '../../services/adminApi.ts';
import { StatusBadge } from './components/StatusBadge.tsx';
import { sourceFullLabel, sourceLabel } from '../../config/sources.ts';
import type { IPipeline, IPipelineRun, IPipelineRunDetail } from '../../types/pipeline.ts';
import {
  EMPTY_FORM,
  INGEST_DAG,
  PROCESS_ALL,
  defaultSource,
  sourceChoices,
  MAX_LOOKBACK_DAYS,
  PROCESS_DAG,
  buildRequest,
  formErrors,
  formWarnings,
  type IRunForm,
} from '../../utils/pipelineForm.ts';

const POLL_MS = 5000;
const PAGE = 20;
const ACTIVE = new Set(['queued', 'running']);

const fmt = (iso: string | null) => (iso ? new Date(iso).toLocaleString('vi-VN') : '—');
const dur = (s: number | null) => (s == null ? '—' : s < 90 ? `${Math.round(s)} giây` : `${(s / 60).toFixed(1)} phút`);

const StateBadge: React.FC<{ state: string | null }> = ({ state }) => (
  <StatusBadge state={state} empty="chưa lập lịch" />
);

const DAG_TITLE: Record<string, string> = {
  [INGEST_DAG]: 'Thu nhận dữ liệu (M1)',
  [PROCESS_DAG]: 'Xử lý lưới (M4)',
};

const btn = 'inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold rounded-lg border transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed';
const input = 'rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:outline-none focus:ring-2 focus:ring-emerald-500';

/** Màn Pipeline (U2.18–U2.19): trạng thái hai DAG, lịch sử run (poll 5 giây), chi tiết task, kích hoạt run. */
export const PipelinesView: React.FC = () => {
  const [pipelines, setPipelines] = useState<IPipeline[]>([]);
  const [dagId, setDagId] = useState<string | null>(null);
  const [runs, setRuns] = useState<IPipelineRun[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [runId, setRunId] = useState<string | null>(null);
  const [detail, setDetail] = useState<IPipelineRunDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [form, setForm] = useState<IRunForm>(EMPTY_FORM);

  // Giá trị mới nhất cho vòng poll (không đưa vào deps để khỏi dựng lại interval mỗi lần đổi)
  const sel = useRef<{ dagId: string | null; offset: number; runId: string | null }>({
    dagId: null,
    offset: 0,
    runId: null,
  });
  const seq = useRef(0); // bỏ kết quả của lượt tải cũ khi người dùng đổi DAG/trang nhanh

  const refresh = useCallback(async () => {
    const mine = ++seq.current;
    try {
      const list = await pipelineService.list();
      const id = sel.current.dagId ?? list.find((p) => p.found)?.dag_id ?? list[0]?.dag_id ?? null;
      sel.current.dagId = id;
      let page = { runs: [] as IPipelineRun[], total: 0 };
      let det: IPipelineRunDetail | null = null;
      const target = list.find((p) => p.dag_id === id);
      if (id && target?.found) {
        page = await pipelineService.listRuns(id, PAGE, sel.current.offset);
        if (sel.current.runId) det = await pipelineService.getRun(id, sel.current.runId).catch(() => null);
      }
      if (mine !== seq.current) return;
      setPipelines(list);
      setDagId((cur) => cur ?? id);
      setRuns(page.runs);
      setTotal(page.total);
      setDetail(det);
      setError(null);
    } catch (err) {
      if (mine === seq.current) setError(apiError(err));
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    // Lần tải đầu chạy ở tick kế tiếp (cùng cách với các lần poll): setState không xảy ra đồng bộ trong effect
    const first = setTimeout(refresh, 0);
    const timer = setInterval(() => {
      if (!document.hidden) refresh();
    }, POLL_MS);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [refresh]);

  const choose = (id: string) => {
    setDagId(id);
    setOffset(0);
    setRunId(null);
    setDetail(null);
    setForm(EMPTY_FORM);
    sel.current = { dagId: id, offset: 0, runId: null };
    refresh();
  };
  const choosePage = (o: number) => {
    setOffset(o);
    sel.current = { ...sel.current, offset: o };
    refresh();
  };
  const chooseRun = (id: string | null) => {
    setRunId(id);
    setDetail(null);
    sel.current = { ...sel.current, runId: id };
    refresh();
  };

  const pipeline = pipelines.find((p) => p.dag_id === dagId) ?? null;
  const errors = dagId ? formErrors(dagId, form) : [];
  const warnings = dagId ? formWarnings(dagId, form) : [];

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await fn();
      setNotice(ok);
      await refresh();
    } catch (err) {
      setError(apiError(err));
    } finally {
      setBusy(false);
    }
  };

  const trigger = (e: React.FormEvent) => {
    e.preventDefault();
    if (!dagId || errors.length) return;
    const lines = [`Chạy ${DAG_TITLE[dagId] ?? dagId}?`, ...warnings.filter((w) => !w.startsWith('Không có tham số'))];
    if (lines.length > 1 && !window.confirm(lines.join('\n\n'))) return;
    act(async () => {
      const run = await pipelineService.trigger(dagId, buildRequest(dagId, form));
      chooseRun(run.run_id);
    }, 'Đã xếp run vào hàng đợi.');
  };

  const set = <K extends keyof IRunForm>(k: K, v: IRunForm[K]) => setForm((f) => ({ ...f, [k]: v }));

  return (
    <div className="space-y-6 max-w-5xl">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-lg font-bold text-slate-900">Pipeline</h2>
          <p className="text-xs text-slate-500 mt-1">Điều khiển Airflow qua API của hệ thống. Tự làm mới mỗi {POLL_MS / 1000} giây.</p>
        </div>
        <button type="button" onClick={() => refresh()} className={`${btn} border-slate-300 text-slate-700 hover:bg-slate-100`}>
          <RefreshCw className="h-3.5 w-3.5" />
          <span>Làm mới</span>
        </button>
      </div>

      {error && <p role="alert" className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">{error}</p>}
      {notice && <p role="status" className="rounded-lg bg-emerald-50 border border-emerald-200 px-3 py-2 text-xs text-emerald-700">{notice}</p>}

      {loading ? (
        <p className="text-xs text-slate-400 flex items-center gap-2"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Đang tải...</p>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {pipelines.map((p) => (
            <div
              key={p.dag_id}
              className={`rounded-2xl border bg-white p-4 ${p.dag_id === dagId ? 'border-emerald-500 ring-1 ring-emerald-500' : 'border-slate-200'}`}
            >
              <button type="button" onClick={() => choose(p.dag_id)} className="text-left w-full cursor-pointer" aria-pressed={p.dag_id === dagId}>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-bold text-slate-900">{DAG_TITLE[p.dag_id] ?? p.dag_id}</span>
                  {p.found ? (
                    <span className={`text-[10px] font-bold ${p.is_paused ? 'text-amber-700' : 'text-emerald-700'}`}>{p.is_paused ? 'ĐANG TẠM DỪNG' : 'ĐANG BẬT'}</span>
                  ) : (
                    <span className="text-[10px] font-bold text-rose-700">CHƯA NẠP</span>
                  )}
                </div>
                <p className="text-[11px] text-slate-400 mt-0.5 font-mono">{p.dag_id}</p>
                {p.found ? (
                  <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                    <dt className="text-slate-500">Lịch</dt>
                    <dd className="text-slate-800">{p.schedule === 'Asset' ? 'Khi có dữ liệu mới (Asset)' : (p.schedule_description ?? p.schedule ?? '—')}</dd>
                    <dt className="text-slate-500">Lần tới</dt>
                    <dd className="text-slate-800">{fmt(p.next_run_after)}</dd>
                    <dt className="text-slate-500">Run gần nhất</dt>
                    <dd className="text-slate-800">{p.latest_run ? <><StateBadge state={p.latest_run.state} /> <span className="text-slate-500">{fmt(p.latest_run.start_date ?? p.latest_run.queued_at)}</span></> : 'chưa chạy lần nào'}</dd>
                  </dl>
                ) : (
                  <p className="mt-3 text-xs text-slate-500">Airflow chưa nạp DAG này (đang quét, hoặc tệp DAG lỗi).</p>
                )}
                {p.has_import_errors && (
                  <p className="mt-2 flex items-center gap-1 text-xs text-rose-700"><AlertTriangle className="h-3.5 w-3.5" /> Tệp DAG có lỗi nạp (xem Airflow UI).</p>
                )}
              </button>
              {p.found && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => act(() => pipelineService.setPaused(p.dag_id, !p.is_paused), p.is_paused ? 'Đã bật pipeline.' : 'Đã tạm dừng pipeline.')}
                  className={`${btn} mt-3 border-slate-300 text-slate-700 hover:bg-slate-100`}
                >
                  {p.is_paused ? <Play className="h-3.5 w-3.5" /> : <Pause className="h-3.5 w-3.5" />}
                  <span>{p.is_paused ? 'Bật (bỏ tạm dừng)' : 'Tạm dừng'}</span>
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      {pipeline?.found && dagId && (
        <>
          <form onSubmit={trigger} className="bg-white border border-slate-200 rounded-2xl p-4 space-y-3">
            <h3 className="text-sm font-bold text-slate-900">Chạy thủ công: {DAG_TITLE[dagId] ?? dagId}</h3>
            {pipeline.is_paused && (
              <p className="text-xs text-amber-700">Pipeline đang tạm dừng: run vẫn được xếp hàng nhưng sẽ không chạy cho đến khi bật.</p>
            )}
            <div className="flex flex-wrap items-end gap-3">
              <label className="text-xs font-semibold text-slate-600">
                source
                <select className={`${input} block mt-1`} value={form.source} onChange={(e) => set('source', e.target.value)}>
                  <option value="">mặc định ({defaultSource(dagId)})</option>
                  {sourceChoices(dagId).map((id) => (
                    <option key={id} value={id}>{id === PROCESS_ALL ? 'all (mọi nguồn)' : sourceFullLabel(id)}</option>
                  ))}
                </select>
              </label>
              <label className="text-xs font-semibold text-slate-600">
                start (YYYY-MM-DD)
                <input className={`${input} block mt-1`} value={form.start} onChange={(e) => set('start', e.target.value)} placeholder={dagId === INGEST_DAG ? 'trống = tăng dần' : 'trống = mọi tệp chưa xử lý'} />
              </label>
              <label className="text-xs font-semibold text-slate-600">
                end (YYYY-MM-DD)
                <input className={`${input} block mt-1`} value={form.end} onChange={(e) => set('end', e.target.value)} placeholder="trống = hôm nay (UTC)" />
              </label>
              {dagId === INGEST_DAG && (
                <>
                  <label className="text-xs font-semibold text-slate-600">
                    lookback_days (0..{MAX_LOOKBACK_DAYS})
                    <input className={`${input} block mt-1 w-32`} inputMode="numeric" value={form.lookback} onChange={(e) => set('lookback', e.target.value)} placeholder="mặc định 7" />
                  </label>
                  <label className="flex items-center gap-2 text-xs font-semibold text-slate-600 pb-2">
                    <input type="checkbox" checked={form.retryRejected} onChange={(e) => set('retryRejected', e.target.checked)} /> retry_rejected
                  </label>
                </>
              )}
              {dagId === PROCESS_DAG && (
                <label className="flex items-center gap-2 text-xs font-semibold text-slate-600 pb-2">
                  <input type="checkbox" checked={form.force} onChange={(e) => set('force', e.target.checked)} /> force (xử lý lại cả tệp đã xong)
                </label>
              )}
            </div>
            {errors.length > 0 && (
              <ul role="alert" className="text-xs text-rose-700 list-disc pl-5">{errors.map((m) => <li key={m}>{m}</li>)}</ul>
            )}
            {warnings.length > 0 && (
              <ul className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 list-disc pl-6">{warnings.map((m) => <li key={m}>{m}</li>)}</ul>
            )}
            <button type="submit" disabled={busy || errors.length > 0} className={`${btn} border-emerald-600 bg-emerald-600 text-white hover:bg-emerald-700`}>
              {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Rocket className="h-3.5 w-3.5" />}
              <span>Chạy</span>
            </button>
          </form>

          <div className="bg-white border border-slate-200 rounded-2xl overflow-hidden">
            <div className="flex items-center justify-between px-4 py-2.5 bg-slate-50">
              <h3 className="text-sm font-bold text-slate-900">Lịch sử run ({total})</h3>
              <div className="flex items-center gap-2 text-xs">
                <button type="button" disabled={offset === 0} onClick={() => choosePage(Math.max(0, offset - PAGE))} className={`${btn} border-slate-300`}>Mới hơn</button>
                <span className="text-slate-500">{total === 0 ? 0 : offset + 1}–{Math.min(offset + PAGE, total)}</span>
                <button type="button" disabled={offset + PAGE >= total} onClick={() => choosePage(offset + PAGE)} className={`${btn} border-slate-300`}>Cũ hơn</button>
              </div>
            </div>
            <table className="w-full text-xs">
              <thead className="text-slate-500 text-left">
                <tr>
                  <th className="px-4 py-2 font-semibold">Run</th>
                  <th className="px-4 py-2 font-semibold">Trạng thái</th>
                  <th className="px-4 py-2 font-semibold">Loại</th>
                  <th className="px-4 py-2 font-semibold">Bắt đầu</th>
                  <th className="px-4 py-2 font-semibold">Kết thúc</th>
                  <th className="px-4 py-2 font-semibold">Tham số</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {runs.length === 0 ? (
                  <tr><td colSpan={6} className="px-4 py-6 text-center text-slate-400">Chưa có run nào.</td></tr>
                ) : runs.map((r) => (
                  <tr key={r.run_id} onClick={() => chooseRun(r.run_id === runId ? null : r.run_id)} className={`cursor-pointer hover:bg-slate-50 ${r.run_id === runId ? 'bg-emerald-50' : ''}`}>
                    <td className="px-4 py-2 font-mono text-[11px] text-slate-700">{r.run_id}{typeof r.conf.source === 'string' && <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 font-sans font-semibold text-slate-600">{sourceLabel(r.conf.source)}</span>}</td>
                    <td className="px-4 py-2"><StateBadge state={r.state} /></td>
                    <td className="px-4 py-2 text-slate-600">{r.run_type}</td>
                    <td className="px-4 py-2 text-slate-600">{fmt(r.start_date ?? r.queued_at)}</td>
                    <td className="px-4 py-2 text-slate-600">{fmt(r.end_date)}</td>
                    <td className="px-4 py-2 font-mono text-[11px] text-slate-500">{Object.keys(r.conf).length ? JSON.stringify(r.conf) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {runId && (
            <div className="bg-white border border-slate-200 rounded-2xl p-4">
              <h3 className="text-sm font-bold text-slate-900 flex items-center gap-2">
                Task của run <span className="font-mono text-[11px] font-normal text-slate-500">{runId}</span>
                {detail && ACTIVE.has(detail.state) && <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-600" />}
              </h3>
              {!detail ? (
                <p className="text-xs text-slate-400 mt-2">Đang tải...</p>
              ) : detail.tasks.length === 0 ? (
                <p className="text-xs text-slate-400 mt-2">Chưa có task nào (run mới xếp hàng, hoặc DAG đang tạm dừng).</p>
              ) : (
                <table className="w-full text-xs mt-3">
                  <thead className="text-slate-500 text-left">
                    <tr><th className="py-1.5 font-semibold">Task</th><th className="py-1.5 font-semibold">Trạng thái</th><th className="py-1.5 font-semibold">Lần thử</th><th className="py-1.5 font-semibold">Bắt đầu</th><th className="py-1.5 font-semibold">Thời lượng</th></tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {detail.tasks.map((t) => (
                      <tr key={`${t.task_id}:${t.map_index}`}>
                        <td className="py-1.5 font-mono text-[11px] text-slate-700">{t.task_id}{t.map_index >= 0 ? `[${t.map_index}]` : ''}</td>
                        <td className="py-1.5"><StateBadge state={t.state} /></td>
                        <td className="py-1.5 text-slate-600">{t.try_number}{t.max_tries ? `/${t.max_tries + 1}` : ''}</td>
                        <td className="py-1.5 text-slate-600">{fmt(t.start_date)}</td>
                        <td className="py-1.5 text-slate-600">{dur(t.duration_s)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
};
