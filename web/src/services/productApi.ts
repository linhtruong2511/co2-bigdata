import axios from 'axios';
import type { IProductMap, IProductPage } from '../types/product.ts';
import { API_BASE } from './apiBase.ts';
import { attachAuth } from './http.ts';

const api = attachAuth(axios.create({ baseURL: API_BASE, timeout: 30000 }));

export const productService = {
  /** Danh mục sản phẩm, tăng dần theo thời gian. */
  async list(params: {
    product_type?: string;
    source?: string;
    start?: string;
    end?: string;
    limit?: number;
  }): Promise<IProductPage> {
    const { data } = await api.get<IProductPage>('/products', { params });
    return data;
  },

  /** Lưới nội suy (và độ bất định) của một sản phẩm XCO₂. */
  async getMap(productId: number): Promise<IProductMap> {
    const { data } = await api.get<IProductMap>(`/products/${productId}/map`);
    return data;
  },
};
