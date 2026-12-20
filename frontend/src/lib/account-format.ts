/** One way to write money, percentages and dates on account surfaces. */

const UNKNOWN = "—";

export function usd(value: number | null | undefined, opts: { cents?: boolean } = {}): string {
  if (value == null || !Number.isFinite(value)) return UNKNOWN;
  const digits = opts.cents ? 2 : 0;
  const text = Math.abs(value).toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  const isZero = Number(text.replaceAll(",", "")) === 0;
  return `${value < 0 && !isZero ? "−" : ""}$${text}`;
}

/** With an explicit + or −, so direction never depends on colour. */
export function signedUsd(value: number | null | undefined, opts: { cents?: boolean } = {}): string {
  const text = usd(value, opts);
  const isZero = text === "$0" || text === "$0.00";
  return value != null && value > 0 && !isZero ? `+${text}` : text;
}

/** `value` is a fraction: 0.082 is 8.2%. */
export function pct(value: number | null | undefined, digits = 1): string {
  if (value == null || !Number.isFinite(value)) return UNKNOWN;
  const text = Math.abs(value * 100).toFixed(digits);
  return `${value < 0 && Number(text) !== 0 ? "−" : ""}${text}%`;
}

export function signedPct(value: number | null | undefined, digits = 1): string {
  const text = pct(value, digits);
  return value != null && value > 0 && Number.parseFloat(text) !== 0 ? `+${text}` : text;
}

/** A plain calendar date (YYYY-MM-DD) without shifting it by the time zone. */
export function day(iso: string | null | undefined): string {
  if (!iso) return UNKNOWN;
  const dateOnly = iso.length === 10;
  const at = new Date(dateOnly ? `${iso}T12:00:00Z` : iso);
  if (Number.isNaN(at.getTime())) return UNKNOWN;
  return at.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: at.getUTCFullYear() === new Date().getUTCFullYear() ? undefined : "numeric",
    ...(dateOnly ? { timeZone: "UTC" } : {}),
  });
}
