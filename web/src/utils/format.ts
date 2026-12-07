// Định dạng số liệu hiển thị cho trang quản trị.
export const fmtDate = (iso: string | null): string => (iso ? new Date(iso).toLocaleString('vi-VN') : '—');

export const fmtDay = (iso: string | null): string => (iso ? new Date(iso).toLocaleDateString('vi-VN', { timeZone: 'UTC' }) : '—');

export function fmtBytes(n: number | null | undefined): string {
  if (n == null) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${i === 0 ? v : v.toFixed(v >= 100 ? 0 : 1)} ${units[i]}`;
}
