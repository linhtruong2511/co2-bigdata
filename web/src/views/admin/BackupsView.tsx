import React, { useCallback, useEffect, useRef, useState } from 'react';
import { DatabaseBackup, FolderSync, Loader2 } from 'lucide-react';
import { apiError, backupService } from '../../services/adminApi.ts';
import { StatusBadge } from './components/StatusBadge.tsx';
import type {
  IBackupDisk,
  IBackupJob,
  IDbBackups,
  IDbSnapshot,
  IFilesBackups,
  IFilesRun,
} from '../../types/backup.ts';

const FAST_MS = 5000; // có lần chạy đang diễn ra
const IDLE_MS = 30000; // không có: chỉ để thấy lần chạy do CLI/người khác bắt đầu
const PAGE = 20;

const fmt = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString('vi-VN') : '—');
const dur = (s: number | null | undefined) => (s == null ? '—' : s < 90 ? `${Math.round(s)} giây` : `${(s / 60).toFixed(1)} phút`);
const bytes = (n: number) => {
  if (n < 1024) return `${n} B`;
  const u = ['KB', 'MB', 'GB', 'TB'];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < u.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toFixed(v >= 100 ? 0 : 1)} ${u[i]}`;
};

const btn = 'inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold rounded-lg border transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed';
const primary = `${btn} border-emerald-600 bg-emerald-600 text-white hover:bg-emerald-700`;

const OP_LABEL: Record<string, string> = { create: 'Tạo backup', verify: 'Kiểm tra', restore: 'Khôi phục' };

// ---------------------------------------------------------------- tải + poll
/** Tải một danh sách backup, tự làm mới (nhanh khi có lần chạy đang diễn ra) và bỏ qua khi tab trình duyệt ẩn. */
function useBackupData<T extends { job: IBackupJob | null }>(load: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const seq = useRef(0); // bỏ kết quả của lượt tải cũ

  const refresh = useCallback(async () => {
    const mine = ++seq.current;
    try {
      const next = await load();
      if (mine !== seq.current) return;
      setData(next);
      setError(null);
    } catch (err) {
      if (mine === seq.current) setError(apiError(err));
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, [load]);

  const running = data?.job?.state === 'running';

  useEffect(() => {
    // Lần tải đầu chạy ở tick kế tiếp (như PipelinesView): setState không xảy ra đồng bộ trong effect
    const first = setTimeout(refresh, 0);
    return () => clearTimeout(first);
  }, [refresh]);

  useEffect(() => {
    const timer = setInterval(() => {
      if (!document.hidden) refresh();
    }, running ? FAST_MS : IDLE_MS);
    return () => clearInterval(timer);
  }, [refresh, running]);

  return { data, error, loading, running, refresh };
}

// ---------------------------------------------------------------- thành phần dùng chung
const Info: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <>
    <dt className="text-slate-500">{label}</dt>
    <dd className="text-slate-800 break-all">{children}</dd>
  </>
);

const DiskInfo: React.FC<{ disk: IBackupDisk }> = ({ disk }) => {
  const low = disk.total_bytes > 0 && disk.free_bytes / disk.total_bytes < 0.1;
  return (
    <span className={low ? 'text-rose-700 font-semibold' : undefined}>
      {bytes(disk.free_bytes)} trống / {bytes(disk.total_bytes)}
      {low && ' (sắp đầy)'}
    </span>
  );
};

/** Lần chạy gần nhất của một loại backup: trạng thái, giai đoạn, thanh tiến độ, lỗi. */
const JobCard: React.FC<{ job: IBackupJob | null }> = ({ job }) => {
  if (!job) return <p className="text-xs text-slate-400">Chưa có lần chạy nào.</p>;
  const running = job.state === 'running';
  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-2" role="status">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="font-bold text-slate-800">{OP_LABEL[job.op] ?? job.op}</span>
        <StatusBadge state={job.state} />
        <span className="font-mono text-[11px] text-slate-500">{job.id}</span>
        <span className="text-slate-500">· {job.trigger === 'api' ? 'bấm nút' : 'lệnh CLI'}</span>
        {running && <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-600" />}
      </div>
      {(job.phase || job.message) && (
        <p className="text-xs text-slate-700">
          {job.phase && <span className="font-semibold">{job.phase}: </span>}
          {job.message}
        </p>
      )}
      {running && (
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200" aria-label="Tiến độ backup">
          <div
            className={`h-full rounded-full bg-sky-500 ${job.progress == null ? 'w-1/3 animate-pulse' : ''}`}
            style={job.progress == null ? undefined : { width: `${job.progress}%` }}
          />
        </div>
      )}
      {job.error && <p className="text-xs text-rose-700 break-words">{job.error}</p>}
      <p className="text-[11px] text-slate-400">
        Bắt đầu {fmt(job.started_at)}
        {job.finished_at ? ` · xong ${fmt(job.finished_at)}` : running ? ` · cập nhật ${fmt(job.updated_at)}` : ''}
      </p>
    </div>
  );
};

const Alerts: React.FC<{ error: string | null; notice: string | null }> = ({ error, notice }) => (
  <>
    {error && <p role="alert" className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">{error}</p>}
    {notice && <p role="status" className="rounded-lg bg-emerald-50 border border-emerald-200 px-3 py-2 text-xs text-emerald-700">{notice}</p>}
  </>
);

const Cli: React.FC<{ title: string; lines: string[] }> = ({ title, lines }) => (
  <div className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
    <p className="text-[11px] font-semibold text-slate-600">{title}</p>
    <pre className="mt-1 overflow-x-auto text-[11px] leading-relaxed text-slate-700 select-text">{lines.join('\n')}</pre>
  </div>
);

const Loading: React.FC = () => (
  <p className="text-xs text-slate-400 flex items-center gap-2"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Đang tải...</p>
);

// ---------------------------------------------------------------- tab CSDL
const VerifyBadge: React.FC<{ snap: IDbSnapshot }> = ({ snap }) => {
  const v = snap.verify;
  if (!v) return <span className="text-slate-400">chưa kiểm</span>;
  const cls = v.ok ? 'bg-emerald-50 text-emerald-700 border-emerald-200' : 'bg-rose-50 text-rose-700 border-rose-200';
  return (
    <span className={`inline-block rounded border px-1.5 py-0.5 text-[10px] font-bold ${cls}`} title={`Kiểm tra lúc ${fmt(v.checked_at)}`}>
      {v.ok ? (v.restore_drill ? 'đạt (đã diễn tập khôi phục)' : 'đạt (SHA-256)') : 'KHÔNG đạt'}
    </span>
  );
};

const DbTab: React.FC = () => {
  const { data, error, loading, running, refresh } = useBackupData<IDbBackups>(backupService.listDb);
  const [starting, setStarting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);

  const start = async () => {
    setStarting(true);
    setActionError(null);
    setNotice(null);
    try {
      const r = await backupService.startDb();
      setNotice(`Đã khởi chạy backup CSDL ${r.id}.`);
    } catch (err) {
      setActionError(apiError(err));
    } finally {
      setStarting(false);
      refresh(); // 409 cũng cần cập nhật để thấy lần chạy đang diễn ra
    }
  };

  const snaps = data?.snapshots ?? [];
  const detail = snaps.find((s) => s.id === selected) ?? null;
  const page = snaps.slice(offset, offset + PAGE);

  return (
    <div className="space-y-4">
      <Alerts error={actionError ?? error} notice={notice} />
      {loading ? <Loading /> : !data ? null : (
        <>
          <div className="bg-white border border-slate-200 rounded-2xl p-4 space-y-3">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3 className="text-sm font-bold text-slate-900">Backup CSDL (Postgres)</h3>
                <p className="text-xs text-slate-500 mt-1">
                  Mỗi lần bấm tạo một snapshot <code>pg_dump</code> mới; chỉ giữ {data.keep > 0 ? `${data.keep} snapshot gần nhất (cái cũ hơn tự xóa sau khi backup thành công)` : 'tất cả snapshot'}.
                </p>
              </div>
              <button type="button" disabled={starting || running} onClick={start} className={primary}>
                {starting || running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <DatabaseBackup className="h-3.5 w-3.5" />}
                <span>{running ? 'Đang chạy...' : 'Tạo backup CSDL'}</span>
              </button>
            </div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">
              <Info label="Thư mục">{data.dir}</Info>
              <Info label="Ổ đĩa"><DiskInfo disk={data.disk} /></Info>
              <Info label="CSDL">{data.databases.join(', ')}</Info>
            </dl>
            <JobCard job={data.job} />
          </div>

          <div className="bg-white border border-slate-200 rounded-2xl overflow-hidden">
            <div className="flex items-center justify-between px-4 py-2.5 bg-slate-50">
              <h3 className="text-sm font-bold text-slate-900">Snapshot ({snaps.length})</h3>
              <div className="flex items-center gap-2 text-xs">
                <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} className={`${btn} border-slate-300`}>Mới hơn</button>
                <span className="text-slate-500">{snaps.length === 0 ? 0 : offset + 1}–{Math.min(offset + PAGE, snaps.length)}</span>
                <button type="button" disabled={offset + PAGE >= snaps.length} onClick={() => setOffset(offset + PAGE)} className={`${btn} border-slate-300`}>Cũ hơn</button>
              </div>
            </div>
            <table className="w-full text-xs">
              <thead className="text-slate-500 text-left">
                <tr>
                  <th className="px-4 py-2 font-semibold">Snapshot</th>
                  <th className="px-4 py-2 font-semibold">Tạo lúc</th>
                  <th className="px-4 py-2 font-semibold">Thời lượng</th>
                  <th className="px-4 py-2 font-semibold">CSDL</th>
                  <th className="px-4 py-2 font-semibold">Dung lượng</th>
                  <th className="px-4 py-2 font-semibold">Kiểm tra</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {page.length === 0 ? (
                  <tr><td colSpan={6} className="px-4 py-6 text-center text-slate-400">Chưa có snapshot nào.</td></tr>
                ) : page.map((s) => (
                  <tr key={s.id} onClick={() => setSelected(s.id === selected ? null : s.id)} className={`cursor-pointer hover:bg-slate-50 ${s.id === selected ? 'bg-emerald-50' : ''}`}>
                    <td className="px-4 py-2 font-mono text-[11px] text-slate-700">{s.id}</td>
                    <td className="px-4 py-2 text-slate-600">{fmt(s.created_at)}</td>
                    <td className="px-4 py-2 text-slate-600">{dur(s.duration_s)}</td>
                    <td className="px-4 py-2 text-slate-600">{s.databases.map((d) => d.name).join(', ')}</td>
                    <td className="px-4 py-2 text-slate-600">{bytes(s.total_bytes)}</td>
                    <td className="px-4 py-2"><VerifyBadge snap={s} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {detail && (
            <div className="bg-white border border-slate-200 rounded-2xl p-4 space-y-3">
              <h3 className="text-sm font-bold text-slate-900">Snapshot <span className="font-mono text-[11px] font-normal text-slate-500">{detail.id}</span></h3>
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">
                <Info label="Tạo bởi">{detail.trigger === 'api' ? 'nút bấm' : 'lệnh CLI'}</Info>
                <Info label="Postgres server">{detail.server_version ?? '—'}</Info>
                {detail.skipped.length > 0 && <Info label="Bỏ qua (chưa tồn tại)">{detail.skipped.join(', ')}</Info>}
              </dl>
              <table className="w-full text-xs">
                <thead className="text-slate-500 text-left">
                  <tr><th className="py-1.5 font-semibold">CSDL</th><th className="py-1.5 font-semibold">Dung lượng</th><th className="py-1.5 font-semibold">SHA-256</th></tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {detail.databases.map((d) => (
                    <tr key={d.name}>
                      <td className="py-1.5 font-mono text-[11px] text-slate-700">{d.name}</td>
                      <td className="py-1.5 text-slate-600">{bytes(d.size_bytes)}</td>
                      <td className="py-1.5 font-mono text-[11px] text-slate-500" title={d.sha256}>{d.sha256.slice(0, 16)}…</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {detail.verify && (
                <div className="text-xs space-y-1">
                  <p className="text-slate-600">Kiểm tra lúc {fmt(detail.verify.checked_at)}: <VerifyBadge snap={detail} /></p>
                  {detail.verify.databases.filter((d) => d.ok === false).map((d) => (
                    <p key={String(d.name)} className="text-rose-700">{String(d.name)}: {String(d.error ?? 'không đạt')}</p>
                  ))}
                </div>
              )}
              <Cli
                title="Kiểm tra và khôi phục chỉ làm bằng CLI (khôi phục ghi đè dữ liệu, cần dừng dịch vụ trước):"
                lines={[
                  `docker compose exec api python -m co2.backup db verify ${detail.id}`,
                  `docker compose exec api python -m co2.backup db restore --snapshot ${detail.id} --database co2 --target <tên CSDL đích> --yes`,
                ]}
              />
            </div>
          )}
        </>
      )}
    </div>
  );
};

// ---------------------------------------------------------------- tab tệp S3
const RunTotals: React.FC<{ run: IFilesRun }> = ({ run }) => {
  const t = run.totals;
  return (
    <>
      chép {t.copied ?? 0}, bỏ qua {t.skipped ?? 0}
      {(t.pruned ?? 0) > 0 && `, xóa ${t.pruned}`}
      {(t.errors ?? 0) > 0 && <span className="text-rose-700">, {t.errors} lỗi</span>}
    </>
  );
};

const FilesTab: React.FC = () => {
  const { data, error, loading, running, refresh } = useBackupData<IFilesBackups>(backupService.listFiles);
  const [starting, setStarting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [picked, setPicked] = useState<string[] | null>(null); // null = tất cả bucket
  const [prune, setPrune] = useState(false);

  const buckets = data?.buckets ?? [];
  const chosen = picked ?? buckets;
  const toggle = (b: string) => setPicked(chosen.includes(b) ? chosen.filter((x) => x !== b) : buckets.filter((x) => x === b || chosen.includes(x)));

  const start = async () => {
    if (chosen.length === 0) return;
    if (prune && !window.confirm('Xóa khỏi gương các tệp đã biến mất ở bucket nguồn?\n\nBản backup của chúng sẽ mất vĩnh viễn (không hoàn tác).')) return;
    setStarting(true);
    setActionError(null);
    setNotice(null);
    try {
      const r = await backupService.startFiles({
        ...(chosen.length === buckets.length ? {} : { buckets: chosen }),
        prune,
      });
      setNotice(`Đã khởi chạy backup tệp ${r.id}.`);
    } catch (err) {
      setActionError(apiError(err));
    } finally {
      setStarting(false);
      refresh();
    }
  };

  const runs = data?.runs ?? [];
  const detail = runs.find((r) => r.id === selected) ?? null;
  const page = runs.slice(offset, offset + PAGE);
  const verify = data?.verify ?? null;

  return (
    <div className="space-y-4">
      <Alerts error={actionError ?? error} notice={notice} />
      {loading ? <Loading /> : !data ? null : (
        <>
          <div className="bg-white border border-slate-200 rounded-2xl p-4 space-y-3">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3 className="text-sm font-bold text-slate-900">Backup tệp (S3)</h3>
                <p className="text-xs text-slate-500 mt-1">
                  Gương tăng dần của các bucket: lần đầu chép hết, các lần sau chỉ chép tệp mới hoặc đã đổi. Gương chỉ phản ánh trạng thái mới nhất của bucket.
                </p>
              </div>
              <button type="button" disabled={starting || running || chosen.length === 0} onClick={start} className={primary}>
                {starting || running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FolderSync className="h-3.5 w-3.5" />}
                <span>{running ? 'Đang chạy...' : 'Tạo backup tệp'}</span>
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
              <span className="font-semibold text-slate-600">Bucket:</span>
              {buckets.map((b) => (
                <label key={b} className="flex items-center gap-1.5 text-slate-700">
                  <input type="checkbox" checked={chosen.includes(b)} disabled={starting || running} onChange={() => toggle(b)} /> {b}
                </label>
              ))}
              <label className="flex items-center gap-1.5 text-amber-800 ml-2">
                <input type="checkbox" checked={prune} disabled={starting || running} onChange={(e) => setPrune(e.target.checked)} /> prune (xóa khỏi gương tệp đã biến mất ở nguồn)
              </label>
            </div>
            {chosen.length === 0 && <p role="alert" className="text-xs text-rose-700">Chọn ít nhất một bucket.</p>}
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">
              <Info label="Thư mục">{data.dir}</Info>
              <Info label="Ổ đĩa"><DiskInfo disk={data.disk} /></Info>
              {verify && (
                <Info label="Kiểm tra gần nhất">
                  {fmt(verify.checked_at)}: {verify.ok ? (verify.up_to_date ? 'đạt, khớp hoàn toàn với bucket' : 'đạt (gương không mất/hỏng; bucket có thay đổi sau lần backup)') : <span className="text-rose-700 font-semibold">KHÔNG đạt</span>}
                  {verify.deep && ' · đã băm MD5'}
                </Info>
              )}
            </dl>
            <JobCard job={data.job} />
          </div>

          <div className="bg-white border border-slate-200 rounded-2xl overflow-hidden">
            <h3 className="px-4 py-2.5 bg-slate-50 text-sm font-bold text-slate-900">Gương hiện có</h3>
            <table className="w-full text-xs">
              <thead className="text-slate-500 text-left">
                <tr>
                  <th className="px-4 py-2 font-semibold">Bucket</th>
                  <th className="px-4 py-2 font-semibold">Số tệp</th>
                  <th className="px-4 py-2 font-semibold">Dung lượng</th>
                  <th className="px-4 py-2 font-semibold">Đồng bộ lần cuối</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.mirror.map((m) => (
                  <tr key={m.bucket}>
                    <td className="px-4 py-2 font-mono text-[11px] text-slate-700">{m.bucket}</td>
                    <td className="px-4 py-2 text-slate-600">{m.objects.toLocaleString('vi-VN')}</td>
                    <td className="px-4 py-2 text-slate-600">{bytes(m.bytes)}</td>
                    <td className="px-4 py-2 text-slate-600">{m.last_sync ? fmt(m.last_sync) : 'chưa backup'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="bg-white border border-slate-200 rounded-2xl overflow-hidden">
            <div className="flex items-center justify-between px-4 py-2.5 bg-slate-50">
              <h3 className="text-sm font-bold text-slate-900">Lịch sử các lần chạy ({runs.length})</h3>
              <div className="flex items-center gap-2 text-xs">
                <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} className={`${btn} border-slate-300`}>Mới hơn</button>
                <span className="text-slate-500">{runs.length === 0 ? 0 : offset + 1}–{Math.min(offset + PAGE, runs.length)}</span>
                <button type="button" disabled={offset + PAGE >= runs.length} onClick={() => setOffset(offset + PAGE)} className={`${btn} border-slate-300`}>Cũ hơn</button>
              </div>
            </div>
            <table className="w-full text-xs">
              <thead className="text-slate-500 text-left">
                <tr>
                  <th className="px-4 py-2 font-semibold">Lần chạy</th>
                  <th className="px-4 py-2 font-semibold">Trạng thái</th>
                  <th className="px-4 py-2 font-semibold">Bắt đầu</th>
                  <th className="px-4 py-2 font-semibold">Thời lượng</th>
                  <th className="px-4 py-2 font-semibold">Kết quả</th>
                  <th className="px-4 py-2 font-semibold">Đã chép</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {page.length === 0 ? (
                  <tr><td colSpan={6} className="px-4 py-6 text-center text-slate-400">Chưa có lần backup tệp nào.</td></tr>
                ) : page.map((r) => (
                  <tr key={r.id} onClick={() => setSelected(r.id === selected ? null : r.id)} className={`cursor-pointer hover:bg-slate-50 ${r.id === selected ? 'bg-emerald-50' : ''}`}>
                    <td className="px-4 py-2 font-mono text-[11px] text-slate-700">{r.id}</td>
                    <td className="px-4 py-2"><StatusBadge state={r.state} /></td>
                    <td className="px-4 py-2 text-slate-600">{fmt(r.started_at)}</td>
                    <td className="px-4 py-2 text-slate-600">{dur(r.duration_s)}</td>
                    <td className="px-4 py-2 text-slate-600"><RunTotals run={r} /></td>
                    <td className="px-4 py-2 text-slate-600">{bytes(r.totals.bytes_copied ?? 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {detail && (
            <div className="bg-white border border-slate-200 rounded-2xl p-4 space-y-3">
              <h3 className="text-sm font-bold text-slate-900">Lần chạy <span className="font-mono text-[11px] font-normal text-slate-500">{detail.id}</span></h3>
              <p className="text-xs text-slate-500">
                {detail.trigger === 'api' ? 'Bấm nút' : 'Lệnh CLI'} · {fmt(detail.started_at)} → {fmt(detail.finished_at)}{detail.prune && ' · có prune'}
              </p>
              {detail.error && <p className="text-xs text-rose-700 break-words">{detail.error}</p>}
              {Object.entries(detail.failed_buckets).map(([b, why]) => (
                <p key={b} className="text-xs text-rose-700 break-words">Bucket {b} không đọc được: {why}</p>
              ))}
              <table className="w-full text-xs">
                <thead className="text-slate-500 text-left">
                  <tr>
                    <th className="py-1.5 font-semibold">Bucket</th>
                    <th className="py-1.5 font-semibold">Liệt kê</th>
                    <th className="py-1.5 font-semibold">Chép</th>
                    <th className="py-1.5 font-semibold">Bỏ qua</th>
                    <th className="py-1.5 font-semibold">Xóa</th>
                    <th className="py-1.5 font-semibold">Đã chép</th>
                    <th className="py-1.5 font-semibold">Lỗi</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {detail.buckets.map((b) => (
                    <tr key={b.bucket} className="align-top">
                      <td className="py-1.5 font-mono text-[11px] text-slate-700">{b.bucket}</td>
                      <td className="py-1.5 text-slate-600">{b.listed}</td>
                      <td className="py-1.5 text-slate-600">{b.copied}</td>
                      <td className="py-1.5 text-slate-600">{b.skipped}</td>
                      <td className="py-1.5 text-slate-600">{b.pruned}</td>
                      <td className="py-1.5 text-slate-600">{bytes(b.bytes_copied)}</td>
                      <td className="py-1.5 text-slate-600">
                        {b.errors > 0 ? (
                          <span className="text-rose-700" title={b.error_samples.join('\n')}>{b.errors}</span>
                        ) : 0}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {detail.buckets.some((b) => b.error_samples.length > 0) && (
                <ul className="text-[11px] text-rose-700 list-disc pl-5 break-words">
                  {detail.buckets.flatMap((b) => b.error_samples.map((s) => <li key={`${b.bucket}:${s}`}>{b.bucket}: {s}</li>))}
                </ul>
              )}
              <Cli
                title="Kiểm tra và khôi phục chỉ làm bằng CLI (mặc định chỉ chép lại tệp đang thiếu trong bucket):"
                lines={[
                  'docker compose exec api python -m co2.backup files verify [--deep]',
                  'docker compose exec api python -m co2.backup files restore [--bucket <tên>] [--overwrite] --yes',
                ]}
              />
            </div>
          )}
        </>
      )}
    </div>
  );
};

// ---------------------------------------------------------------- màn hình
type Tab = 'db' | 'files';

const TABS: Array<{ id: Tab; label: string }> = [
  { id: 'db', label: 'CSDL' },
  { id: 'files', label: 'Tệp (S3)' },
];

/** Màn Sao lưu (`/admin/backups`): hai loại độc lập, mỗi loại một tab có nút tạo backup, tiến độ và lịch sử. */
export const BackupsView: React.FC = () => {
  const [tab, setTab] = useState<Tab>('db');

  return (
    <div className="space-y-6 max-w-5xl">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-lg font-bold text-slate-900">Sao lưu</h2>
          <p className="text-xs text-slate-500 mt-1">
            Hai loại backup chạy độc lập (có thể chạy cùng lúc). Khôi phục chỉ làm bằng CLI. Nên chạy sau khi pipeline xong và nhớ lưu riêng <code>AIRFLOW_FERNET_KEY</code>: backup không chứa tệp <code>.env</code>.
          </p>
        </div>
      </div>

      <div role="tablist" className="flex gap-1 border-b border-slate-200">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={tab === t.id}
            onClick={() => setTab(t.id)}
            className={`px-4 py-2 text-xs font-bold border-b-2 -mb-px cursor-pointer ${tab === t.id ? 'border-emerald-600 text-emerald-800' : 'border-transparent text-slate-500 hover:text-slate-800'}`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === 'db' ? <DbTab /> : <FilesTab />}
    </div>
  );
};
