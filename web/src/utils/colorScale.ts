/**
 * Tiện ích tính toán dải màu nồng độ XCO2 (ppm) cho WebGL Deck.gl & SVG / HTML Legend.
 * Phạm vi tiêu chuẩn: 395 ppm - 435 ppm
 * - < 412 ppm: Xanh lục mát (Vùng tự nhiên / hấp thụ CO2 tốt)
 * - 412 - 420 ppm: Vàng hổ phách (Nền khí quyển toàn cầu trung bình)
 * - > 420 ppm: Cam - Đỏ tươi (Điểm nóng công nghiệp / đô thị phát thải cao)
 */

export const XCO2_MIN = 395;
export const XCO2_MAX = 435;

export interface ColorStop {
  ppm: number;
  hex: string;
  rgba: [number, number, number, number];
  label: string;
  description: string;
}

export const COLOR_STOPS: ColorStop[] = [
  { ppm: 395, hex: '#10b981', rgba: [16, 185, 129, 195], label: '< 400', description: 'Rất thấp / Rừng rậm & đại dương' },
  { ppm: 406, hex: '#22c55e', rgba: [34, 197, 94, 200], label: '406', description: 'Thấp / Tự nhiên sinh thái' },
  { ppm: 412, hex: '#84cc16', rgba: [132, 204, 22, 205], label: '412', description: 'Ngưỡng chuyển tiếp tự nhiên' },
  { ppm: 416, hex: '#eab308', rgba: [234, 179, 8, 210], label: '416', description: 'Nền trung bình toàn cầu' },
  { ppm: 420, hex: '#f97316', rgba: [249, 115, 22, 215], label: '420', description: 'Gia tăng / Đô thị vừa' },
  { ppm: 428, hex: '#ef4444', rgba: [239, 68, 68, 220], label: '428', description: 'Cao / Đô thị lớn & nhiệt điện' },
  { ppm: 435, hex: '#b91c1c', rgba: [185, 28, 28, 230], label: '> 430', description: 'Rất cao / Điểm nóng phát thải cực đại' },
];

/**
 * 6 dải màu RGB cho Deck.gl HeatmapLayer
 */
export const HEATMAP_COLOR_RANGE: [number, number, number][] = [
  [34, 197, 94],   // 0: Green (Thấp)
  [132, 204, 22],  // 1: Lime
  [234, 179, 8],   // 2: Amber (Trung bình)
  [249, 115, 22],  // 3: Orange (Khá cao)
  [239, 68, 68],   // 4: Red (Cao)
  [185, 28, 28],   // 5: Dark Red (Rất cao)
];

/**
 * Nội suy tuyến tính giá trị giữa 2 số
 */
function lerp(start: number, end: number, t: number): number {
  return start + (end - start) * t;
}

/**
 * Lấy mã màu RGBA [R, G, B, A] cho nồng độ XCO2 cụ thể.
 * @param xco2 Giá trị nồng độ tính bằng ppm
 * @param customAlpha Độ mờ tùy chọn (0 - 255)
 */
export function getXco2Color(xco2: number, customAlpha?: number): [number, number, number, number] {
  if (isNaN(xco2) || xco2 === null || xco2 === undefined) {
    return [156, 163, 175, customAlpha ?? 180]; // Màu xám mặc định cho NaN
  }

  // Dưới ngưỡng chặn dưới
  if (xco2 <= COLOR_STOPS[0].ppm) {
    const c = COLOR_STOPS[0].rgba;
    return [c[0], c[1], c[2], customAlpha ?? c[3]];
  }

  // Trên ngưỡng chặn trên
  const lastIndex = COLOR_STOPS.length - 1;
  if (xco2 >= COLOR_STOPS[lastIndex].ppm) {
    const c = COLOR_STOPS[lastIndex].rgba;
    return [c[0], c[1], c[2], customAlpha ?? c[3]];
  }

  // Tìm khoảng chặn chứa xco2
  for (let i = 0; i < lastIndex; i++) {
    const stopA = COLOR_STOPS[i];
    const stopB = COLOR_STOPS[i + 1];

    if (xco2 >= stopA.ppm && xco2 <= stopB.ppm) {
      const span = stopB.ppm - stopA.ppm;
      const t = span === 0 ? 0 : Math.max(0, Math.min(1, (xco2 - stopA.ppm) / span));

      const r = Math.round(lerp(stopA.rgba[0], stopB.rgba[0], t));
      const g = Math.round(lerp(stopA.rgba[1], stopB.rgba[1], t));
      const b = Math.round(lerp(stopA.rgba[2], stopB.rgba[2], t));
      const a = customAlpha ?? Math.round(lerp(stopA.rgba[3], stopB.rgba[3], t));

      return [r, g, b, a];
    }
  }

  // Fallback an toàn
  return [234, 179, 8, customAlpha ?? 210];
}

/**
 * Chuyển đổi mã màu RGBA sang chuỗi Hex "#RRGGBB"
 */
export function getColorHex(xco2: number): string {
  const [r, g, b] = getXco2Color(xco2);
  const toHex = (n: number) => n.toString(16).padStart(2, '0');
  return `#${toHex(r)}${toHex(g)}${toHex(b)}`;
}

/**
 * Trả về chuỗi CSS linear-gradient đầy đủ cho Color Bar
 */
export function getColorScaleGradientCss(): string {
  const stops = COLOR_STOPS.map((stop) => {
    const percent = Math.round(((stop.ppm - XCO2_MIN) / (XCO2_MAX - XCO2_MIN)) * 100);
    return `${stop.hex} ${percent}%`;
  });
  return `linear-gradient(to right, ${stops.join(', ')})`;
}

/**
 * Phân loại mức độ nồng độ XCO2 phục vụ hiển thị nhãn và badge
 */
export function getXco2Category(xco2: number): {
  level: 'low' | 'moderate' | 'high';
  title: string;
  badgeClass: string;
  dotColor: string;
} {
  if (xco2 < 412) {
    return {
      level: 'low',
      title: 'Tự nhiên / Thấp',
      badgeClass: 'bg-emerald-50 text-emerald-700 border-emerald-200',
      dotColor: '#22c55e',
    };
  }
  if (xco2 <= 420) {
    return {
      level: 'moderate',
      title: 'Trung bình',
      badgeClass: 'bg-amber-50 text-amber-700 border-amber-200',
      dotColor: '#eab308',
    };
  }
  return {
    level: 'high',
    title: 'Cao / Phát thải lớn',
    badgeClass: 'bg-red-50 text-red-700 border-red-200',
    dotColor: '#ef4444',
  };
}
