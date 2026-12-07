import React, { useState } from 'react';
import { KeyRound, Loader2, X } from 'lucide-react';
import { authError, authService } from '../../services/authApi.ts';

const MIN_LEN = 10; // khớp co2.api.security.MIN_PASSWORD_LEN

interface Props {
  onClose: () => void;
}

/** Đổi mật khẩu của chính mình (U2a.14). Server không đăng xuất phiên hiện tại sau khi đổi. */
export const ChangePasswordModal: React.FC<Props> = ({ onClose }) => {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (next.length < MIN_LEN) return setError(`Mật khẩu mới phải dài ít nhất ${MIN_LEN} ký tự.`);
    if (next !== confirm) return setError('Hai lần nhập mật khẩu mới không khớp.');
    setBusy(true);
    try {
      await authService.changePassword(current, next);
      setDone(true);
    } catch (err) {
      setError(authError(err));
    } finally {
      setBusy(false);
    }
  };

  const field = 'mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm font-normal text-slate-900 focus:outline-none focus:ring-2 focus:ring-emerald-500';

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4" role="dialog" aria-modal="true">
      <div className="w-full max-w-sm rounded-2xl bg-white border border-slate-200 shadow-xl">
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-100">
          <div className="flex items-center gap-2 text-sm font-bold text-slate-900">
            <KeyRound className="h-4 w-4 text-emerald-600" />
            <span>Đổi mật khẩu</span>
          </div>
          <button type="button" onClick={onClose} className="p-1 text-slate-400 hover:text-slate-700 cursor-pointer" aria-label="Đóng">
            <X className="h-4 w-4" />
          </button>
        </div>

        {done ? (
          <div className="p-5 space-y-4">
            <p className="text-sm text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-2">
              Đã đổi mật khẩu. Các phiên đăng nhập đang mở vẫn dùng được đến khi hết hạn.
            </p>
            <button type="button" onClick={onClose} className="w-full rounded-lg bg-slate-900 text-white text-sm font-semibold py-2 cursor-pointer">
              Đóng
            </button>
          </div>
        ) : (
          <form onSubmit={submit} className="p-5 space-y-4">
            <label className="block text-xs font-semibold text-slate-600">
              Mật khẩu hiện tại
              <input type="password" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} className={field} />
            </label>
            <label className="block text-xs font-semibold text-slate-600">
              Mật khẩu mới (ít nhất {MIN_LEN} ký tự)
              <input type="password" autoComplete="new-password" required value={next} onChange={(e) => setNext(e.target.value)} className={field} />
            </label>
            <label className="block text-xs font-semibold text-slate-600">
              Nhập lại mật khẩu mới
              <input type="password" autoComplete="new-password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} className={field} />
            </label>
            {error && (
              <p role="alert" className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
                {error}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <button type="button" onClick={onClose} className="px-3.5 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-100 rounded-lg cursor-pointer">
                Hủy
              </button>
              <button
                type="submit"
                disabled={busy || !current || !next || !confirm}
                className="inline-flex items-center gap-2 px-3.5 py-2 text-xs font-semibold text-white bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 disabled:cursor-not-allowed rounded-lg cursor-pointer"
              >
                {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                <span>Đổi mật khẩu</span>
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
};
