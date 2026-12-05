/** Cell-level parsers shared by the import engines. Pure, never throw. */

import type { ImportWarning } from "./types";

/**
 * Shares/contracts within this of zero are treated as a closed position.
 * Brokers report fractional shares to 6 decimals, so "sell all" can leave one
 * or two millionths of a share behind. That residue must close the position:
 * dividing the remaining cost by it would produce an absurd per-share cost.
 */
export const EPS = 1e-5;

/**
 * Kill accumulated float drift on running totals without rounding real
 * precision away (fractional shares go to ~6dp; 1e-9 is far below that).
 */
export function tidy(x: number): number {
  if (!Number.isFinite(x) || Math.abs(x) > 1e6) return x;
  const r = Math.round(x * 1e9) / 1e9;
  return r === 0 ? 0 : r;
}

/** `$1,234.50` → 1234.5 · `($345.63)` → -345.63 · blank/garbage → null. */
export function parseMoney(raw: string | undefined): number | null {
  const s = (raw ?? "").trim();
  if (!s) return null;
  const negative = /^\(.*\)$/.test(s) || /^[-−]/.test(s) || /^\$\s*[-−]/.test(s);
  const digits = s.replace(/[$,()\s\-−+]/g, "");
  if (!/^\d*\.?\d+$|^\d+\.$/.test(digits)) return null;
  const n = Number(digits);
  if (!Number.isFinite(n)) return null;
  return negative ? -n : n;
}

/**
 * Quantity cell. Returns the unsigned magnitude plus whether the broker
 * marked it negative (leading minus / parentheses) or with a trailing `S`.
 */
export function parseQuantity(
  raw: string | undefined,
): { value: number; negative: boolean; sFlag: boolean } | null {
  let s = (raw ?? "").trim();
  if (!s) return null;
  let sFlag = false;
  if (/s$/i.test(s)) {
    sFlag = true;
    s = s.slice(0, -1).trim();
  }
  const negative = /^\(.*\)$/.test(s) || /^[-−]/.test(s);
  const digits = s.replace(/[,()\s\-−+]/g, "");
  if (!/^\d*\.?\d+$|^\d+\.$/.test(digits)) return null;
  const n = Number(digits);
  if (!Number.isFinite(n)) return null;
  return { value: n, negative, sFlag };
}

/** `1/5/2026`, `01/05/2026`, `1/5/26` or ISO → `2026-01-05`; else null. */
export function parseDate(raw: string | undefined): string | null {
  const s = (raw ?? "").trim();
  let y: number, m: number, d: number;
  const us = /^(\d{1,2})\/(\d{1,2})\/(\d{2}|\d{4})$/.exec(s);
  const iso = /^(\d{4})-(\d{2})-(\d{2})/.exec(s);
  if (us) {
    m = Number(us[1]);
    d = Number(us[2]);
    y = Number(us[3]);
    if (us[3].length === 2) y += 2000;
  } else if (iso) {
    y = Number(iso[1]);
    m = Number(iso[2]);
    d = Number(iso[3]);
  } else {
    return null;
  }
  if (m < 1 || m > 12 || d < 1 || d > 31 || y < 1970 || y > 2200) return null;
  // A real calendar day: 2/31 is not a date, and must not become one.
  const probe = new Date(Date.UTC(y, m - 1, d));
  if (probe.getUTCMonth() !== m - 1 || probe.getUTCDate() !== d) return null;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${y}-${pad(m)}-${pad(d)}`;
}

/** Local calendar date of `d` as ISO yyyy-mm-dd. */
export function isoDay(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

const TICKER_RE = /^[A-Z][A-Z0-9]{0,9}([.\-][A-Z0-9]{1,4})?$/;

/** Upper-cased exchange ticker, or null when the cell is not one. */
export function parseTicker(raw: string | undefined): string | null {
  const s = (raw ?? "").trim().toUpperCase();
  return TICKER_RE.test(s) ? s : null;
}

/**
 * Aggregates warnings by code so 400 rows with the same problem produce one
 * entry with a count and the affected tickers, in first-seen order.
 */
export class Warnings {
  private readonly order: string[] = [];
  private readonly byCode = new Map<
    string,
    { message: string; count: number; tickers: Set<string> }
  >();

  add(code: string, message: string, ticker?: string | null): void {
    let w = this.byCode.get(code);
    if (!w) {
      w = { message, count: 0, tickers: new Set() };
      this.byCode.set(code, w);
      this.order.push(code);
    }
    w.count += 1;
    if (ticker) w.tickers.add(ticker);
  }

  list(): ImportWarning[] {
    return this.order.map((code) => {
      const w = this.byCode.get(code)!;
      const out: ImportWarning = { code, message: w.message, count: w.count };
      if (w.tickers.size > 0) out.tickers = [...w.tickers].sort();
      return out;
    });
  }
}
