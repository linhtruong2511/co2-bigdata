import type { ISatelliteTimelineItem } from '../types/co2.ts';

export interface Period {
  year: number;
  /** "01".."12", "all" hoặc "Q1".."Q4" */
  month: string;
}

const QUARTER_MONTHS: Record<string, string[]> = {
  Q1: ['01', '02', '03'],
  Q2: ['04', '05', '06'],
  Q3: ['07', '08', '09'],
  Q4: ['10', '11', '12'],
};

const pad = (m: string | number): string => String(m).padStart(2, '0');

/** Năm → các tháng ("01".."12", sắp tăng) có dữ liệu của các nguồn đang chọn. */
export function monthsByYear(
  timeline: ISatelliteTimelineItem[],
  satellites: string[],
): Map<number, string[]> {
  const active = satellites.length > 0 ? satellites : ['OCO2'];
  const acc = new Map<number, Set<string>>();
  for (const item of timeline) {
    if (!active.includes(item.satellite)) continue;
    const set = acc.get(item.year) ?? new Set<string>();
    item.months.forEach((m) => set.add(pad(m)));
    acc.set(item.year, set);
  }
  const out = new Map<number, string[]>();
  for (const [year, set] of acc) if (set.size > 0) out.set(year, [...set].sort());
  return out;
}

/**
 * Đưa kỳ quan sát (năm, tháng/quý/cả năm) về một kỳ có dữ liệu của các nguồn đang chọn.
 *
 * - Kỳ còn hợp lệ → giữ nguyên.
 * - Năm có dữ liệu nhưng tháng thì không → tháng gần nhất trong năm đó (cách đều thì lấy tháng sau).
 * - Năm không có dữ liệu → năm mới nhất của nguồn; `all`/quý hợp lệ được giữ, còn lại lấy tháng mới nhất.
 * - Không có dữ liệu nào (timeline rỗng) → giữ nguyên.
 */
export function clampPeriod(
  timeline: ISatelliteTimelineItem[] | undefined,
  satellites: string[],
  year: number,
  month: string,
): Period {
  if (!timeline || timeline.length === 0) return { year, month };
  const byYear = monthsByYear(timeline, satellites);
  if (byYear.size === 0) return { year, month };

  let targetYear = year;
  let forceLatest = false;
  if (!byYear.has(year)) {
    targetYear = Math.max(...byYear.keys());
    forceLatest = true;
  }
  const months = byYear.get(targetYear)!;
  const latest = months[months.length - 1];

  if (month === 'all') return { year: targetYear, month };

  const quarter = QUARTER_MONTHS[month];
  if (quarter) {
    if (quarter.some((m) => months.includes(m))) return { year: targetYear, month };
    return { year: targetYear, month: latest };
  }

  const wanted = pad(month);
  if (!forceLatest && months.includes(wanted)) return { year: targetYear, month: wanted };
  if (forceLatest) return { year: targetYear, month: latest };

  const wantedNum = parseInt(wanted, 10);
  if (Number.isNaN(wantedNum)) return { year: targetYear, month: 'all' };
  let best = months[0];
  for (const m of months) {
    const dBest = Math.abs(parseInt(best, 10) - wantedNum);
    const d = Math.abs(parseInt(m, 10) - wantedNum);
    if (d <= dBest) best = m; // cách đều: lấy tháng sau (months đã tăng dần)
  }
  return { year: targetYear, month: best };
}
