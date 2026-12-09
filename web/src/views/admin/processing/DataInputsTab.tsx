import React, { useCallback, useEffect, useRef, useState } from 'react';
import { CheckCircle2, RefreshCw, Trash2, Upload, XCircle } from 'lucide-react';
import { processingService, apiError } from '../../../services/processingApi.ts';
import type { IProcessingOverview } from '../../../types/processing.ts';
import { Button, Card, Notice, formatBytes, formatTime } from './ui.tsx';

const KIND_HELP: Record<string, { accept: string; help: React.ReactNode }> = {
  stations: {
    accept: '.csv',
    help: (
      <>
        CSV quan trắc theo giờ định dạng TEDP: <code>stationCode, getTime, CO, NO2, O3, SO2…</code> (CO tính bằng µg/m³). Dữ
        liệu đã nạp vào CSDL ở mục “Quản lý Trạm mặt đất” cũng dùng được trực tiếp (nguồn “CSDL trạm”).
      </>
    ),
  },
  station_meta: {
    accept: '.csv',
    help: (
      <>
        Toạ độ trạm bổ sung khi CSDL thiếu: <code>stationCode, latitude, longtitude</code> (hoặc <code>longitude</code>), ví dụ{' '}
        <code>stations_metadata.csv</code>.
      </>
    ),
  },
  ground_mobile: {
    accept: '.csv',
    help: (
      <>
        CO2 đo bằng máy cầm tay: <code>STT, lon, lat, CO (ppm), co2 (ppm), T, RH, WS, Thời gian (22h40), Ngày tháng</code> hoặc
        cột <code>datetime</code>. Nhiều file sẽ được gộp.
      </>
    ),
  },
  xco2: {
    accept: '.csv',
    help: (
      <>
        XCO2 vệ tinh: <code>source (OCO-2 | GOSAT | GOSAT-2 | ACOS GOSAT | OCO-3), time, latitude, longitude, xco2, quality_flag</code>, ví dụ{' '}
        <code>xco2_merged.csv</code>. Nguồn đã ingest vào Parquet Lake (OCO-2, GOSAT-2, ACOS GOSAT, OCO-3) dùng được trực tiếp.
      </>
    ),
  },
  regions: {
    accept: '.shp,.shx,.dbf,.prj,.cpg,.geojson,.json,.zip',
    help: (
      <>
        Ranh giới vùng nghiên cứu: chọn đồng thời <code>.shp .shx .dbf .prj</code> (hoặc 1 file <code>.zip</code>, hoặc{' '}
        <code>.geojson</code>). Hệ VN-2000/UTM được tự chuyển sang WGS84.
      </>
    ),
  },
};

const InputCard: React.FC<{
  kind: string;
  label: string;
  files: { name: string; size: number; modified: string }[];
  extra?: React.ReactNode;
  onChanged: () => void;
}> = ({ kind, label, files, extra, onChanged }) => {
  const ref = useRef<HTMLInputElement | null>(null);
  const [pct, setPct] = useState<number | null>(null);
  const [err, setErr] = useState('');

  const upload = async (list: FileList | null) => {
    if (!list || list.length === 0) return;
    setErr('');
    setPct(0);
    try {
      await processingService.uploadInputs(kind, Array.from(list), setPct);
      onChanged();
    } catch (e) {
      setErr(apiError(e));
    } finally {
      setPct(null);
      if (ref.current) ref.current.value = '';
    }
  };

  const remove = async (name: string) => {
    if (!window.confirm(`Xoá file ${name}?`)) return;
    try {
      await processingService.deleteInput(kind, name);
      onChanged();
    } catch (e) {
      setErr(apiError(e));
    }
  };

  return (
    <Card
      title={label}
      subtitle={KIND_HELP[kind]?.help}
      actions={
        <>
          <input
            ref={ref}
            type="file"
            multiple
            accept={KIND_HELP[kind]?.accept}
            className="hidden"
            onChange={(e) => upload(e.target.files)}
          />
          <Button onClick={() => ref.current?.click()} loading={pct !== null}>
            <Upload className="h-3.5 w-3.5" /> {pct !== null ? `${pct}%` : 'Tải lên'}
          </Button>
        </>
      }
    >
      {err && <Notice tone="error">{err}</Notice>}
      {files.length === 0 ? (
        <p className="text-xs text-slate-400">Chưa có file.</p>
      ) : (
        <ul className="divide-y divide-slate-100 text-xs">
          {files.map((f) => (
            <li key={f.name} className="flex items-center justify-between py-1.5">
              <span className="text-slate-700">
                {f.name} <span className="text-slate-400">· {formatBytes(f.size)} · {formatTime(f.modified)}</span>
              </span>
              <button type="button" className="text-rose-500 hover:text-rose-700" onClick={() => remove(f.name)} title="Xoá">
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </li>
          ))}
        </ul>
      )}
      {extra && <div className="mt-3">{extra}</div>}
    </Card>
  );
};

export const DataInputsTab: React.FC = () => {
  const [ov, setOv] = useState<IProcessingOverview | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    processingService
      .getOverview()
      .then((o) => {
        setOv(o);
        setError('');
      })
      .catch((e) => setError(apiError(e)))
      .finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);

  if (!ov) return error ? <Notice tone="error">{error}</Notice> : <p className="text-xs text-slate-400">Đang tải…</p>;

  const lib = (name: string, label: string) => (
    <span key={name} className="inline-flex items-center gap-1 text-xs mr-4">
      {ov.libraries[name] ? <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" /> : <XCircle className="h-3.5 w-3.5 text-rose-500" />}
      {label}
    </span>
  );

  return (
    <div className="space-y-5">
      <Card
        title="Tình trạng"
        actions={
          <Button variant="ghost" onClick={load} loading={loading}>
            <RefreshCw className="h-3.5 w-3.5" /> Làm mới
          </Button>
        }
      >
        <div className="space-y-2 text-xs text-slate-700">
          <div>
            Thư viện: {lib('xgboost', 'XGBoost')} {lib('torch', 'PyTorch')} {lib('pypots', 'PyPOTS (BRITS, SAITS)')}
          </div>
          <div>
            Nguồn trạm:{' '}
            {ov.station_sources.map((s) => (
              <span key={s.id} className={`mr-3 ${s.available ? 'text-slate-700' : 'text-slate-400 line-through'}`}>
                {s.label}
              </span>
            ))}
            · {ov.station_meta_count} trạm có toạ độ
          </div>
          <div>
            Mô hình đã lưu: khôi phục dữ liệu {ov.models.imputation || 0} · CO→CO2 {ov.models.co_co2 || 0} · XCO2→CO2{' '}
            {ov.models.xco2_co2 || 0}
          </div>
          {!ov.libraries.pypots && (
            <Notice tone="warn">
              Chưa cài PyPOTS/PyTorch trong container co2-service → các phương pháp BRITS, SAITS, Meta-Ensemble+SAITS, ResMLP,
              FT-Transformer bị tắt. Xem hướng dẫn build với INSTALL_DL=true.
            </Notice>
          )}
        </div>
      </Card>
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
        <InputCard kind="stations" label="1. Quan trắc trạm theo giờ" files={ov.inputs.stations?.files || []} onChanged={load} />
        <InputCard kind="station_meta" label="2. Toạ độ trạm" files={ov.inputs.station_meta?.files || []} onChanged={load} />
        <InputCard
          kind="ground_mobile"
          label="3. CO2 đo bằng máy cầm tay"
          files={ov.inputs.ground_mobile?.files || []}
          onChanged={load}
          extra={
            ov.ground_mobile.rows !== undefined ? (
              <p className="text-[11px] text-slate-500">
                {ov.ground_mobile.rows} bản ghi ({ov.ground_mobile.saturated} bão hoà sẽ bị loại, {ov.ground_mobile.with_xy} có toạ độ) ·{' '}
                {String(ov.ground_mobile.start).slice(0, 10)} → {String(ov.ground_mobile.end).slice(0, 10)}
              </p>
            ) : ov.ground_mobile.error && ov.inputs.ground_mobile?.files.length ? (
              <Notice tone="error">{ov.ground_mobile.error}</Notice>
            ) : null
          }
        />
        <InputCard
          kind="xco2"
          label="4. XCO2 vệ tinh (OCO-2, GOSAT-2, ACOS GOSAT, OCO-3, GOSAT)"
          files={ov.inputs.xco2?.files || []}
          onChanged={load}
          extra={
            <p className="text-[11px] text-slate-500">
              {ov.xco2.csv.map((c) => `${c.file}: ${c.rows ?? '?'} dòng ${c.sources ? JSON.stringify(c.sources) : ''}`).join(' · ')}
              {ov.xco2.csv.length ? ' · ' : ''}Parquet Lake:{' '}
              {Object.entries(ov.xco2.parquet).map(([label, n]) => `${label} ${n || 0} file`).join(', ')}
            </p>
          }
        />
        <InputCard
          kind="regions"
          label="5. Ranh giới vùng nghiên cứu"
          files={ov.inputs.regions?.files || []}
          onChanged={load}
          extra={
            ov.regions.length > 0 && (
              <ul className="text-[11px] text-slate-600 space-y-0.5">
                {ov.regions.map((r) => (
                  <li key={r.name}>
                    <b>{r.name}</b>{' '}
                    {r.ok ? `– ${r.n_polygons} đa giác, khung [${(r.bbox || []).map((v) => v.toFixed(3)).join(', ')}]` : `– lỗi: ${r.error}`}
                  </li>
                ))}
              </ul>
            )
          }
        />
      </div>
    </div>
  );
};
