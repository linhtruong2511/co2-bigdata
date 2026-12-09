import axios from 'axios';
import type {
  IJob,
  IInputFile,
  IMethodsResponse,
  IModelMeta,
  IProcessingOverview,
  IRegionPreset,
  IRegionPreview,
  IStationInventory,
  JobType,
  RegionSpec,
} from '../types/processing.ts';

import { API_BASE } from './apiBase.ts';
import { saveResponseBlob, unwrapBlobError } from './download.ts';
import { attachAuth } from './http.ts';

export const PROCESSING_BASE = `${API_BASE}/admin/processing`;

const api = attachAuth(
  axios.create({
    baseURL: PROCESSING_BASE,
    timeout: 120000,
  }),
);

export function apiError(err: any): string {
  const d = err?.response?.data?.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map((x: any) => x?.msg || JSON.stringify(x)).join('; ');
  return err?.message || 'Lỗi không xác định';
}

// File kết quả của tác vụ cần đăng nhập: `<a href>`/`<img src>` không gửi được header Authorization,
// nên tải bằng axios (có token) thành blob; xem `fetchJobFile` / `downloadJobFile` bên dưới.

export const processingService = {
  getOverview: (): Promise<IProcessingOverview> => api.get('/overview').then((r) => r.data),

  listInputs: (kind: string): Promise<IInputFile[]> => api.get(`/inputs/${kind}`).then((r) => r.data),

  uploadInputs: (kind: string, files: File[], onProgress?: (pct: number) => void) => {
    const fd = new FormData();
    files.forEach((f) => fd.append('files', f));
    return api
      .post(`/inputs/${kind}`, fd, {
        timeout: 0,
        onUploadProgress: (e) => {
          if (onProgress && e.total) onProgress(Math.round((e.loaded / e.total) * 100));
        },
      })
      .then((r) => r.data as { saved: string[]; files: IInputFile[] });
  },

  deleteInput: (kind: string, name: string) =>
    api.delete(`/inputs/${kind}/${encodeURIComponent(name)}`).then((r) => r.data),

  getStations: (source: string): Promise<IStationInventory[]> =>
    api.get('/stations', { params: { source } }).then((r) => r.data),

  getRegions: (): Promise<IRegionPreset[]> => api.get('/regions').then((r) => r.data),

  previewRegion: (spec: RegionSpec): Promise<IRegionPreview> =>
    api.post('/regions/preview', spec ?? {}).then((r) => r.data),

  getMethods: (): Promise<IMethodsResponse> => api.get('/methods').then((r) => r.data),

  submitJob: (type: JobType, params: Record<string, any>): Promise<IJob> =>
    api.post(`/jobs/${type}`, params).then((r) => r.data),

  listJobs: (jobType?: JobType): Promise<IJob[]> =>
    api.get('/jobs', { params: jobType ? { job_type: jobType } : {} }).then((r) => r.data),

  getJob: (id: string): Promise<IJob> => api.get(`/jobs/${id}`).then((r) => r.data),

  getJobLog: (id: string): Promise<string> => api.get(`/jobs/${id}/log`).then((r) => r.data.log as string),

  getJobJson: (id: string, name: string): Promise<any> =>
    api.get(`/jobs/${id}/files/${encodeURIComponent(name)}`).then((r) => r.data),

  cancelJob: (id: string): Promise<IJob> => api.post(`/jobs/${id}/cancel`).then((r) => r.data),

  deleteJob: (id: string) => api.delete(`/jobs/${id}`).then((r) => r.data),

  listModels: (task?: string): Promise<IModelMeta[]> =>
    api.get('/models', { params: task ? { task } : {} }).then((r) => r.data),

  deleteModel: (id: string) => api.delete(`/models/${encodeURIComponent(id)}`).then((r) => r.data),
};

async function getJobFile(jobId: string, name: string) {
  try {
    return await api.get<Blob>(`/jobs/${encodeURIComponent(jobId)}/files/${encodeURIComponent(name)}`, {
      responseType: 'blob',
      timeout: 0,
    });
  } catch (e) {
    throw await unwrapBlobError(e);
  }
}

/** Tải một file kết quả của tác vụ (ảnh, CSV, GeoTIFF…) thành Blob, có kèm token đăng nhập. */
export async function fetchJobFile(jobId: string, name: string): Promise<Blob> {
  return (await getJobFile(jobId, name)).data;
}

/** Tải file kết quả về máy (lưu blob thành tệp). */
export async function downloadJobFile(jobId: string, name: string): Promise<void> {
  saveResponseBlob(await getJobFile(jobId, name), name);
}
