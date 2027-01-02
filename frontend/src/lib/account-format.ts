/** One way to write money, percentages and dates on account surfaces. */

const UNKNOWN = "—";

export type UsdOptions = {
  /** Two decimals. */
  cents?: boolean;
  /**
   * The price of one share or coin: cents from $1 up, and below $1 four
   * significant digits, so a coin worth a fraction of a cent (SHIB is about
   * $0.00001) never reads as $0.00.
   */
  price?: boolean;
};

const PRICE_SIGNIFICANT_DIGITS = 4;

export function usd(value: number | null | undefined, opts: UsdOptions = {}): string {
  if (value == null || !Number.isFinite(value)) return UNKNOWN;
  const abs = Math.abs(value);
  const text = opts.price && abs > 0 && abs < 1 ? smallPrice(abs) : wholeOrCents(abs, opts.cents || opts.price);
  const isZero = Number(text.replaceAll(",", "")) === 0;
  return `${value < 0 && !isZero ? "−" : ""}$${text}`;
}

function wholeOrCents(abs: number, cents: boolean | undefined): string {
  const digits = cents ? 2 : 0;
  return abs.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** 0.5 → "0.50", 0.17344 → "0.1734", 0.0000123456 → "0.00001235". Never exponent notation. */
function smallPrice(abs: number): string {
  const text = abs.toLocaleString("en-US", { maximumSignificantDigits: PRICE_SIGNIFICANT_DIGITS });
  const decimals = text.split(".")[1]?.length ?? 0;
  return decimals >= 2 ? text : wholeOrCents(Number(text), true);
}

/**
 * How many shares or coins. Shares keep up to 4 decimals; a coin keeps up to 8,
 * because 0.00012345 BTC is a real holding. Trailing zeros are dropped.
 */
export function quantity(value: number | null | undefined, opts: { crypto?: boolean } = {}): string {
  if (value == null || !Number.isFinite(value)) return UNKNOWN;
  return value.toLocaleString("en-US", { maximumFractionDigits: opts.crypto ? 8 : 4 });
}

/** With an explicit + or −, so direction never depends on colour. */
export function signedUsd(value: number | null | undefined, opts: UsdOptions = {}): string {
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

const yearIn = (at: Date, timeZone?: string) =>
  at.toLocaleDateString("en-US", { year: "numeric", timeZone });

/** The year as the date is written, next to the reader's own: on 31 December in
 *  Los Angeles it is already next year in UTC. */
const yearIfAnother = (at: Date, timeZone?: string) =>
  yearIn(at, timeZone) === yearIn(new Date()) ? undefined : ("numeric" as const);

/** A plain calendar date (YYYY-MM-DD) without shifting it by the time zone. */
export function day(iso: string | null | undefined): string {
  if (!iso) return UNKNOWN;
  const timeZone = iso.length === 10 ? "UTC" : undefined;
  const at = new Date(timeZone ? `${iso}T12:00:00Z` : iso);
  if (Number.isNaN(at.getTime())) return UNKNOWN;
  return at.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: yearIfAnother(at, timeZone),
    timeZone,
  });
}

/** A quote's moment in New York time, where the exchange is. */
export function newYorkTime(iso: string): string | null {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  const timeZone = "America/New_York";
  const text = at.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    year: yearIfAnother(at, timeZone),
    hour: "numeric",
    minute: "2-digit",
    timeZone,
  });
  return `${text} ET`;
}
