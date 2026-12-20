import { day } from "@/lib/account-format";
import type { AccountOverview, GapReason } from "@/lib/account-schemas";

/** "AAPL260116C00150000" reads as "AAPL $150 call, Jan 16". */
export function holdingName(ticker: string): string {
  const m = /^([A-Z.]{1,6})(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/.exec(ticker);
  if (!m) return ticker;
  const [, symbol, yy, mm, dd, side, strike] = m;
  return `${symbol} $${Number(strike) / 1000} ${side === "C" ? "call" : "put"}, ${day(`20${yy}-${mm}-${dd}`)}`;
}

const GAP_TEXT: Record<GapReason, string> = {
  no_price: "No price found",
  stale_price: "Last price is too old",
  option_unpriced: "No usable option price",
  invalid_quantity: "The quantity does not look right",
  unsupported_asset: "This kind of asset is not supported",
};

export function gapText(reason: GapReason, lastPriceDate?: string | null): string {
  return lastPriceDate ? `${GAP_TEXT[reason]} (${day(lastPriceDate)})` : GAP_TEXT[reason];
}

/** When the prices behind the figures are from. */
export function priceTime(v: AccountOverview["valuation"]): string | null {
  if (v.price_basis === "intraday" && v.quote_time) {
    const at = new Date(v.quote_time);
    if (!Number.isNaN(at.getTime())) {
      const text = at.toLocaleString("en-US", {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
        timeZone: "America/New_York",
      });
      return `Prices from ${text} ET`;
    }
  }
  return v.as_of ? `Closing prices from ${day(v.as_of)}` : null;
}
