// Sản phẩm bản đồ của M5, khớp `co2/api/products.py`.

export interface IProduct {
  id: number;
  product_type: string;
  time: string; // YYYY-MM-DD (tháng: ngày đầu tháng)
  resolution_deg: number | null;
  model_name: string;
  model_version: string;
  object_key: string;
  source: string | null;
  stats: Record<string, unknown> | null;
  publish_status: string;
}

export interface IProductPage {
  total: number;
  items: IProduct[];
}

/** Lưới nội suy dạng cột (cùng quy ước hình học với `IGridSlice`: i từ nam, j từ tây, lat_min/lon_min là cạnh ô (0, 0)). */
export interface IProductMap {
  product: IProduct;
  unc_product_id: number | null;
  lat_min: number;
  lon_min: number;
  res: number;
  n_lat: number;
  n_lon: number;
  vars: ('xco2' | 'xco2_unc')[];
  n_cells: number;
  cells: { i: number[]; j: number[] } & Partial<Record<'xco2' | 'xco2_unc', (number | null)[]>>;
}
