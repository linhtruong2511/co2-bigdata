import React, { useEffect, useMemo, useState } from 'react';
import { processingService, apiError } from '../../../services/processingApi.ts';
import type { IStationInventory, IStationSource } from '../../../types/processing.ts';
import { Field, inputCls, Notice } from './ui.tsx';

interface Props {
  source: string;
  onSource: (s: string) => void;
  selected: string[];
  onSelected: (codes: string[]) => void;
  includeJobs?: boolean;
  multiple?: boolean;
  optional?: boolean; // cho phép không chọn trạm = dùng tất cả
}

export const StationSourceSelect: React.FC<{
  value: string;
  onChange: (v: string) => void;
  includeJobs?: boolean;
}> = ({ value, onChange, includeJobs = true }) => {
  const [sources, setSources] = useState<IStationSource[]>([]);
  useEffect(() => {
    processingService
      .getOverview()
      .then((o) => {
        const s = o.station_sources.filter((x) => includeJobs || !x.id.startsWith('job:'));
        setSources(s);
        const cur = s.find((x) => x.id === value);
        if (!cur || !cur.available) {
          const first = s.find((x) => x.available);
          if (first) onChange(first.id);
        }
      })
      .catch(() => setSources([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [includeJobs]);
  return (
    <Field label="Nguồn dữ liệu trạm">
      <select className={inputCls} value={value} onChange={(e) => onChange(e.target.value)}>
        {sources.map((s) => (
          <option key={s.id} value={s.id} disabled={!s.available}>
            {s.label}
            {s.size_mb ? ` (${s.size_mb} MB)` : ''}
            {!s.available ? ' – không khả dụng' : ''}
          </option>
        ))}
      </select>
    </Field>
  );
};

export const StationPicker: React.FC<Props> = ({
  source,
  onSource,
  selected,
  onSelected,
  includeJobs = false,
  multiple = true,
  optional = false,
}) => {
  const [rows, setRows] = useState<IStationInventory[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [q, setQ] = useState('');

  useEffect(() => {
    if (!source) return;
    setLoading(true);
    setError('');
    processingService
      .getStations(source)
      .then(setRows)
      .catch((e) => {
        setRows([]);
        setError(apiError(e));
      })
      .finally(() => setLoading(false));
  }, [source]);

  const filtered = useMemo(() => {
    const s = q.trim().toLowerCase();
    return rows.filter((r) => !s || r.stationCode.toLowerCase().includes(s) || (r.name || '').toLowerCase().includes(s));
  }, [rows, q]);

  const toggle = (code: string) => {
    if (!multiple) return onSelected([code]);
    onSelected(selected.includes(code) ? selected.filter((c) => c !== code) : [...selected, code]);
  };

  const pickBest = () => {
    const best = [...rows].sort((a, b) => b.n_CO - a.n_CO).slice(0, 5).map((r) => r.stationCode);
    onSelected(best);
  };

  return (
    <div className="space-y-2">
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3 items-end">
        <StationSourceSelect value={source} onChange={onSource} includeJobs={includeJobs} />
        <Field label="Tìm trạm">
          <input className={inputCls} placeholder="Mã hoặc tên trạm…" value={q} onChange={(e) => setQ(e.target.value)} />
        </Field>
        <div className="flex gap-2 text-[11px]">
          {multiple && (
            <>
              <button type="button" className="text-emerald-700 font-semibold hover:underline" onClick={pickBest}>
                5 trạm nhiều CO nhất
              </button>
              <span className="text-slate-300">|</span>
              <button type="button" className="text-slate-600 hover:underline" onClick={() => onSelected([])}>
                Bỏ chọn
              </button>
            </>
          )}
          <span className="ml-auto text-slate-500">
            {selected.length ? `Đã chọn ${selected.length}` : optional ? 'Chưa chọn = tất cả trạm' : 'Chưa chọn trạm'}
          </span>
        </div>
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      <div className="max-h-56 overflow-auto border border-slate-200 rounded-xl">
        <table className="min-w-full text-[11px]">
          <thead className="bg-slate-50 sticky top-0">
            <tr className="text-slate-600">
              <th className="px-2 py-1.5 w-6" />
              <th className="px-2 py-1.5 text-left">Mã trạm</th>
              <th className="px-2 py-1.5 text-left">Tên</th>
              <th className="px-2 py-1.5 text-right">Số giờ</th>
              <th className="px-2 py-1.5 text-right">CO</th>
              <th className="px-2 py-1.5 text-right">NO2</th>
              <th className="px-2 py-1.5 text-right">O3</th>
              <th className="px-2 py-1.5 text-right">SO2</th>
              <th className="px-2 py-1.5 text-left">Từ – đến</th>
              <th className="px-2 py-1.5 text-center">Toạ độ</th>
            </tr>
          </thead>
          <tbody>
            {loading && (
              <tr>
                <td colSpan={10} className="px-3 py-3 text-slate-400">
                  Đang đọc dữ liệu trạm… (lần đầu với file lớn có thể mất vài chục giây)
                </td>
              </tr>
            )}
            {!loading &&
              filtered.map((r) => (
                <tr
                  key={r.stationCode}
                  onClick={() => toggle(r.stationCode)}
                  className={`cursor-pointer border-t border-slate-100 ${
                    selected.includes(r.stationCode) ? 'bg-emerald-50' : 'hover:bg-slate-50'
                  }`}
                >
                  <td className="px-2 py-1">
                    <input
                      type={multiple ? 'checkbox' : 'radio'}
                      readOnly
                      checked={selected.includes(r.stationCode)}
                      className="accent-emerald-600"
                    />
                  </td>
                  <td className="px-2 py-1 font-mono text-slate-800">{r.stationCode}</td>
                  <td className="px-2 py-1 text-slate-600 max-w-[260px] truncate" title={r.name}>
                    {r.name || ''}
                  </td>
                  <td className="px-2 py-1 text-right">{r.n}</td>
                  <td className="px-2 py-1 text-right">{r.n_CO}</td>
                  <td className="px-2 py-1 text-right">{r.n_NO2}</td>
                  <td className="px-2 py-1 text-right">{r.n_O3}</td>
                  <td className="px-2 py-1 text-right">{r.n_SO2}</td>
                  <td className="px-2 py-1 text-slate-500 whitespace-nowrap">
                    {String(r.start).slice(0, 10)} – {String(r.end).slice(0, 10)}
                  </td>
                  <td className="px-2 py-1 text-center">{r.lat ? '✓' : <span className="text-rose-500">thiếu</span>}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
