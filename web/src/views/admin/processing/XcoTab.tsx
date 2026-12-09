import React, { useCallback, useEffect, useState } from 'react';
import { GraduationCap, Satellite } from 'lucide-react';
import { processingService, apiError } from '../../../services/processingApi.ts';
import type { IJob, IMethodInfo, IModelMeta, RegionSpec } from '../../../types/processing.ts';
import { GeoMap } from './GeoMap.tsx';
import { JobPanel } from './JobPanel.tsx';
import { RegionPicker } from './RegionPicker.tsx';
import { Button, Card, Checkbox, DataTable, Field, inputCls, Notice } from './ui.tsx';

import { SOUNDING_SOURCES } from '../../../config/sources.ts';

// Nhãn nguồn khớp `analysis.datasources.SAT_NAMES`; "GOSAT" chung chỉ có trong CSV tải lên
const SATS = [...SOUNDING_SOURCES.map((s) => s.label), 'GOSAT'];

const XcoResult: React.FC<{ job: IJob }> = ({ job }) => {
  const [pts, setPts] = useState<any>(null);
  const [ky, setKy] = useState<string>('');
  useEffect(() => {
    if (job.type !== 'xco2_to_co2') return;
    processingService
      .getJobJson(job.id, 'CO2_tu_XCO2.geojson')
      .then((g) => {
        setPts(g);
        const first = g?.features?.[0]?.properties?.ky;
        if (first) setKy(String(first));
      })
      .catch(() => setPts(null));
  }, [job]);

  if (job.type === 'xco2_model_train') {
    const rows = job.result?.table || [];
    const cvs: string[] = Array.from(new Set(rows.map((r: any) => r['Kiểm định'])));
    const models: string[] = Array.from(new Set(rows.map((r: any) => r['Mô hình'])));
    const pivot = models.map((m) => {
      const o: Record<string, any> = { 'Mô hình': m === 'DUMMY' ? 'Đối chứng (trung bình)' : m };
      cvs.forEach((c) => (o[c] = rows.find((r: any) => r['Mô hình'] === m && r['Kiểm định'] === c)?.R2));
      return o;
    });
    return (
      <div className="space-y-3">
        <p className="text-xs text-slate-600">
          R² kiểm định – {job.result?.n_pairs} cặp điểm đo – XCO2; xu thế {Number(job.result?.trend_slope).toFixed(3)} ppm/năm.
        </p>
        <DataTable rows={pivot} />
        <Notice tone="info">{job.result?.note}</Notice>
        <p className="text-[11px] text-slate-500">Mô hình đã lưu: {(job.result?.models || []).join(', ')}</p>
      </div>
    );
  }
  const periods: string[] = Array.from(new Set((pts?.features || []).map((f: any) => String(f.properties.ky)))).sort() as string[];
  const shown = pts ? { ...pts, features: pts.features.filter((f: any) => !ky || String(f.properties.ky) === ky) } : null;
  return (
    <div className="space-y-3">
      <Notice>
        Mô hình {job.result?.method} ({job.result?.model_id}) · {job.result?.n_soundings} quan trắc XCO2 → {job.result?.n_points} điểm.
        {job.result?.share_out_of_train_range > 0.2 &&
          ` ${(job.result!.share_out_of_train_range * 100).toFixed(0)}% quan trắc nằm ngoài khoảng XCO2 lúc huấn luyện – kết quả dựa trên đầu ra bị chặn của mô hình.`}
      </Notice>
      <DataTable rows={job.result?.by_period || []} />
      {shown && (
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-[11px] text-slate-600">
            Kỳ hiển thị:
            <select className={`${inputCls} w-auto`} value={ky} onChange={(e) => setKy(e.target.value)}>
              {periods.map((p) => (
                <option key={p}>{p}</option>
              ))}
            </select>
          </div>
          <GeoMap points={shown} valueField="co2_from_xco2" height={320} />
        </div>
      )}
    </div>
  );
};

export const XcoTab: React.FC = () => {
  const [methods, setMethods] = useState<IMethodInfo[]>([]);
  const [models, setModels] = useState<IModelMeta[]>([]);
  // huấn luyện
  const [trainRegion, setTrainRegion] = useState<RegionSpec>(null);
  const [trainMethods, setTrainMethods] = useState<string[]>(['RF', 'ResMLP', 'FT']);
  const [features, setFeatures] = useState('xco2');
  const [quick, setQuick] = useState(false);
  // áp dụng
  const [region, setRegion] = useState<RegionSpec>(null);
  const [sats, setSats] = useState<string[]>(SATS);
  const [origin, setOrigin] = useState('csv');
  const [goodOnly, setGoodOnly] = useState(false);
  const [period, setPeriod] = useState('quarter');
  const [periods, setPeriods] = useState('Q3-2025, Q4-2025, Q1-2026, Q2-2026');
  const [xStart, setXStart] = useState('');
  const [xEnd, setXEnd] = useState('');
  const [grid, setGrid] = useState(0.05);
  const [modelId, setModelId] = useState('');
  const [method, setMethod] = useState('RF');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [jobId, setJobId] = useState<string | null>(null);

  const loadModels = useCallback(() => {
    processingService
      .listModels('xco2_co2')
      .then(setModels)
      .catch(() => setModels([]));
  }, []);
  useEffect(() => {
    processingService
      .getMethods()
      .then((m) => setMethods(m.xco2))
      .catch(() => undefined);
    loadModels();
  }, [loadModels]);

  const xcoCommon = () => ({
    sources: sats,
    origin,
    good_quality_only: goodOnly,
    xco2_start: xStart || undefined,
    xco2_end: xEnd || undefined,
  });

  const submit = async (type: 'xco2_model_train' | 'xco2_to_co2') => {
    setError('');
    setBusy(true);
    try {
      const params =
        type === 'xco2_model_train'
          ? { ...xcoCommon(), region: trainRegion, methods: trainMethods, features, quick }
          : {
              ...xcoCommon(),
              region,
              period,
              periods: periods
                .split(/[,;]+/)
                .map((s) => s.trim())
                .filter(Boolean),
              grid_deg: grid,
              model_id: modelId || undefined,
              method,
              train_region: trainRegion,
            };
      const job = await processingService.submitJob(type, params);
      setJobId(job.id);
    } catch (e) {
      setError(apiError(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <Card title="Nguồn XCO2 vệ tinh" subtitle="Dùng chung cho huấn luyện và chuyển đổi.">
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <Field label="Vệ tinh">
            <div className="flex flex-wrap gap-3 pt-1">
              {SATS.map((s) => (
                <Checkbox key={s} label={s} checked={sats.includes(s)} onChange={(c) => setSats(c ? [...sats, s] : sats.filter((x) => x !== s))} />
              ))}
            </div>
          </Field>
          <Field label="Lấy dữ liệu từ" hint="CSV: inputs/xco2/*.csv. Parquet: kho OCO2/GOSAT2 đã ingest.">
            <select className={inputCls} value={origin} onChange={(e) => setOrigin(e.target.value)}>
              <option value="csv">File CSV đã nạp</option>
              <option value="parquet">Parquet Lake (OCO-2, GOSAT-2, ACOS GOSAT, OCO-3)</option>
              <option value="both">Cả hai</option>
            </select>
          </Field>
          <Field label="XCO2 từ ngày">
            <input className={inputCls} value={xStart} onChange={(e) => setXStart(e.target.value)} placeholder="(tất cả)" />
          </Field>
          <Field label="XCO2 đến ngày">
            <input className={inputCls} value={xEnd} onChange={(e) => setXEnd(e.target.value)} placeholder="(tất cả)" />
          </Field>
        </div>
        <div className="mt-3">
          <Checkbox
            label="Chỉ dùng quan trắc chất lượng tốt (quality_flag = 0) – báo cáo dùng toàn bộ"
            checked={goodOnly}
            onChange={setGoodOnly}
          />
        </div>
      </Card>

      <Card
        title="1. Huấn luyện mô hình XCO2 → CO2"
        subtitle="Hiệu chỉnh độ lệch giữa vệ tinh (so với OCO-2), xu thế tăng nền, ghép cặp với điểm đo máy cầm tay; kiểm định ngẫu nhiên, theo nhóm quan trắc vệ tinh, theo cụm không gian và theo đợt đo."
        actions={
          <Button onClick={() => submit('xco2_model_train')} loading={busy}>
            <GraduationCap className="h-3.5 w-3.5" /> Huấn luyện
          </Button>
        }
      >
        <div className="space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <Field label="Mô hình">
              <div className="flex flex-col gap-1 pt-1">
                {methods.map((m) => (
                  <Checkbox
                    key={m.id}
                    label={`${m.label} – ${m.group}`}
                    disabled={!m.available}
                    checked={trainMethods.includes(m.id)}
                    onChange={(c) => setTrainMethods(c ? [...trainMethods, m.id] : trainMethods.filter((x) => x !== m.id))}
                  />
                ))}
              </div>
            </Field>
            <Field label="Biến đầu vào" hint="Báo cáo: chỉ XCO2. Thêm khí tượng không cải thiện kết quả.">
              <select className={inputCls} value={features} onChange={(e) => setFeatures(e.target.value)}>
                <option value="xco2">Chỉ XCO2</option>
                <option value="xco2_met">XCO2 + T, RH, WS + giờ đo</option>
              </select>
            </Field>
            <div className="pt-5">
              <Checkbox label="Chạy nhanh (2 seed, ít epoch) – để thử" checked={quick} onChange={setQuick} />
            </div>
          </div>
          <RegionPicker value={trainRegion} onChange={setTrainRegion} label="Vùng ghép cặp (vùng nghiên cứu)" mapHeight={220} />
          {models.length > 0 && (
            <DataTable
              rows={models.map((m) => ({
                'Mã mô hình': m.id,
                'Mô hình': m.method,
                'Biến': m.feature_set,
                n: m.n_train,
                'R2 ngẫu nhiên': m.metrics?.['Ngẫu nhiên 10 phần']?.R2,
                'R2 cụm không gian': Object.entries(m.metrics || {}).find(([k]) => k.startsWith('Theo cụm'))?.[1]?.R2,
                'Khoảng XCO2 huấn luyện': (m.xco2_train_range || []).map((v: number) => v.toFixed(1)).join(' – '),
                'Thời điểm': m.created_at?.slice(0, 19).replace('T', ' '),
              }))}
              maxHeight={220}
            />
          )}
        </div>
      </Card>

      <Card
        title="2. Chuyển đổi XCO2 → CO2 cho vùng nghiên cứu / khu vực bất kỳ"
        subtitle="Áp dụng mô hình cho các quan trắc XCO2 trong vùng, đưa về giữa kỳ theo xu thế tăng nền và gộp theo lưới."
        actions={
          <Button onClick={() => submit('xco2_to_co2')} loading={busy}>
            <Satellite className="h-3.5 w-3.5" /> Chuyển đổi
          </Button>
        }
      >
        <div className="space-y-3">
          <RegionPicker value={region} onChange={setRegion} label="Vùng chuyển đổi" />
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
            <Field label="Mô hình đã huấn luyện" hint="Để trống = mô hình mới nhất của phương pháp bên cạnh">
              <select className={inputCls} value={modelId} onChange={(e) => setModelId(e.target.value)}>
                <option value="">(theo phương pháp)</option>
                {models.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.id}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Phương pháp">
              <select className={inputCls} value={method} onChange={(e) => setMethod(e.target.value)} disabled={!!modelId}>
                {methods.map((m) => (
                  <option key={m.id} value={m.id} disabled={!m.available}>
                    {m.label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Kỳ">
              <select className={inputCls} value={period} onChange={(e) => setPeriod(e.target.value)}>
                <option value="quarter">Quý</option>
                <option value="month">Tháng</option>
                <option value="year">Năm</option>
              </select>
            </Field>
            <Field label="Chỉ các kỳ" hint="VD: Q3-2025, Q4-2025 hoặc 2025-07. Trống = tất cả">
              <input className={inputCls} value={periods} onChange={(e) => setPeriods(e.target.value)} />
            </Field>
            <Field label="Gộp lưới (độ)" hint="0,05° ≈ 5,5 km (báo cáo). 0 = giữ từng quan trắc">
              <input type="number" step={0.01} min={0} className={inputCls} value={grid} onChange={(e) => setGrid(Number(e.target.value))} />
            </Field>
          </div>
        </div>
      </Card>
      {error && <Notice tone="error">{error}</Notice>}
      <JobPanel jobId={jobId} onClose={() => setJobId(null)} onFinished={loadModels} renderResult={(job) => <XcoResult job={job} />} />
    </div>
  );
};
