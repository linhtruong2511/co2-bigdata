import React, { useCallback, useEffect, useState } from 'react';
import { ArrowRightLeft, GraduationCap } from 'lucide-react';
import { processingService, apiError } from '../../../services/processingApi.ts';
import type { IJob, IModelMeta, RegionSpec } from '../../../types/processing.ts';
import { GeoMap } from './GeoMap.tsx';
import { JobPanel } from './JobPanel.tsx';
import { RegionPicker } from './RegionPicker.tsx';
import { StationPicker } from './StationPicker.tsx';
import { Button, Card, Checkbox, DataTable, Field, inputCls, Notice } from './ui.tsx';

const CoResult: React.FC<{ job: IJob }> = ({ job }) => {
  const [pts, setPts] = useState<any>(null);
  useEffect(() => {
    if (job.type !== 'co_to_co2') return;
    processingService
      .getJobJson(job.id, 'CO2_tram_theo_ky.geojson')
      .then(setPts)
      .catch(() => setPts(null));
  }, [job]);
  if (job.type === 'co_model_train') {
    return (
      <div className="space-y-3">
        <Notice>
          Mô hình đã lưu: <b>{job.result?.model_id}</b> — {job.result?.formula}
        </Notice>
        <DataTable rows={job.result?.table || []} />
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <Notice>
        Mô hình {job.result?.model_id}: {job.result?.formula}. {job.result?.n_stations} trạm, {job.result?.n_hours} giờ CO hợp lệ.
        {job.result?.share_out_of_range > 0.05 &&
          ` ${(job.result!.share_out_of_range * 100).toFixed(1)}% giờ có CO vượt miền hiệu chuẩn (CO2 bị chặn).`}
      </Notice>
      <DataTable rows={job.result?.by_period || []} />
      {pts && (
        <div>
          <p className="text-[11px] text-slate-500 mb-1">CO2 trung bình theo trạm (tất cả các kỳ, màu theo CO2_tb)</p>
          <GeoMap points={pts} valueField="CO2_tb" height={300} />
        </div>
      )}
    </div>
  );
};

export const CoTab: React.FC = () => {
  const [models, setModels] = useState<IModelMeta[]>([]);
  const [form, setForm] = useState<'loglin' | 'linear'>('loglin');
  const [dropSat, setDropSat] = useState(true);
  const [source, setSource] = useState('db');
  const [stations, setStations] = useState<string[]>([]);
  const [region, setRegion] = useState<RegionSpec>(null);
  const [start, setStart] = useState('2025-07-01');
  const [end, setEnd] = useState('2026-06-30 23:00');
  const [period, setPeriod] = useState('quarter');
  const [modelId, setModelId] = useState('');
  const [unit, setUnit] = useState('ugm3');
  const [factor, setFactor] = useState(1145);
  const [qc, setQc] = useState(true);
  const [exclude, setExclude] = useState('BN_UBQV_KHI027');
  const [hourly, setHourly] = useState(false);
  const [minHours, setMinHours] = useState(1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [jobId, setJobId] = useState<string | null>(null);

  const loadModels = useCallback(() => {
    processingService
      .listModels('co_co2')
      .then(setModels)
      .catch(() => setModels([]));
  }, []);
  useEffect(loadModels, [loadModels]);

  const submit = async (type: 'co_model_train' | 'co_to_co2') => {
    setError('');
    setBusy(true);
    try {
      const params =
        type === 'co_model_train'
          ? { form, drop_saturated: dropSat }
          : {
              source,
              stations: stations.length ? stations : undefined,
              region,
              start: start || undefined,
              end: end || undefined,
              period,
              model_id: modelId || undefined,
              co_unit: unit,
              ugm3_per_ppm: factor,
              qc,
              exclude_stations: exclude
                .split(/[ ,;]+/)
                .map((s) => s.trim())
                .filter(Boolean),
              export_hourly: hourly,
              min_hours: minHours,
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
      <Card
        title="1. Mô hình CO → CO2"
        subtitle="Học từ dữ liệu đo đồng thời CO và CO2 bằng máy cầm tay (đã loại bản ghi bão hoà ≥ 2400 ppm). Báo cáo dùng dạng log-tuyến tính."
        actions={
          <Button onClick={() => submit('co_model_train')} loading={busy}>
            <GraduationCap className="h-3.5 w-3.5" /> Huấn luyện
          </Button>
        }
      >
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 items-end">
          <Field label="Dạng mô hình">
            <select className={inputCls} value={form} onChange={(e) => setForm(e.target.value as 'loglin' | 'linear')}>
              <option value="loglin">Log-tuyến tính: ln(CO2) = a·CO + b</option>
              <option value="linear">Tuyến tính: CO2 = a·CO + b</option>
            </select>
          </Field>
          <Checkbox label="Loại bản ghi bão hoà thiết bị" checked={dropSat} onChange={setDropSat} />
        </div>
        {models.length > 0 && (
          <div className="mt-4">
            <DataTable
              rows={models.map((m) => ({
                'Mã mô hình': m.id,
                'Công thức': m.formula,
                n: m.n_train,
                'R2 kiểm định': m.metrics?.['R2 kiểm định 10 phần'],
                'RMSE (ppm)': m.metrics?.['RMSE (ppm)'],
                'Thời điểm': m.created_at?.slice(0, 19).replace('T', ' '),
              }))}
              maxHeight={200}
            />
          </div>
        )}
      </Card>

      <Card
        title="2. Chuyển đổi CO tại trạm → CO2"
        subtitle="Kiểm soát chất lượng CO (sửa mg/m³, cảm biến treo, ngưỡng giờ, tháng lệch mạnh, P99.5), quy đổi µg/m³ → ppm, áp dụng mô hình và tổng hợp theo trạm × kỳ."
        actions={
          <Button onClick={() => submit('co_to_co2')} loading={busy}>
            <ArrowRightLeft className="h-3.5 w-3.5" /> Chuyển đổi
          </Button>
        }
      >
        <div className="space-y-4">
          <StationPicker source={source} onSource={setSource} selected={stations} onSelected={setStations} includeJobs optional />
          <RegionPicker value={region} onChange={setRegion} label="Vùng lọc trạm" mapHeight={240} />
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <Field label="Từ ngày">
              <input className={inputCls} value={start} onChange={(e) => setStart(e.target.value)} />
            </Field>
            <Field label="Đến ngày">
              <input className={inputCls} value={end} onChange={(e) => setEnd(e.target.value)} />
            </Field>
            <Field label="Tổng hợp theo kỳ">
              <select className={inputCls} value={period} onChange={(e) => setPeriod(e.target.value)}>
                <option value="quarter">Quý</option>
                <option value="month">Tháng</option>
                <option value="year">Năm</option>
                <option value="all">Toàn bộ giai đoạn</option>
              </select>
            </Field>
            <Field label="Mô hình" hint="Để trống = mô hình mới nhất (tự huấn luyện nếu chưa có).">
              <select className={inputCls} value={modelId} onChange={(e) => setModelId(e.target.value)}>
                <option value="">Mới nhất</option>
                {models.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.id}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Đơn vị CO tại trạm">
              <select className={inputCls} value={unit} onChange={(e) => setUnit(e.target.value)}>
                <option value="ugm3">µg/m³ (TEDP)</option>
                <option value="mgm3">mg/m³</option>
                <option value="ppm">ppm</option>
              </select>
            </Field>
            <Field label="Hệ số µg/m³ cho 1 ppm" hint="1145 ở 25 °C, 1 atm">
              <input type="number" className={inputCls} value={factor} onChange={(e) => setFactor(Number(e.target.value))} />
            </Field>
            <Field label="Loại hẳn trạm" hint="Cách nhau bởi dấu phẩy">
              <input className={inputCls} value={exclude} onChange={(e) => setExclude(e.target.value)} />
            </Field>
            <Field label="Số giờ tối thiểu / trạm-kỳ">
              <input type="number" min={1} className={inputCls} value={minHours} onChange={(e) => setMinHours(Number(e.target.value))} />
            </Field>
          </div>
          <div className="flex flex-wrap gap-5">
            <Checkbox label="Kiểm soát chất lượng CO (như báo cáo)" checked={qc} onChange={setQc} />
            <Checkbox label="Xuất thêm CO2 theo giờ" checked={hourly} onChange={setHourly} />
          </div>
        </div>
      </Card>
      {error && <Notice tone="error">{error}</Notice>}
      <JobPanel
        jobId={jobId}
        onClose={() => setJobId(null)}
        onFinished={loadModels}
        renderResult={(job) => <CoResult job={job} />}
      />
    </div>
  );
};
