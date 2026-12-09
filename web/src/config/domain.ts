// Hằng số miền bài toán, khớp `co2.domain.AOI` của backend (west, south, east, north).
// AOI mặc định = Việt Nam + vùng đệm. Đổi AOI ở backend thì phải đổi ở đây.
export const AOI = { min_lon: 100.0, min_lat: 5.0, max_lon: 118.0, max_lat: 25.0 } as const;

// Tâm và mức zoom để bản đồ ôm trọn AOI.
export const AOI_CENTER: [number, number] = [
  (AOI.min_lon + AOI.max_lon) / 2,
  (AOI.min_lat + AOI.max_lat) / 2,
];
export const AOI_ZOOM = 4.8;

// Khu vực nghiên cứu mặc định: Tỉnh Quảng Ninh (`maTinh` 225 trong `GET /boundaries/provinces`).
// Đây là bộ lọc mặc định của Explorer (lọc theo ranh giới, không phải bbox); AOI thu nhận dữ liệu của
// backend vẫn là Việt Nam + vùng đệm.
export const STUDY_PROVINCE = '225';
