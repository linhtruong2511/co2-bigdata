import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Download, FileText, Image as ImageIcon, Map as MapIcon, Square, Terminal, X } from 'lucide-react';
import { processingService, fetchJobFile, downloadJobFile, apiError } from '../../../services/processingApi.ts';
import type { IJob } from '../../../types/processing.ts';
import { Button, Card, ProgressBar, StatusBadge, formatBytes, formatTime, Notice } from './ui.tsx';

/** Theo dõi một tác vụ: hỏi trạng thái mỗi 2 giây cho đến khi kết thúc. */
export function useJob(jobId: string | null) {
  const [job, setJob] = useState<IJob | null>(null);
  const [error, setError] = useState('');
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const poll = useCallback(async (id: string) => {
    try {
      const j = await processingService.getJob(id);
      setJob(j);
      setError('');
      if (j.status === 'queued' || j.status === 'running') timer.current = setTimeout(() => poll(id), 2000);
    } catch (e) {
      setError(apiError(e));
      timer.current = setTimeout(() => poll(id), 5000);
    }
  }, []);

  useEffect(() => {
    if (timer.current) clearTimeout(timer.current);
    setJob(null);
    if (jobId) poll(jobId);
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [jobId, poll]);

  return { job, error, refresh: () => jobId && poll(jobId) };
}

/** Ảnh kết quả: tải bằng axios (có token) rồi hiển thị qua blob URL; bấm để mở ảnh gốc ở thẻ mới. */
const JobImage: React.FC<{ jobId: string; name: string; label: string }> = ({ jobId, name, label }) => {
  const [url, setUrl] = useState<string | null>(null);
  const [err, setErr] = useState('');

  useEffect(() => {
    let alive = true;
    let objectUrl: string | null = null;
    fetchJobFile(jobId, name)
      .then((blob) => {
        if (!alive) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch((e) => alive && setErr(apiError(e)));
    return () => {
      alive = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [jobId, name]);

  return (
    <a href={url ?? undefined} target="_blank" rel="noreferrer" className="block group">
      {url ? (
        <img
          src={url}
          alt={label}
          className="w-full rounded-xl border border-slate-200 group-hover:border-emerald-400 bg-white"
        />
      ) : (
        <div className="w-full aspect-video rounded-xl border border-slate-200 bg-slate-50 flex items-center justify-center text-[11px] text-slate-400">
          {err || 'Đang tải ảnh…'}
        </div>
      )}
      <span className="block text-[11px] text-slate-500 mt-1">{label}</span>
    </a>
  );
};

const KIND_ICON: Record<string, React.ComponentType<{ className?: string }>> = {
  image: ImageIcon,
  raster: MapIcon,
  vector: MapIcon,
};

interface JobPanelProps {
  jobId: string | null;
  onClose?: () => void;
  renderResult?: (job: IJob) => React.ReactNode;
  onFinished?: (job: IJob) => void;
}

export const JobPanel: React.FC<JobPanelProps> = ({ jobId, onClose, renderResult, onFinished }) => {
  const { job, error } = useJob(jobId);
  const [log, setLog] = useState('');
  const [showLog, setShowLog] = useState(false);
  const [busy, setBusy] = useState(false);
  const notified = useRef<string | null>(null);

  useEffect(() => {
    if (!jobId || !showLog) return;
    let alive = true;
    const load = () => processingService.getJobLog(jobId).then((l) => alive && setLog(l)).catch(() => undefined);
    load();
    const t = setInterval(load, 3000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [jobId, showLog, job?.status]);

  useEffect(() => {
    if (job && ['completed', 'failed', 'cancelled'].includes(job.status) && notified.current !== job.id) {
      notified.current = job.id;
      onFinished?.(job);
    }
  }, [job, onFinished]);

  if (!jobId) return null;

  const cancel = async () => {
    setBusy(true);
    try {
      await processingService.cancelJob(jobId);
    } finally {
      setBusy(false);
    }
  };

  const running = job && (job.status === 'queued' || job.status === 'running');
  const images = (job?.files || []).filter((f) => f.kind === 'image');

  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          {job ? job.type_label : 'Tác vụ'} {job && <StatusBadge status={job.status} />}
        </span>
      }
      subtitle={
        job ? `Mã ${job.id} · bắt đầu ${formatTime(job.started_at || job.created_at)}${job.duration_s ? ` · ${job.duration_s} giây` : ''}` : jobId
      }
      actions={
        <>
          <Button variant="ghost" onClick={() => setShowLog((s) => !s)}>
            <Terminal className="h-3.5 w-3.5" /> Nhật ký
          </Button>
          {running && (
            <Button variant="danger" onClick={cancel} loading={busy}>
              <Square className="h-3.5 w-3.5" /> Huỷ
            </Button>
          )}
          {onClose && (
            <Button variant="ghost" onClick={onClose}>
              <X className="h-3.5 w-3.5" />
            </Button>
          )}
        </>
      }
    >
      <div className="space-y-4">
        {error && <Notice tone="error">{error}</Notice>}
        {job && running && (
          <div className="space-y-1.5">
            <ProgressBar value={job.progress} />
            <p className="text-[11px] text-slate-500">
              {job.progress}% · {job.message}
            </p>
          </div>
        )}
        {job?.status === 'failed' && <Notice tone="error">{job.error}</Notice>}
        {showLog && (
          <pre className="bg-slate-900 text-slate-100 text-[10.5px] leading-relaxed rounded-xl p-3 max-h-72 overflow-auto whitespace-pre-wrap">
            {log || 'Chưa có nhật ký.'}
          </pre>
        )}
        {job?.status === 'completed' && renderResult && renderResult(job)}
        {images.length > 0 && (
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
            {images.map((f) => (
              <JobImage key={f.name} jobId={job!.id} name={f.name} label={f.label} />
            ))}
          </div>
        )}
        {job && job.files.length > 0 && (
          <div>
            <h4 className="text-[11px] font-bold text-slate-600 uppercase tracking-wide mb-2">File kết quả</h4>
            <ul className="divide-y divide-slate-100 border border-slate-200 rounded-xl">
              {job.files.map((f) => {
                const Icon = KIND_ICON[f.kind] || FileText;
                return (
                  <li key={f.name} className="flex items-center justify-between px-3 py-2 text-xs">
                    <span className="flex items-center gap-2 min-w-0">
                      <Icon className="h-3.5 w-3.5 text-slate-400 shrink-0" />
                      <span className="truncate text-slate-700">{f.label}</span>
                      <span className="text-slate-400 shrink-0">
                        ({f.name}, {formatBytes(f.size)})
                      </span>
                    </span>
                    <button
                      type="button"
                      onClick={() => downloadJobFile(job.id, f.name).catch((e) => window.alert(apiError(e)))}
                      className="inline-flex items-center gap-1 text-emerald-700 hover:text-emerald-900 font-semibold shrink-0"
                    >
                      <Download className="h-3.5 w-3.5" /> Tải
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </div>
    </Card>
  );
};
