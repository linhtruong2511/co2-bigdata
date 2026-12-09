import React from 'react';
import { Database, Layers, CalendarRange, ShieldCheck } from 'lucide-react';
import type { IOverview } from '../../../types/admin.ts';
import { useAuthStore } from '../../../store/useAuthStore.ts';
import { fmtBytes, fmtDay } from '../../../utils/format.ts';

interface Props {
  overview: IOverview | null;
  isLoading: boolean;
}

const card = 'bg-white p-5 rounded-2xl border border-slate-200 shadow-xs';
const head = 'flex items-center justify-between text-xs font-semibold text-slate-500 mb-2';
const big = 'text-xl font-extrabold text-slate-900 font-mono tracking-tight';
const sub = 'text-[11px] text-slate-500 mt-2 font-medium';

/** Bốn thẻ số liệu của kho (U2.15), từ `/admin/overview`. */
export const SystemKpiCards: React.FC<Props> = ({ overview, isLoading }) => {
  const user = useAuthStore((state) => state.user);
  const raw = overview?.raw;
  const proc = overview?.processing.by_state;
  const aux = overview?.processing_aux?.by_state; // ERA5; backend cũ chưa có trường này
  const loading = (text: string | number | undefined) => (isLoading && !overview ? 'Đang tải...' : (text ?? '--'));

  return (
    <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
      <div className={card}>
        <div className={head}>
          <span>Tệp RAW</span>
          <div className="p-2 rounded-xl bg-blue-50 text-blue-600"><Database className="h-4 w-4" /></div>
        </div>
        <div className={big}>{loading(raw ? `${raw.total.toLocaleString('vi-VN')} tệp` : undefined)}</div>
        <p className={sub}>
          {raw
            ? `${Object.entries(raw.by_source).map(([s, n]) => `${n} ${s}`).join(' • ') || 'chưa có'} • ${raw.by_status.REJECTED ?? 0} bị REJECTED`
            : ''}
        </p>
        <p className={sub}>Dung lượng: <strong className="text-blue-700">{fmtBytes(raw?.total_size_bytes)}</strong></p>
      </div>

      <div className={card}>
        <div className={head}>
          <span>Xử lý (công đoạn {overview?.processing.stage ?? 'grid'})</span>
          <div className="p-2 rounded-xl bg-purple-50 text-purple-600"><Layers className="h-4 w-4" /></div>
        </div>
        <div className={big}>{loading(proc ? `${proc.OK} tệp OK` : undefined)}</div>
        <p className={sub}>
          {proc ? (
            <>
              <span className={proc.ERROR ? 'text-rose-700 font-bold' : ''}>{proc.ERROR} lỗi</span> • {proc.PENDING} chưa xử lý • {proc.STALE} tham số cũ
            </>
          ) : ''}
        </p>
        <p className={`${sub} font-mono`} title="params_hash hiện hành: đổi tham số QC/AOI/độ phân giải làm băm này đổi và các tệp thành STALE">
          hash: {overview?.processing.params_hash ?? '--'}
        </p>
        {aux && aux.OK + aux.ERROR + aux.PENDING + aux.STALE > 0 && (
          <p className={sub} title="ERA5 xử lý ở công đoạn aux (lưới phụ trợ), không có sounding">
            ERA5 ({overview?.processing_aux.stage}): {aux.OK} OK • {aux.ERROR} lỗi • {aux.PENDING} chưa xử lý • {aux.STALE} tham số cũ
          </p>
        )}
      </div>

      <div className={card}>
        <div className={head}>
          <span>Khoảng thời gian dữ liệu</span>
          <div className="p-2 rounded-xl bg-emerald-50 text-emerald-600"><CalendarRange className="h-4 w-4" /></div>
        </div>
        <div className="text-base font-extrabold text-emerald-700 font-mono tracking-tight">
          {loading(raw ? `${fmtDay(raw.time_start)} → ${fmtDay(raw.time_end)}` : undefined)}
        </div>
        <p className={sub}>Ngày UTC của các tệp RAW đã đăng ký</p>
      </div>

      <div className={card}>
        <div className={head}>
          <span>Phiên Đăng Nhập</span>
          <div className="p-2 rounded-xl bg-teal-50 text-teal-600"><ShieldCheck className="h-4 w-4" /></div>
        </div>
        <div className="text-lg font-bold text-slate-900 truncate">{user ? 'Đã Xác Thực' : 'Chưa Đăng Nhập'}</div>
        <p className={`${sub} truncate`}>User: {user?.username ?? '—'}</p>
      </div>
    </section>
  );
};
