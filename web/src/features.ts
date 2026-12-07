// Cờ bật/tắt các màn hình giai đoạn sau. Tắt = ẩn menu/route/nút và không gọi API tương ứng.
// Mã của các màn hình này vẫn nằm trong repo; mỗi cờ trỏ tới việc làm lại ở docs/task_checklist.md (mục U-4).
export const FEATURES = {
  // TODO(U4.1): Trạm quan trắc – phụ thuộc quyết định mục G (nguồn, chỉ tiêu, nơi lưu) và endpoint /stations.
  stations: false,
  // TODO(U4.2): Xử lý/nội suy – phụ thuộc F (ai làm nội suy) và B (M5); job nên chạy qua Airflow.
  processing: false,
  // TODO(U4.3): Publish (PublishModal, lớp raster nền GeoNode) – phụ thuộc B (M5) và C (M7).
  publish: false,
  // TODO(U4.4): Cấu hình tham số – phụ thuộc F (lưu tham số ở đâu, cảnh báo đổi params_hash).
  settings: false,
} as const;
