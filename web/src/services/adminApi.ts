// API quản trị (backend: co2.api.pipelines). Trình duyệt không gọi thẳng Airflow: mọi thứ đi qua API của ta.
import axios from 'axios';
import type {
  IOverview,
  IPage,
  IPartitionTree,
  IProcessingRun,
  IRawFile,
  IRawFilesQuery,
  IRunsQuery,
  IServiceStatus,
} from '../types/admin.ts';
import type {
  IPipeline,
  IPipelineRun,
  IPipelineRunDetail,
  IPipelineRunsPage,
  IRunRequest,
} from '../types/pipeline.ts';
import { API_BASE } from './apiBase.ts';
import { attachAuth } from './http.ts';

const api = attachAuth(axios.create({ baseURL: API_BASE, timeout: 30000 }));

// `run_id` thật có '+' và ':' (manual__2026-12-07T08:55:53+00:00): phải mã hóa khi đưa vào đường dẫn
const seg = encodeURIComponent;

export const pipelineService = {
  async list(): Promise<IPipeline[]> {
    const { data } = await api.get<IPipeline[]>('/admin/pipelines');
    return data;
  },

  async listRuns(dagId: string, limit = 20, offset = 0): Promise<IPipelineRunsPage> {
    const { data } = await api.get<IPipelineRunsPage>(`/admin/pipelines/${seg(dagId)}/runs`, {
      params: { limit, offset },
    });
    return data;
  },

  async getRun(dagId: string, runId: string): Promise<IPipelineRunDetail> {
    const { data } = await api.get<IPipelineRunDetail>(
      `/admin/pipelines/${seg(dagId)}/runs/${seg(runId)}`,
    );
    return data;
  },

  /** Xếp một run vào hàng đợi (202). Tham số sai → 422 kèm lý do. */
  async trigger(dagId: string, body: IRunRequest): Promise<IPipelineRun> {
    const { data } = await api.post<IPipelineRun>(`/admin/pipelines/${seg(dagId)}/runs`, body);
    return data;
  },

  async setPaused(dagId: string, paused: boolean): Promise<IPipeline> {
    const { data } = await api.patch<IPipeline>(`/admin/pipelines/${seg(dagId)}`, {
      is_paused: paused,
    });
    return data;
  },
};

export const adminService = {
  async overview(): Promise<IOverview> {
    return (await api.get<IOverview>('/admin/overview')).data;
  },
  async services(): Promise<IServiceStatus[]> {
    return (await api.get<IServiceStatus[]>('/admin/services')).data;
  },
  async rawFiles(params: IRawFilesQuery): Promise<IPage<IRawFile>> {
    return (await api.get<IPage<IRawFile>>('/admin/raw-files', { params })).data;
  },
  async partitions(): Promise<IPartitionTree> {
    return (await api.get<IPartitionTree>('/admin/partitions')).data;
  },
  async processingRuns(params: IRunsQuery): Promise<IPage<IProcessingRun>> {
    return (await api.get<IPage<IProcessingRun>>('/admin/processing-runs', { params })).data;
  },
};

/** Lỗi API → thông báo tiếng Việt (detail là chuỗi hoặc danh sách lỗi của FastAPI). */
export function apiError(err: any): string {
  const status = err?.response?.status;
  const d = err?.response?.data?.detail;
  if (!err?.response) return 'Không kết nối được máy chủ.';
  if (Array.isArray(d)) return d.map((x: any) => x?.msg || JSON.stringify(x)).join('; ');
  if (typeof d === 'string') return d;
  return `Lỗi ${status ?? ''}`.trim();
}
