// Tiền tố của API M6. Dev: Vite proxy `/api` -> co2.api; Docker: nginx proxy cùng origin.
// Đổi bằng biến VITE_API_BASE khi API nằm ở origin khác (khi đó cần API_CORS_ORIGINS).
export const API_BASE: string = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/+$/, '') || '/api/v1';
