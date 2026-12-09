// Luật của form kích hoạt run (U2.19). Phản chiếu co2.run_params ở backend (nguồn sự thật): backend vẫn kiểm
// lại và trả 422, nên đây chỉ để báo sớm và cảnh báo, không phải hàng rào an toàn.
import type { IRunRequest } from '../types/pipeline.ts';
import { SOURCE_IDS, sourceInfo } from '../config/sources.ts';

export const MAX_LOOKBACK_DAYS = 366; // khớp co2.run_params.MAX_LOOKBACK_DAYS
export const INGEST_DAG = 'dag_ingest_sources'; // trước đây dag_ingest_oco2: một DAG, chọn nguồn bằng tham số `source`
export const PROCESS_DAG = 'dag_process_xco2';
export const PROCESS_ALL = 'all'; // khớp co2.run_params.PROCESS_ALL

/** Nguồn chọn được: thu nhận nhận từng nguồn; xử lý nhận thêm `all` (mặc định). Chuỗi rỗng = để DAG dùng mặc định. */
export const sourceChoices = (dagId: string): string[] => (dagId === PROCESS_DAG ? [PROCESS_ALL, ...SOURCE_IDS] : SOURCE_IDS);
/** Nguồn mà DAG sẽ dùng khi form để trống `source` (khớp `Param` mặc định trong dags/). */
export const defaultSource = (dagId: string): string => (dagId === PROCESS_DAG ? PROCESS_ALL : 'oco2');

/** Giá trị thô của form (chuỗi, để người dùng gõ dở vẫn giữ được). */
export interface IRunForm {
  source: string;
  start: string;
  end: string;
  lookback: string;
  retryRejected: boolean;
  force: boolean;
}

export const EMPTY_FORM: IRunForm = { source: '', start: '', end: '', lookback: '', retryRejected: false, force: false };

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const isDay = (s: string) => DAY.test(s) && !Number.isNaN(Date.parse(`${s}T00:00:00Z`));

export function formErrors(dagId: string, f: IRunForm): string[] {
  const errs: string[] = [];
  if (f.source && !sourceChoices(dagId).includes(f.source)) errs.push(`source ${f.source} không hợp lệ`);
  if (f.start && !isDay(f.start)) errs.push('start không phải ngày YYYY-MM-DD');
  if (f.end && !isDay(f.end)) errs.push('end không phải ngày YYYY-MM-DD');
  if (isDay(f.start) && isDay(f.end) && f.start > f.end) errs.push(`start ${f.start} sau end ${f.end}`);
  if (dagId === PROCESS_DAG && f.force && !f.start) {
    errs.push('force=true phải kèm start (và nên kèm end) để không xử lý lại cả kho');
  }
  if (dagId === INGEST_DAG && f.lookback !== '') {
    const n = Number(f.lookback);
    if (!Number.isInteger(n) || n < 0 || n > MAX_LOOKBACK_DAYS) {
      errs.push(`lookback_days phải là số nguyên 0..${MAX_LOOKBACK_DAYS} (backfill dài hơn thì dùng start)`);
    }
  }
  return errs;
}

/** Chỉ đưa vào thân yêu cầu những gì người dùng đã điền: trường bỏ trống để DAG dùng mặc định. */
export function buildRequest(dagId: string, f: IRunForm): IRunRequest {
  const body: IRunRequest = {};
  if (f.source) body.source = f.source;
  if (f.start) body.start = f.start;
  if (f.end) body.end = f.end;
  if (dagId === INGEST_DAG) {
    if (f.lookback !== '') body.lookback_days = Number(f.lookback);
    if (f.retryRejected) body.retry_rejected = true;
  } else if (f.force) {
    body.force = true;
  }
  return body;
}

/** Số ngày (gồm cả hai đầu) trong khoảng start..end; null nếu thiếu start hoặc sai. `end` trống = hôm nay (UTC). */
export function daysInWindow(f: IRunForm, today = new Date()): number | null {
  if (!isDay(f.start)) return null;
  const end = f.end || today.toISOString().slice(0, 10);
  if (!isDay(end) || f.start > end) return null;
  return Math.round((Date.parse(`${end}T00:00:00Z`) - Date.parse(`${f.start}T00:00:00Z`)) / 86_400_000) + 1;
}

/** Cảnh báo (không chặn) trước khi bấm chạy. */
export function formWarnings(dagId: string, f: IRunForm, today = new Date()): string[] {
  const warns: string[] = [];
  const days = daysInWindow(f, today);
  const source = f.source || defaultSource(dagId);
  const info = sourceInfo(source);
  if (dagId === INGEST_DAG) {
    if (f.start) {
      const rate =
        source === 'era5'
          ? 'CDS gom theo tháng và xếp hàng chậm: có thể mất vài phút đến vài chục phút mỗi tháng'
          : source === 'gosat2'
            ? 'tệp ~2,6 MB/tệp từ máy chủ NIES, nhanh hơn NASA nhiều'
            : '~4 phút/tệp từ NASA';
      warns.push(
        days
          ? `Có start nên đây là backfill: có thể tải tới ~${days} tệp (mỗi ngày một tệp; ${rate}).`
          : `Có start nên đây là backfill: mỗi ngày một tệp; ${rate}.`,
      );
    }
    if (source === 'gosat2') warns.push('GOSAT-2: cần GOSAT2_USER/GOSAT2_PASSWORD (tài khoản NIES) trong .env của Airflow; mặc định tải phiên bản 0230.');
    if (source === 'era5') {
      warns.push('ERA5: cần CDSAPI_KEY trong .env của Airflow và đã chấp nhận license dataset trên trang CDS; ngày mới nhất bị cắt theo độ trễ ~6 ngày.');
    }
    if (info?.kind === 'sounding' && info.provider === 'NASA Earthdata') {
      warns.push(`${info.label}: dùng chung tài khoản và pool nasa_earthdata (1 slot) với OCO-2/ACOS/OCO-3, nên các run NASA chạy lần lượt.`);
    }
    if (f.retryRejected) {
      warns.push('retry_rejected: tải lại cả tệp từng bị REJECTED (hỏng ở nguồn nên thường vẫn hỏng).');
    }
  }
  if (dagId === PROCESS_DAG) {
    if (f.force) {
      warns.push(
        `force: xử lý lại cả tệp đã xong${days ? ` trong ${days} ngày` : ''}, ghi đè lưới ngày và sounding của các ngày đó.`,
      );
    }
    if (source === 'era5') warns.push('ERA5 chỉ ghi lưới phụ trợ ngày (grid_aux), không có sounding và lưới tháng.');
    warns.push(
      'Không có tham số QC/AOI/độ phân giải trong form này: đổi chúng ở mã (co2.processing.params) làm đổi params_hash nên MỌI tệp bị coi là chưa xử lý và chạy lại toàn bộ.',
    );
  }
  return warns;
}
