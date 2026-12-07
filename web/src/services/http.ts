// Token đăng nhập và cách gắn vào mọi request axios (U2a.11).
//
// Token lưu ở sessionStorage: mất khi đóng tab, ít rủi ro hơn localStorage nhưng vẫn đọc được nếu
// trang bị XSS (cookie httpOnly an toàn hơn nhưng cần chống CSRF, chưa làm). Không có refresh token:
// hết hạn thì server trả 401 và người dùng đăng nhập lại.
import type { AxiosInstance } from 'axios';

const TOKEN_KEY = 'co2.access_token';

export function getToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null; // sessionStorage bị chặn (chế độ riêng tư nghiêm ngặt): coi như chưa đăng nhập
  }
}

export function setToken(token: string): void {
  try {
    sessionStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* không lưu được: phiên chỉ sống đến khi tải lại trang */
  }
}

export function clearToken(): void {
  try {
    sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* bỏ qua */
  }
}

type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler = () => {};

/** authStore đăng ký hàm này để hiện trạng thái "chưa đăng nhập" khi server trả 401. */
export function setUnauthorizedHandler(handler: UnauthorizedHandler): void {
  onUnauthorized = handler;
}

// 401 của chính lệnh đăng nhập chỉ là "sai mật khẩu", không phải phiên hết hạn
const isLoginRequest = (url?: string) => Boolean(url && /\/auth\/login\/?$/.test(url));

/** Gắn `Authorization: Bearer …` vào request và xử lý 401 (xóa token, báo authStore). */
export function attachAuth(instance: AxiosInstance): AxiosInstance {
  instance.interceptors.request.use((config) => {
    const token = getToken();
    if (token) config.headers.set('Authorization', `Bearer ${token}`);
    return config;
  });
  instance.interceptors.response.use(
    (response) => response,
    (error) => {
      if (error?.response?.status === 401 && !isLoginRequest(error.config?.url)) {
        clearToken();
        onUnauthorized();
      }
      return Promise.reject(error);
    },
  );
  return instance;
}
