import React, { useCallback, useEffect, useState } from 'react';
import { KeyRound, Loader2, Lock, LockOpen, UserPlus } from 'lucide-react';
import { authError, authService, type IUserItem } from '../../services/authApi.ts';
import { useAuthStore } from '../../store/useAuthStore.ts';
import { ChangePasswordModal } from '../../components/auth/ChangePasswordModal.tsx';

const MIN_LEN = 10; // khớp co2.api.security.MIN_PASSWORD_LEN
const fmt = (iso: string | null) => (iso ? new Date(iso).toLocaleString('vi-VN') : '—');

/** Quản lý người dùng (U2a.14). Mọi người dùng đều toàn quyền nên không có cột vai trò. */
export const UsersManager: React.FC = () => {
  const me = useAuthStore((s) => s.user);
  const [users, setUsers] = useState<IUserItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [showOwnPassword, setShowOwnPassword] = useState(false);

  const [newName, setNewName] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [creating, setCreating] = useState(false);

  const reload = useCallback(async () => {
    try {
      setUsers(await authService.listUsers());
      setError(null);
    } catch (err) {
      setError(authError(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  const run = async (action: () => Promise<unknown>, success: string) => {
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(success);
      await reload();
    } catch (err) {
      setError(authError(err));
    }
  };

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    if (newPassword.length < MIN_LEN) return setError(`Mật khẩu phải dài ít nhất ${MIN_LEN} ký tự.`);
    setCreating(true);
    await run(async () => {
      await authService.createUser(newName, newPassword);
      setNewName('');
      setNewPassword('');
    }, 'Đã tạo người dùng.');
    setCreating(false);
  };

  const toggle = (u: IUserItem) =>
    run(
      () => authService.updateUser(u.id, { is_active: !u.is_active }),
      u.is_active ? `Đã khóa ${u.username}.` : `Đã mở khóa ${u.username}.`,
    );

  const resetPassword = (u: IUserItem) => {
    const pw = window.prompt(`Mật khẩu mới cho ${u.username} (ít nhất ${MIN_LEN} ký tự):`);
    if (pw === null) return;
    if (pw.length < MIN_LEN) return setError(`Mật khẩu phải dài ít nhất ${MIN_LEN} ký tự.`);
    run(() => authService.updateUser(u.id, { password: pw }), `Đã đặt lại mật khẩu của ${u.username}.`);
  };

  const input = 'rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:outline-none focus:ring-2 focus:ring-emerald-500';
  const rowBtn = 'inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold rounded-lg border transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed';

  return (
    <div className="space-y-6 max-w-4xl">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-lg font-bold text-slate-900">Người dùng</h2>
          <p className="text-xs text-slate-500 mt-1">
            Mọi người dùng đăng nhập được đều có toàn quyền. Không thể khóa chính mình hoặc người dùng hoạt động cuối cùng.
          </p>
        </div>
        <button type="button" onClick={() => setShowOwnPassword(true)} className={`${rowBtn} border-slate-300 text-slate-700 hover:bg-slate-100`}>
          <KeyRound className="h-3.5 w-3.5" />
          <span>Đổi mật khẩu của tôi</span>
        </button>
      </div>

      {error && <p role="alert" className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">{error}</p>}
      {notice && <p role="status" className="rounded-lg bg-emerald-50 border border-emerald-200 px-3 py-2 text-xs text-emerald-700">{notice}</p>}

      <form onSubmit={create} className="flex flex-wrap items-end gap-3 bg-white border border-slate-200 rounded-2xl p-4">
        <label className="text-xs font-semibold text-slate-600">
          Tên đăng nhập
          <input className={`${input} block mt-1`} value={newName} onChange={(e) => setNewName(e.target.value)} autoComplete="off" required />
        </label>
        <label className="text-xs font-semibold text-slate-600">
          Mật khẩu (ít nhất {MIN_LEN} ký tự)
          <input className={`${input} block mt-1`} type="password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} autoComplete="new-password" required />
        </label>
        <button type="submit" disabled={creating || !newName.trim() || !newPassword} className={`${rowBtn} border-emerald-600 bg-emerald-600 text-white hover:bg-emerald-700`}>
          {creating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <UserPlus className="h-3.5 w-3.5" />}
          <span>Tạo người dùng</span>
        </button>
      </form>

      <div className="bg-white border border-slate-200 rounded-2xl overflow-hidden">
        <table className="w-full text-xs">
          <thead className="bg-slate-50 text-slate-500 text-left">
            <tr>
              <th className="px-4 py-2.5 font-semibold">Tên đăng nhập</th>
              <th className="px-4 py-2.5 font-semibold">Trạng thái</th>
              <th className="px-4 py-2.5 font-semibold">Tạo lúc</th>
              <th className="px-4 py-2.5 font-semibold">Đăng nhập gần nhất</th>
              <th className="px-4 py-2.5" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {loading ? (
              <tr><td colSpan={5} className="px-4 py-6 text-center text-slate-400">Đang tải...</td></tr>
            ) : users.length === 0 ? (
              <tr><td colSpan={5} className="px-4 py-6 text-center text-slate-400">Chưa có người dùng.</td></tr>
            ) : (
              users.map((u) => (
                <tr key={u.id}>
                  <td className="px-4 py-2.5 font-semibold text-slate-800">
                    {u.username}
                    {u.id === me?.id && <span className="ml-2 text-[10px] font-bold text-emerald-700 bg-emerald-50 border border-emerald-200 rounded px-1.5 py-0.5">bạn</span>}
                  </td>
                  <td className="px-4 py-2.5">
                    <span className={u.is_active ? 'text-emerald-700' : 'text-rose-600'}>{u.is_active ? 'Hoạt động' : 'Đã khóa'}</span>
                  </td>
                  <td className="px-4 py-2.5 text-slate-500">{fmt(u.created_at)}</td>
                  <td className="px-4 py-2.5 text-slate-500">{fmt(u.last_login_at)}</td>
                  <td className="px-4 py-2.5">
                    <div className="flex justify-end gap-2">
                      <button type="button" onClick={() => resetPassword(u)} className={`${rowBtn} border-slate-300 text-slate-700 hover:bg-slate-100`}>
                        <KeyRound className="h-3.5 w-3.5" />
                        <span>Đặt lại mật khẩu</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => toggle(u)}
                        disabled={u.id === me?.id && u.is_active}
                        title={u.id === me?.id ? 'Không thể khóa chính mình' : undefined}
                        className={`${rowBtn} ${u.is_active ? 'border-rose-300 text-rose-700 hover:bg-rose-50' : 'border-emerald-300 text-emerald-700 hover:bg-emerald-50'}`}
                      >
                        {u.is_active ? <Lock className="h-3.5 w-3.5" /> : <LockOpen className="h-3.5 w-3.5" />}
                        <span>{u.is_active ? 'Khóa' : 'Mở khóa'}</span>
                      </button>
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {showOwnPassword && <ChangePasswordModal onClose={() => setShowOwnPassword(false)} />}
    </div>
  );
};
