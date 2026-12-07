// Trạng thái đăng nhập (U2a.11–U2a.13). Tách khỏi useCo2Store (dữ liệu Explorer).
import { create } from 'zustand';
import { authService, type IAuthUser } from '../services/authApi.ts';
import { clearToken, getToken, setToken, setUnauthorizedHandler } from '../services/http.ts';

// checking: có token trong phiên, đang hỏi /auth/me; anonymous: chưa đăng nhập; authenticated: xong
export type AuthStatus = 'checking' | 'anonymous' | 'authenticated';

interface AuthState {
  status: AuthStatus;
  user: IAuthUser | null;
  /** Gọi lúc khởi động: có token thì xác nhận với server, không thì coi là chưa đăng nhập. */
  loadSession: () => Promise<void>;
  /** Ném lỗi axios nếu sai (giao diện hiện thông báo qua `authError`). */
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  status: getToken() ? 'checking' : 'anonymous',
  user: null,

  loadSession: async () => {
    if (!getToken()) {
      set({ status: 'anonymous', user: null });
      return;
    }
    try {
      set({ status: 'authenticated', user: await authService.me() });
    } catch {
      // 401: interceptor đã xóa token. Lỗi khác (mạng, 503): chưa xác nhận được người dùng nên
      // hiện trang đăng nhập; token cũ (nếu còn) bị ghi đè khi đăng nhập lại.
      set({ status: 'anonymous', user: null });
    }
  },

  login: async (username, password) => {
    const { access_token } = await authService.login(username, password);
    setToken(access_token);
    set({ status: 'authenticated', user: await authService.me() });
  },

  // Đăng xuất chỉ ở phía trình duyệt: token không bị thu hồi ở server, còn hiệu lực đến khi hết hạn
  logout: () => {
    clearToken();
    set({ status: 'anonymous', user: null });
  },
}));

// 401 từ bất kỳ request nào (token hết hạn/tài khoản bị khóa) → về trạng thái chưa đăng nhập
setUnauthorizedHandler(() => useAuthStore.setState({ status: 'anonymous', user: null }));
