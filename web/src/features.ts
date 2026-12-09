// Cờ bật/tắt các màn hình giai đoạn sau. Tắt = ẩn menu/route/nút và không gọi API tương ứng.
// Mã của các màn hình này vẫn nằm trong repo; mỗi cờ trỏ tới việc làm lại ở docs/task_checklist.md (mục U-4).
export const FEATURES = {
  // U4.1 xong: Trạm quan trắc (danh mục Postgres + số đo Parquet qua /stations).
  stations: true,
  // U4.2 đang làm (2026-12-09): Xử lý/nội suy của legacy, backend `co2.analysis` + `/admin/processing/*`,
  // tác vụ chạy tiến trình con cục bộ (chưa qua Airflow). Tác vụ chưa port trả 501 (xem co2.analysis.jobs).
  processing: true,
  // TODO(U4.3): Publish (PublishModal, lớp raster nền GeoNode) – phụ thuộc B (M5) và C (M7).
  publish: false,
  // TODO(U4.4): Cấu hình tham số – phụ thuộc F (lưu tham số ở đâu, cảnh báo đổi params_hash).
  settings: false,
} as const;
