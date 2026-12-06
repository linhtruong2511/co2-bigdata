import React, { useEffect, useState } from 'react';
import { MousePointerSquareDashed } from 'lucide-react';
import { processingService, apiError } from '../../../services/processingApi.ts';
import type { IRegionPreset, RegionSpec } from '../../../types/processing.ts';
import { GeoMap } from './GeoMap.tsx';
import { Field, inputCls, Notice } from './ui.tsx';

type Mode = 'none' | 'preset' | 'bbox' | 'geojson';

interface Props {
  value: RegionSpec;
  onChange: (r: RegionSpec) => void;
  allowNone?: boolean;
  label?: string;
  mapHeight?: number;
  points?: any | null;
  valueField?: string;
}

export const RegionPicker: React.FC<Props> = ({
  value,
  onChange,
  allowNone = true,
  label = 'Vùng xử lý',
  mapHeight = 280,
  points,
  valueField,
}) => {
  const [presets, setPresets] = useState<IRegionPreset[]>([]);
  const [mode, setMode] = useState<Mode>(value ? (value.type as Mode) : allowNone ? 'none' : 'preset');
  const [bbox, setBbox] = useState<string[]>(
    value && value.type === 'bbox' ? value.bbox.map(String) : ['105.3', '19.9', '108.1', '21.7']
  );
  const [gjText, setGjText] = useState<string>(value && value.type === 'geojson' ? JSON.stringify(value.geometry) : '');
  const [preview, setPreview] = useState<any>(null);
  const [info, setInfo] = useState<string>('');
  const [error, setError] = useState<string>('');
  const [drawing, setDrawing] = useState(false);

  useEffect(() => {
    processingService.getRegions().then(setPresets).catch(() => setPresets([]));
  }, []);

  // đồng bộ lựa chọn → RegionSpec
  useEffect(() => {
    if (mode === 'none') onChange(null);
    if (mode === 'preset') {
      const ok = presets.filter((p) => p.ok);
      const cur = value && value.type === 'preset' ? value.name : ok[0]?.name;
      if (cur) onChange({ type: 'preset', name: cur });
    }
    if (mode === 'bbox') {
      const b = bbox.map(Number);
      if (b.every((v) => Number.isFinite(v))) onChange({ type: 'bbox', bbox: b as [number, number, number, number] });
    }
    if (mode === 'geojson' && gjText.trim()) {
      try {
        onChange({ type: 'geojson', geometry: JSON.parse(gjText) });
        setError('');
      } catch {
        setError('GeoJSON không hợp lệ');
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, presets, bbox, gjText]);

  // xem trước vùng trên bản đồ
  useEffect(() => {
    let cancel = false;
    const t = setTimeout(() => {
      if (!value) {
        setPreview(null);
        setInfo('Không giới hạn vùng (dùng toàn bộ dữ liệu)');
        return;
      }
      processingService
        .previewRegion(value)
        .then((r) => {
          if (cancel) return;
          setPreview(r.geojson || null);
          setError('');
          if (r.region) {
            const b = r.region.bbox;
            setInfo(`${r.region.name} – ${r.region.n_polygons} đa giác – khung [${b.map((v) => v.toFixed(3)).join(', ')}]`);
          }
        })
        .catch((e) => !cancel && setError(apiError(e)));
    }, 350);
    return () => {
      cancel = true;
      clearTimeout(t);
    };
  }, [value]);

  return (
    <div className="space-y-2.5">
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        <Field label={label}>
          <select className={inputCls} value={mode} onChange={(e) => setMode(e.target.value as Mode)}>
            {allowNone && <option value="none">Toàn bộ (không giới hạn)</option>}
            <option value="preset">Vùng nghiên cứu (ranh giới đã nạp)</option>
            <option value="bbox">Khu vực bất kỳ – khung chữ nhật</option>
            <option value="geojson">Khu vực bất kỳ – đa giác GeoJSON</option>
          </select>
        </Field>
        {mode === 'preset' && (
          <Field label="Ranh giới" hint={presets.length === 0 ? 'Chưa có – nạp .shp/.geojson ở tab Dữ liệu đầu vào' : undefined}>
            <select
              className={inputCls}
              value={value && value.type === 'preset' ? value.name : ''}
              onChange={(e) => onChange({ type: 'preset', name: e.target.value })}
            >
              {presets.map((p) => (
                <option key={p.name} value={p.name} disabled={!p.ok}>
                  {p.name}
                  {!p.ok ? ' (lỗi)' : ''}
                </option>
              ))}
            </select>
          </Field>
        )}
        {mode === 'bbox' && (
          <div className="md:col-span-2 grid grid-cols-2 sm:grid-cols-5 gap-2 items-end">
            {['Kinh độ min', 'Vĩ độ min', 'Kinh độ max', 'Vĩ độ max'].map((l, i) => (
              <Field key={l} label={l}>
                <input
                  className={inputCls}
                  value={bbox[i]}
                  onChange={(e) => setBbox(bbox.map((v, j) => (j === i ? e.target.value : v)))}
                />
              </Field>
            ))}
            <button
              type="button"
              onClick={() => setDrawing((d) => !d)}
              className={`inline-flex items-center justify-center gap-1 h-[30px] rounded-lg text-[11px] font-semibold border ${
                drawing ? 'bg-rose-50 border-rose-300 text-rose-700' : 'bg-white border-slate-200 text-slate-700'
              }`}
            >
              <MousePointerSquareDashed className="h-3.5 w-3.5" />
              {drawing ? 'Kéo chuột trên bản đồ…' : 'Vẽ trên bản đồ'}
            </button>
          </div>
        )}
        {mode === 'geojson' && (
          <Field label="GeoJSON (Polygon/MultiPolygon, WGS84)" className="md:col-span-2">
            <textarea
              className={`${inputCls} font-mono h-[62px]`}
              placeholder='{"type":"Polygon","coordinates":[[[106.4,20.9],[106.7,20.9],[106.7,21.2],[106.4,21.2],[106.4,20.9]]]}'
              value={gjText}
              onChange={(e) => setGjText(e.target.value)}
            />
          </Field>
        )}
      </div>
      {error ? <Notice tone="error">{error}</Notice> : <p className="text-[11px] text-slate-500">{info}</p>}
      <GeoMap
        region={preview}
        points={points}
        valueField={valueField}
        height={mapHeight}
        drawBBox={mode === 'bbox' && drawing}
        onBBox={(b) => {
          setBbox(b.map(String));
          setDrawing(false);
        }}
      />
    </div>
  );
};
