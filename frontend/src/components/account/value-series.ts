/** Turns recorded account values into what the chart may honestly draw. */

import type { AccountValueHistory } from "@/lib/account-schemas";

const DAY = 86_400_000;
/** Longer than this without a recorded value and the line breaks. */
const MAX_GAP_DAYS = 7;

export type ValuePoint = { at: string; t: number; value: number; flow: number | null };

export const RANGES = [
  { key: "1W", label: "1 week", days: 7 },
  { key: "1M", label: "1 month", days: 30 },
  { key: "3M", label: "3 months", days: 91 },
  { key: "1Y", label: "1 year", days: 365 },
] as const;
export type RangeKey = (typeof RANGES)[number]["key"] | "All";

export function toPoints(history: AccountValueHistory): ValuePoint[] {
  return history.points
    .map((p) => ({
      at: p.at,
      t: new Date(p.at).getTime(),
      value: p.net_equity,
      flow: p.net_flow_usd ?? null,
    }))
    .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.value))
    .sort((a, b) => a.t - b.t);
}

/** The last `key` of recorded time, counted back from the newest value. */
export function inRange(points: ValuePoint[], key: RangeKey): ValuePoint[] {
  const range = RANGES.find((r) => r.key === key);
  if (!range || points.length === 0) return points;
  const start = points[points.length - 1].t - range.days * DAY;
  return points.filter((p) => p.t >= start);
}

/** A range is offered only when the records reach back that far and it holds
 *  at least two values. */
export function coveredRanges(points: ValuePoint[]): RangeKey[] {
  if (points.length < 2) return [];
  const span = points[points.length - 1].t - points[0].t;
  const covered: RangeKey[] = RANGES.filter(
    (r) => span >= r.days * DAY && inRange(points, r.key).length >= 2,
  ).map((r) => r.key);
  return covered.length > 0 ? [...covered, "All"] : [];
}

/** Runs of points close enough to join; a run of one is drawn as a dot. */
export function toSegments(points: ValuePoint[]): ValuePoint[][] {
  const out: ValuePoint[][] = [];
  points.forEach((p, i) => {
    const previous = points[i - 1];
    if (previous && p.t - previous.t <= MAX_GAP_DAYS * DAY) out[out.length - 1].push(p);
    else out.push([p]);
  });
  return out;
}

/** Where the line breaks: the last value before and the first value after. */
export function toGaps(points: ValuePoint[]): { from: string; to: string }[] {
  const runs = toSegments(points);
  return runs.slice(1).map((run, i) => ({ from: runs[i][runs[i].length - 1].at, to: run[0].at }));
}
