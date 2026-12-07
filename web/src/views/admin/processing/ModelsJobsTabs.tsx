import React, { useCallback, useEffect, useState } from 'react';
import { Eye, RefreshCw, Trash2 } from 'lucide-react';
import { processingService, apiError } from '../../../services/processingApi.ts';
import type { IJob, IModelMeta } from '../../../types/processing.ts';
import { JobPanel } from './JobPanel.tsx';
import { Button, Card, DataTable, Notice, StatusBadge, formatBytes, formatTime } from './ui.tsx';

const TASK_LABEL: Record<string, string> = {
  imputation: 'Khôi phục dữ liệu thiếu',
  co_co2: 'CO → CO2',
  xco2_co2: 'XCO2 → CO2',
};

function summarize(m: IModelMeta): string {
  if (m.task === 'co_co2') return `${m.formula || ''}; R² CV ${m.metrics?.['R2 kiểm định 10 phần'] ?? ''}`;
  if (m.task === 'xco2_co2') {
    const r = m.metrics || {};
    return Object.entries(r)
      .map(([k, v]: [string, any]) => `${k}: R² ${v?.R2}`)
      .join(' · ');
  }
  return `${(m.variables || []).join(', ')} · ${m.epochs} epoch · ${m.n_params ?? '?'} tham số · ${m.train_seconds ?? '?'} s`;
}

export const ModelsTab: React.FC = () => {
  const [models, setModels] = useState<IModelMeta[]>([]);
  const [error, setError] = useState('');
  const load = useCallback(() => {
    processingService
      .listModels()
      .then(setModels)
      .catch((e) => setError(apiError(e)));
  }, []);
  useEffect(load, [load]);

  const remove = async (id: string) => {
    if (!window.confirm(`Xoá mô hình ${id}? Lần chạy sau sẽ phải huấn luyện lại.`)) return;
    await processingService.deleteModel(id).catch((e) => setError(apiError(e)));
    load();
  };

  return (
    <Card
      title="Kho mô hình đã huấn luyện (pretrained)"
      subtitle="Mô hình được lưu trong co2_data/processing/models/. Tác vụ sẽ dùng lại mô hình cùng dữ liệu và tham số thay vì huấn luyện lại."
      actions={
        <Button variant="ghost" onClick={load}>
          <RefreshCw className="h-3.5 w-3.5" /> Làm mới
        </Button>
      }
    >
      {error && <Notice tone="error">{error}</Notice>}
      {models.length === 0 ? (
        <p className="text-xs text-slate-400">Chưa có mô hình nào.</p>
      ) : (
        <div className="overflow-auto border border-slate-200 rounded-xl">
          <table className="min-w-full text-[11.5px]">
            <thead className="bg-slate-50">
              <tr className="text-slate-600 text-left">
                <th className="px-2.5 py-2">Nhiệm vụ</th>
                <th className="px-2.5 py-2">Phương pháp</th>
                <th className="px-2.5 py-2">Mã mô hình</th>
                <th className="px-2.5 py-2">Thông tin</th>
                <th className="px-2.5 py-2">Huấn luyện lúc</th>
                <th className="px-2.5 py-2">Dung lượng</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {models.map((m) => (
                <tr key={m.id} className="border-t border-slate-100">
                  <td className="px-2.5 py-1.5">{TASK_LABEL[m.task] || m.task}</td>
                  <td className="px-2.5 py-1.5 font-semibold">{m.method}</td>
                  <td className="px-2.5 py-1.5 font-mono text-[10.5px] text-slate-500">{m.id}</td>
                  <td className="px-2.5 py-1.5 text-slate-600 max-w-[480px]">{summarize(m)}</td>
                  <td className="px-2.5 py-1.5 whitespace-nowrap">{formatTime(m.created_at)}</td>
                  <td className="px-2.5 py-1.5">{formatBytes(m.size)}</td>
                  <td className="px-2.5 py-1.5">
                    <button type="button" className="text-rose-500 hover:text-rose-700" onClick={() => remove(m.id)}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
};

export const JobsTab: React.FC = () => {
  const [jobs, setJobs] = useState<IJob[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState('');

  const load = useCallback(() => {
    processingService
      .listJobs()
      .then(setJobs)
      .catch((e) => setError(apiError(e)));
  }, []);
  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [load]);

  const remove = async (id: string) => {
    if (!window.confirm('Xoá tác vụ và toàn bộ file kết quả?')) return;
    await processingService.deleteJob(id).catch((e) => setError(apiError(e)));
    if (open === id) setOpen(null);
    load();
  };

  return (
    <div className="space-y-5">
      <Card
        title="Tác vụ & kết quả"
        subtitle="Mọi tác vụ xử lý chạy nền; kết quả lưu trong co2_data/processing/jobs/<mã tác vụ>/."
        actions={
          <Button variant="ghost" onClick={load}>
            <RefreshCw className="h-3.5 w-3.5" /> Làm mới
          </Button>
        }
      >
        {error && <Notice tone="error">{error}</Notice>}
        {jobs.length === 0 ? (
          <p className="text-xs text-slate-400">Chưa có tác vụ nào.</p>
        ) : (
          <div className="overflow-auto border border-slate-200 rounded-xl max-h-[420px]">
            <table className="min-w-full text-[11.5px]">
              <thead className="bg-slate-50 sticky top-0">
                <tr className="text-slate-600 text-left">
                  <th className="px-2.5 py-2">Thời điểm</th>
                  <th className="px-2.5 py-2">Tác vụ</th>
                  <th className="px-2.5 py-2">Trạng thái</th>
                  <th className="px-2.5 py-2">Tiến độ</th>
                  <th className="px-2.5 py-2">Thời gian</th>
                  <th className="px-2.5 py-2">Mã</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {jobs.map((j) => (
                  <tr key={j.id} className={`border-t border-slate-100 ${open === j.id ? 'bg-emerald-50' : ''}`}>
                    <td className="px-2.5 py-1.5 whitespace-nowrap">{formatTime(j.created_at)}</td>
                    <td className="px-2.5 py-1.5">{j.type_label}</td>
                    <td className="px-2.5 py-1.5">
                      <StatusBadge status={j.status} />
                    </td>
                    <td className="px-2.5 py-1.5 text-slate-500 max-w-[260px] truncate" title={j.error || j.message}>
                      {j.status === 'failed' ? j.error : `${j.progress}% ${j.message || ''}`}
                    </td>
                    <td className="px-2.5 py-1.5">{j.duration_s ? `${j.duration_s} s` : ''}</td>
                    <td className="px-2.5 py-1.5 font-mono text-[10.5px] text-slate-500">{j.id}</td>
                    <td className="px-2.5 py-1.5 whitespace-nowrap">
                      <button type="button" className="text-emerald-700 mr-3" onClick={() => setOpen(j.id)} title="Xem">
                        <Eye className="h-3.5 w-3.5" />
                      </button>
                      <button type="button" className="text-rose-500" onClick={() => remove(j.id)} title="Xoá">
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <JobPanel
        jobId={open}
        onClose={() => setOpen(null)}
        renderResult={(job) => (
          <div className="space-y-2">
            <details>
              <summary className="text-xs text-slate-600 cursor-pointer">Tham số đã dùng</summary>
              <pre className="text-[10.5px] bg-slate-50 rounded-lg p-2 overflow-auto">{JSON.stringify(job.params, null, 2)}</pre>
            </details>
            {Array.isArray(job.result?.by_period) && <DataTable rows={job.result!.by_period} />}
            {Array.isArray(job.result?.summary) && <DataTable rows={job.result!.summary} />}
            {Array.isArray(job.result?.loso) && <DataTable rows={job.result!.loso} />}
            {job.result?.tables?.MAE_CO && <DataTable rows={job.result.tables.MAE_CO} highlightMinRow />}
            {Array.isArray(job.result?.table) && <DataTable rows={job.result!.table} />}
          </div>
        )}
      />
    </div>
  );
};
