// Tải tệp từ API cần đăng nhập: `<a href>` không gửi được header Authorization, nên tải bằng axios
// (có interceptor gắn token) rồi lưu blob thành tệp.
import type { AxiosResponse } from 'axios';

/** Tên tệp trong `Content-Disposition: attachment; filename="..."`; không có thì dùng `fallback`. */
export function filenameFromDisposition(header: string | undefined, fallback: string): string {
  const m = header?.match(/filename\*?=(?:UTF-8'')?"?([^";]+)"?/i);
  if (!m) return fallback;
  try {
    return decodeURIComponent(m[1]);
  } catch {
    return m[1];
  }
}

/** Lưu blob của phản hồi `responseType: 'blob'` thành tệp tải xuống. */
export function saveResponseBlob(response: AxiosResponse<Blob>, fallbackName: string): string {
  const name = filenameFromDisposition(response.headers['content-disposition'], fallbackName);
  const url = URL.createObjectURL(response.data);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  return name;
}

/** Với `responseType: 'blob'` thân lỗi cũng là Blob: đọc lại thành đối tượng JSON để `apiError` dùng được. */
export async function unwrapBlobError(err: any): Promise<any> {
  const data = err?.response?.data;
  if (data instanceof Blob) {
    try {
      err.response.data = JSON.parse(await data.text());
    } catch {
      err.response.data = undefined;
    }
  }
  return err;
}
