import React, { useEffect, useState } from 'react';
import { Map as MapIcon } from 'lucide-react';
import { processingService, apiError, downloadJobFile } from '../../../services/processingApi.ts';
import type { IJob, RegionSpec } from '../../../types/processing.ts';
import { JobPanel } from './JobPanel.tsx';
import { RegionPicker } from './RegionPicker.tsx';
import { Button, Card, Checkbox, DataTable, Field, inputCls, Notice, formatTime } from './ui.tsx';

const MapResult: React.FC<{ job: IJob }> = ({ job }) => (
  <div className="space-y-3">
    <DataTable
      rows={(job.result?.maps || []).map((m: any) => {
        const { file, png: _png, ...rest } = m;
        return { ...rest, GeoTIFF: file };
      })}
    />
    {job.result?.loso && (
      <div className="space-y-1">
        <h4 className="text-[11px] font-bold text-slate-600 uppercase tracking-wide">
          Kiểm định giữ riêng từng trạm (LOSO, IDW)
        </h4>
        <DataTable rows={job.result.loso} />
        <p className="text-[11px] text-slate-500">
          Giá trị âm ở cột “Thay đổi” nghĩa là thêm lớp XCO2 làm giảm sai số tại trạm so với chỉ dùng trạm.
        </p>
      </div>
    )}
    <p className="text-[11px] text-slate-500">
      GeoTIFF (EPSG:4326) tải ở danh sách file bên dưới; có thể xuất bản lên GeoNode như các lớp raster khác. Ví dụ:{' '}
      {(job.result?.maps || []).slice(0, 1).map((m: any) => (
        <button
          key={m.file}
          type="button"
          className="text-emerald-700 underline"
          onClick={() => downloadJobFile(job.id, m.file).catch((e) => window.alert(apiError(e)))}
        >
          {m.file}
        </button>
      ))}
    </p>
  </div>
);

export const MapTab: React.FC = () => {
  const [coJobs, setCoJobs] = useState<IJob[]>([]);
  const [xJobs, setXJobs] = useState<IJob[]>([]);
  const [stationJob, setStationJob] = useState('');
  const [xcoJob, setXcoJob] = useState('');
  const [ground, setGround] = useState(false);
  const [region, setRegion] = useState<RegionSpec>(null);
  const [method, setMethod] = useState('idw');
  const [grid, setGrid] = useState(0.01);
  const [mode, setMode] = useState('anom');
  const [weight, setWeight] = useState(1);
  const [power, setPower] = useState(2);
  const [loso, setLoso] = useState(true);
  const [periods, setPeriods] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [jobId, setJobId] = useState<string | null>(null);

  useEffect(() => {
    processingService.listJobs('co_to_co2').then((j) => {
      const ok = j.filter((x) => x.status === 'completed');
      setCoJobs(ok);
      if (ok[0]) setStationJob(ok[0].id);
    });
    processingService.listJobs('xco2_to_co2').then((j) => setXJobs(j.filter((x) => x.status === 'completed')));
  }, []);

  const label = (j: IJob) =>
    `${formatTime(j.created_at)} · ${j.result?.period || ''} · ${
      j.type === 'co_to_co2' ? `${j.result?.n_stations} trạm` : `${j.result?.method}, ${j.result?.n_points} điểm`
    } (${j.id})`;

  const submit = async () => {
    setError('');
    setBusy(true);
    try {
      const job = await processingService.submitJob('co2_map', {
        station_job: stationJob || undefined,
        xco2_job: xcoJob || undefined,
        include_ground: ground,
        region,
        method,
        grid_deg: grid,
        xco2_mode: mode,
        xco2_weight: weight,
        idw_power: power,
        loso,
        periods: periods
          .split(/[,;]+/)
          .map((s) => s.trim())
          .filter(Boolean),
      });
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
        title="Nội suy bản đồ CO2 mặt đất"
        subtitle="Kết hợp lớp CO2 tại trạm (từ CO), lớp CO2 từ XCO2 và điểm đo thực địa; nội suy IDW/Kriging theo kỳ, cắt theo vùng, xuất GeoTIFF + PNG."
        actions={
          <Button onClick={submit} loading={busy}>
            <MapIcon className="h-3.5 w-3.5" /> Thành lập bản đồ
          </Button>
        }
      >
        <div className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <Field label="Lớp CO2 tại trạm (tác vụ CO → CO2)">
              <select className={inputCls} value={stationJob} onChange={(e) => setStationJob(e.target.value)}>
                <option value="">(không dùng)</option>
                {coJobs.map((j) => (
                  <option key={j.id} value={j.id}>
                    {label(j)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Lớp CO2 từ XCO2 (tác vụ XCO2 → CO2)">
              <select className={inputCls} value={xcoJob} onChange={(e) => setXcoJob(e.target.value)}>
                <option value="">(không dùng)</option>
                {xJobs.map((j) => (
                  <option key={j.id} value={j.id}>
                    {label(j)}
                  </option>
                ))}
              </select>
            </Field>
            <div className="pt-5">
              <Checkbox label="Thêm điểm đo CO2 bằng máy cầm tay (theo kỳ đo)" checked={ground} onChange={setGround} />
            </div>
          </div>
          {coJobs.length === 0 && xJobs.length === 0 && (
            <Notice tone="warn">Chưa có kết quả CO → CO2 hoặc XCO2 → CO2. Hãy chạy các bước đó trước.</Notice>
          )}
          <RegionPicker value={region} onChange={setRegion} label="Vùng thành lập bản đồ" />
          <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
            <Field label="Phương pháp">
              <select className={inputCls} value={method} onChange={(e) => setMethod(e.target.value)}>
                <option value="idw">IDW</option>
                <option value="kriging">Kriging (Ordinary, exponential)</option>
                <option value="both">Cả hai</option>
              </select>
            </Field>
            <Field label="Ô lưới (độ)" hint="0,01° ≈ 1,1 km">
              <input type="number" step={0.001} min={0.001} className={inputCls} value={grid} onChange={(e) => setGrid(Number(e.target.value))} />
            </Field>
            <Field label="Cách dùng lớp XCO2" hint="anom = hiệu chỉnh mức nền theo trạm (công thức 6)">
              <select className={inputCls} value={mode} onChange={(e) => setMode(e.target.value)} disabled={!xcoJob}>
                <option value="raw">Giữ nguyên (raw)</option>
                <option value="anom">Hiệu chỉnh mức nền (anom)</option>
                <option value="anom_far">Hiệu chỉnh, chỉ vùng cách trạm &gt; 20 km</option>
              </select>
            </Field>
            <Field label="Trọng số lớp XCO2">
              <input type="number" step={0.1} min={0} className={inputCls} value={weight} onChange={(e) => setWeight(Number(e.target.value))} />
            </Field>
            <Field label="Số mũ IDW">
              <input type="number" step={0.5} min={1} className={inputCls} value={power} onChange={(e) => setPower(Number(e.target.value))} />
            </Field>
            <Field label="Chỉ các kỳ" hint="Trống = tất cả">
              <input className={inputCls} value={periods} onChange={(e) => setPeriods(e.target.value)} placeholder="Q3-2025, Q4-2025" />
            </Field>
          </div>
          <Checkbox label="Kiểm định giữ riêng từng trạm (LOSO)" checked={loso} onChange={setLoso} />
        </div>
      </Card>
      {error && <Notice tone="error">{error}</Notice>}
      <JobPanel jobId={jobId} onClose={() => setJobId(null)} renderResult={(job) => <MapResult job={job} />} />
    </div>
  );
};
