import React, { useEffect, useMemo, useState } from 'react';
import { FlaskConical, Play, Wand2 } from 'lucide-react';
import { processingService, apiError } from '../../../services/processingApi.ts';
import type { IJob, IMethodInfo } from '../../../types/processing.ts';
import { JobPanel } from './JobPanel.tsx';
import { StationPicker } from './StationPicker.tsx';
import { Button, Card, Checkbox, DataTable, Field, inputCls, Notice } from './ui.tsx';

const VARS = ['CO', 'NO2', 'O3', 'SO2'];
const GROUPS = ['Thống kê', 'Học máy', 'Học sâu', 'Đề xuất'];

const MethodChecklist: React.FC<{
  methods: IMethodInfo[];
  selected: string[];
  onChange: (s: string[]) => void;
}> = ({ methods, selected, onChange }) => (
  <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
    {GROUPS.map((g) => (
      <div key={g} className="rounded-xl border border-slate-200 p-3">
        <div className="text-[10.5px] font-bold uppercase tracking-wide text-slate-500 mb-1.5">{g}</div>
        <div className="flex flex-col gap-1">
          {methods
            .filter((m) => m.group === g)
            .map((m) => (
              <Checkbox
                key={m.id}
                label={m.label}
                disabled={!m.available}
                title={m.available ? '' : `Thiếu thư viện: ${(m.missing || []).join(', ')}`}
                checked={selected.includes(m.id)}
                onChange={(v) => onChange(v ? [...selected, m.id] : selected.filter((x) => x !== m.id))}
              />
            ))}
        </div>
      </div>
    ))}
  </div>
);

const BenchmarkResult: React.FC<{ job: IJob }> = ({ job }) => {
  const [metric, setMetric] = useState<'MAE_CO' | 'RMSE_CO' | 'NMAE'>('MAE_CO');
  const tables = job.result?.tables || {};
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-xs text-slate-600">
          Bộ dữ liệu: <b>{(job.result?.datasets || []).join(', ')}</b>
        </span>
        {job.result?.best_method_MAE_CO && (
          <span className="text-xs px-2 py-0.5 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-800">
            Tốt nhất (MAE CO trung bình): <b>{job.result.best_method_MAE_CO}</b>
          </span>
        )}
        <div className="ml-auto flex gap-1">
          {(['MAE_CO', 'RMSE_CO', 'NMAE'] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => setMetric(m)}
              className={`px-2.5 py-1 rounded-lg text-[11px] font-semibold border ${
                metric === m ? 'bg-slate-900 text-white border-slate-900' : 'bg-white text-slate-600 border-slate-200'
              }`}
            >
              {m}
            </button>
          ))}
        </div>
      </div>
      <DataTable rows={tables[metric] || []} highlightMinRow />
      <p className="text-[11px] text-slate-500">
        {metric === 'NMAE' ? 'NMAE: không thứ nguyên (MAE chia độ lệch chuẩn, trung bình các biến).' : 'Đơn vị µg/m³, chỉ tính tại vị trí bị che nhân tạo có quan trắc thật.'}{' '}
        Dòng "Hạng trung bình": thấp hơn là tốt hơn. Ô in đậm: phương pháp tốt nhất của kịch bản.
      </p>
    </div>
  );
};

const RunResult: React.FC<{ job: IJob }> = ({ job }) => (
  <div className="space-y-3">
    <DataTable rows={job.result?.summary || []} />
    {(job.result?.models_trained?.length || 0) > 0 && (
      <Notice>Đã huấn luyện và lưu mô hình: {job.result!.models_trained.join(', ')}</Notice>
    )}
    {(job.result?.models_used?.length || 0) > 0 && (
      <Notice>Đã dùng mô hình huấn luyện sẵn: {job.result!.models_used.join(', ')}</Notice>
    )}
    <Notice tone="info">
      Có thể dùng ngay dữ liệu đã khôi phục cho bước CO → CO2: chọn nguồn “Dữ liệu đã khôi phục – tác vụ {job.id}”.
    </Notice>
  </div>
);

export const ImputationTab: React.FC = () => {
  const [methods, setMethods] = useState<IMethodInfo[]>([]);
  const [scenarioList, setScenarioList] = useState<string[]>([]);
  const [source, setSource] = useState('db');
  const [stations, setStations] = useState<string[]>([]);
  const [start, setStart] = useState('2025-01-01 01:00');
  const [end, setEnd] = useState('2026-05-24 21:00');
  const [mode, setMode] = useState<'multi' | 'co5'>('multi');
  const [vars, setVars] = useState<string[]>(VARS);
  const [benchMethods, setBenchMethods] = useState<string[]>([]);
  const [scenarios, setScenarios] = useState<string[]>([]);
  const [epochs, setEpochs] = useState(60);
  const [seeds, setSeeds] = useState('0 1 2');
  const [retrain, setRetrain] = useState(false);
  const [runMethod, setRunMethod] = useState('Meta-Ensemble+SAITS');
  const [maxGap, setMaxGap] = useState(72);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [jobId, setJobId] = useState<string | null>(null);
  const [jobKind, setJobKind] = useState<'bench' | 'run'>('bench');

  useEffect(() => {
    processingService
      .getMethods()
      .then((m) => {
        setMethods(m.imputation);
        setScenarioList(m.scenarios);
        setScenarios(m.scenarios);
        setBenchMethods(m.imputation.filter((x) => x.available).map((x) => x.id));
      })
      .catch((e) => setError(apiError(e)));
  }, []);

  const hasDL = useMemo(
    () => (jobKind === 'bench' ? benchMethods : [runMethod]).some((m) => ['BRITS', 'SAITS', 'Meta-Ensemble+SAITS'].includes(m)),
    [benchMethods, runMethod, jobKind]
  );

  const common = () => ({
    source,
    stations,
    start: start || undefined,
    end: end || undefined,
    mode,
    variables: vars,
    epochs,
    device: 'cpu',
  });

  const submit = async (kind: 'bench' | 'run') => {
    setError('');
    if (stations.length === 0) return setError('Hãy chọn ít nhất 1 trạm');
    setBusy(true);
    try {
      const job =
        kind === 'bench'
          ? await processingService.submitJob('imputation_benchmark', {
              ...common(),
              methods: benchMethods,
              scenarios,
              seeds: seeds
                .split(/[ ,;]+/)
                .filter(Boolean)
                .map(Number),
              retrain,
            })
          : await processingService.submitJob('imputation_run', {
              ...common(),
              method: runMethod,
              seed: Number(seeds.split(/[ ,;]+/)[0] || 0),
              retrain,
              max_gap_hours: maxGap,
            });
      setJobKind(kind);
      setJobId(job.id);
    } catch (e) {
      setError(apiError(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <Card
        title="1. Dữ liệu trạm"
        subtitle="Chọn nguồn và các trạm cần xử lý. Báo cáo dùng 5 trạm có chuỗi CO dài nhất, giai đoạn 01/2025 – 05/2026."
      >
        <div className="space-y-4">
          <StationPicker source={source} onSource={setSource} selected={stations} onSelected={setStations} />
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <Field label="Từ thời điểm">
              <input className={inputCls} value={start} onChange={(e) => setStart(e.target.value)} placeholder="YYYY-MM-DD HH:MM" />
            </Field>
            <Field label="Đến thời điểm">
              <input className={inputCls} value={end} onChange={(e) => setEnd(e.target.value)} />
            </Field>
            <Field label="Cách tổ chức dữ liệu" hint="multi: mỗi trạm 1 bộ, khai thác tương quan giữa các chất. co5: CO ở nhiều trạm.">
              <select className={inputCls} value={mode} onChange={(e) => setMode(e.target.value as 'multi' | 'co5')}>
                <option value="multi">Theo trạm – nhiều chất (multi)</option>
                <option value="co5">CO tại nhiều trạm (co5)</option>
              </select>
            </Field>
            <Field label="Biến (chế độ multi)">
              <div className="flex flex-wrap gap-3 pt-1">
                {VARS.map((v) => (
                  <Checkbox
                    key={v}
                    label={v}
                    disabled={mode === 'co5'}
                    checked={vars.includes(v)}
                    onChange={(c) => setVars(c ? [...vars, v] : vars.filter((x) => x !== v))}
                  />
                ))}
              </div>
            </Field>
          </div>
        </div>
      </Card>

      <Card
        title="2. Đánh giá các phương pháp khôi phục dữ liệu thiếu"
        subtitle="Che nhân tạo trên dữ liệu thật (cùng mặt nạ cho mọi phương pháp), so sánh MAE/RMSE CO và NMAE – đúng quy trình trong báo cáo tổng kết."
        actions={
          <Button onClick={() => submit('bench')} loading={busy && jobKind === 'bench'}>
            <FlaskConical className="h-3.5 w-3.5" /> Chạy đánh giá
          </Button>
        }
      >
        <div className="space-y-4">
          <MethodChecklist methods={methods} selected={benchMethods} onChange={setBenchMethods} />
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <Field label="Kịch bản thiếu dữ liệu" className="md:col-span-2">
              <div className="flex flex-wrap gap-3 pt-1">
                {scenarioList.map((s) => (
                  <Checkbox
                    key={s}
                    label={s}
                    checked={scenarios.includes(s)}
                    onChange={(c) => setScenarios(c ? [...scenarios, s] : scenarios.filter((x) => x !== s))}
                  />
                ))}
              </div>
            </Field>
            <Field label="Số epoch (học sâu)" hint="Báo cáo: 60. Chạy thử: 3–5.">
              <input type="number" min={1} className={inputCls} value={epochs} onChange={(e) => setEpochs(Number(e.target.value))} />
            </Field>
            <Field label="Seed (học sâu)" hint="Báo cáo: 0 1 2 (trung bình 3 lần).">
              <input className={inputCls} value={seeds} onChange={(e) => setSeeds(e.target.value)} />
            </Field>
          </div>
          <Checkbox
            label="Tính lại từ đầu (bỏ qua dự đoán đã lưu trong bộ nhớ đệm)"
            checked={retrain}
            onChange={setRetrain}
          />
        </div>
      </Card>

      <Card
        title="3. Khôi phục dữ liệu thiếu thực tế"
        subtitle="Điền các khoảng thiếu thật trong chuỗi quan trắc bằng phương pháp được chọn. Mô hình học sâu được lưu lại và dùng lại ở lần sau (pretrained)."
        actions={
          <Button onClick={() => submit('run')} loading={busy && jobKind === 'run'}>
            <Wand2 className="h-3.5 w-3.5" /> Khôi phục dữ liệu
          </Button>
        }
      >
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <Field label="Phương pháp">
            <select className={inputCls} value={runMethod} onChange={(e) => setRunMethod(e.target.value)}>
              {GROUPS.map((g) => (
                <optgroup key={g} label={g}>
                  {methods
                    .filter((m) => m.group === g)
                    .map((m) => (
                      <option key={m.id} value={m.id} disabled={!m.available}>
                        {m.label}
                      </option>
                    ))}
                </optgroup>
              ))}
            </select>
          </Field>
          <Field
            label="Không điền khoảng thiếu dài hơn (giờ)"
            hint="Khoảng thiếu quá dài (vd. trạm hỏng nhiều tuần) giữ nguyên trống để tránh tạo dữ liệu thiếu căn cứ. 0 = điền tất cả."
          >
            <input type="number" min={0} className={inputCls} value={maxGap} onChange={(e) => setMaxGap(Number(e.target.value))} />
          </Field>
          <div className="text-[11px] text-slate-500 pt-5 leading-relaxed">
            Dùng chung số epoch, seed đầu tiên và lựa chọn “Tính lại từ đầu” ở mục 2 (bật = huấn luyện lại mô hình học sâu).
          </div>
        </div>
      </Card>

      {hasDL && (
        <Notice tone="warn">
          Mô hình học sâu (BRITS/SAITS) chạy trên CPU: với 5 trạm × 7 kịch bản × 3 seed × 60 epoch có thể mất vài giờ. Nên chạy
          thử với 1–2 trạm, 3 epoch trước. Kết quả dự đoán được lưu đệm nên chạy lại không phải tính lại.
        </Notice>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      <JobPanel
        jobId={jobId}
        onClose={() => setJobId(null)}
        renderResult={(job) => (job.type === 'imputation_benchmark' ? <BenchmarkResult job={job} /> : <RunResult job={job} />)}
      />
      {!jobId && (
        <p className="text-[11px] text-slate-400 flex items-center gap-1">
          <Play className="h-3 w-3" /> Kết quả tác vụ sẽ hiện ở đây; các tác vụ cũ xem ở tab “Tác vụ & kết quả”.
        </p>
      )}
    </div>
  );
};
