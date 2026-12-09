// Bảng nguồn dữ liệu dùng chung cho giao diện (nhãn, cơ quan, màu), khớp `co2.domain.SOURCES` của backend.
// Thêm nguồn mới: thêm một dòng ở đây (cùng khóa với backend) thay vì cứng nhãn ở từng màn hình.

export type SourceKind = 'sounding' | 'aux';

export interface ISourceInfo {
  /** Khóa chữ thường, khớp `source` của API và `raw_files.source`. */
  id: string;
  label: string;
  agency: string;
  /** sounding: điểm đo XCO2 vệ tinh (có lưới XCO2); aux: dữ liệu phụ trợ dạng lưới (ERA5). */
  kind: SourceKind;
  /** Màu chuỗi/đường trên biểu đồ. */
  color: string;
  /** Pool Airflow của nhà cung cấp (khớp deploy/airflow/init.sh), để hiển thị cảnh báo. */
  provider: string;
}

export const SOURCES: readonly ISourceInfo[] = [
  { id: 'oco2', label: 'OCO-2', agency: 'NASA', kind: 'sounding', color: '#059669', provider: 'NASA Earthdata' },
  { id: 'gosat2', label: 'GOSAT-2', agency: 'JAXA/NIES', kind: 'sounding', color: '#d97706', provider: 'NIES SFTP' },
  { id: 'acos', label: 'ACOS GOSAT', agency: 'NASA', kind: 'sounding', color: '#0284c7', provider: 'NASA Earthdata' },
  { id: 'oco3', label: 'OCO-3', agency: 'NASA', kind: 'sounding', color: '#7c3aed', provider: 'NASA Earthdata' },
  { id: 'era5', label: 'ERA5', agency: 'ECMWF', kind: 'aux', color: '#64748b', provider: 'Copernicus CDS' },
] as const;

export const SOUNDING_SOURCES = SOURCES.filter((s) => s.kind === 'sounding');
export const SOURCE_IDS = SOURCES.map((s) => s.id);
export const SOUNDING_IDS = SOUNDING_SOURCES.map((s) => s.id);

const BY_ID = new Map(SOURCES.map((s) => [s.id, s]));

/**
 * Tra nguồn theo tên tùy ý: `oco2`, `OCO2`, `OCO-2`, `GOSAT-2`... (bỏ ký tự không phải chữ/số, chữ thường).
 * `gosat` trơn (tên cũ của tệp GOSAT-2 trong kho Parquet) quy về `gosat2`. Không biết thì trả `undefined`.
 */
export function sourceInfo(name: string | null | undefined): ISourceInfo | undefined {
  if (!name) return undefined;
  const key = name.toLowerCase().replace(/[^a-z0-9]/g, '');
  return BY_ID.get(key === 'gosat' ? 'gosat2' : key);
}

/** Nhãn ngắn ("OCO-2"); nguồn lạ hiện theo tên gốc. */
export const sourceLabel = (name: string): string => sourceInfo(name)?.label ?? name;
/** Nhãn đầy đủ kèm cơ quan ("OCO-2 (NASA)"); nguồn lạ hiện theo tên gốc. */
export const sourceFullLabel = (name: string): string => {
  const s = sourceInfo(name);
  return s ? `${s.label} (${s.agency})` : name;
};
/** Mô tả các nguồn vệ tinh cho tiêu đề ("NASA OCO-2, ACOS GOSAT, OCO-3 & JAXA GOSAT-2"). */
export const SOUNDING_SUMMARY = SOUNDING_SOURCES.map((s) => s.label).join(', ');
