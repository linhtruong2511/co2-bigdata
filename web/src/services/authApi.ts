// API đăng nhập, người dùng hiện tại và quản lý người dùng (backend: co2.api.auth, co2.api.user_admin).
import axios from 'axios';
import { API_BASE } from './apiBase.ts';
import { attachAuth } from './http.ts';

export interface IAuthUser {
  id: number;
  username: string;
}

export interface IUserItem {
  id: number;
  username: string;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface ITokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number; // giây
}

const api = attachAuth(axios.create({ baseURL: API_BASE, timeout: 30000 }));

/** Thông báo lỗi tiếng Việt từ phản hồi API (detail là chuỗi hoặc danh sách lỗi của FastAPI). */
export function authError(err: any): string {
  const status = err?.response?.status;
  const d = err?.response?.data?.detail;
  if (status === 429) {
    const wait = Number(err?.response?.headers?.['retry-after']);
    const minutes = wait > 0 ? Math.ceil(wait / 60) : null;
    return minutes
      ? `Đăng nhập sai quá nhiều lần. Thử lại sau khoảng ${minutes} phút.`
      : 'Đăng nhập sai quá nhiều lần. Thử lại sau.';
  }
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map((x: any) => x?.msg || JSON.stringify(x)).join('; ');
  if (!err?.response) return 'Không kết nối được máy chủ.';
  return err?.message || 'Lỗi không xác định';
}

export const authService = {
  login: (username: string, password: string): Promise<ITokenResponse> =>
    api.post<ITokenResponse>('/auth/login', { username, password }).then((r) => r.data),

  me: (): Promise<IAuthUser> => api.get<IAuthUser>('/auth/me').then((r) => r.data),

  changePassword: (currentPassword: string, newPassword: string): Promise<void> =>
    api
      .post('/auth/change-password', {
        current_password: currentPassword,
        new_password: newPassword,
      })
      .then(() => undefined),

  listUsers: (): Promise<IUserItem[]> => api.get<IUserItem[]>('/users').then((r) => r.data),

  createUser: (username: string, password: string): Promise<IUserItem> =>
    api.post<IUserItem>('/users', { username, password }).then((r) => r.data),

  updateUser: (id: number, patch: { is_active?: boolean; password?: string }): Promise<IUserItem> =>
    api.patch<IUserItem>(`/users/${id}`, patch).then((r) => r.data),
};
