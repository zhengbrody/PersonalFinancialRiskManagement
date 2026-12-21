import { day } from "@/lib/account-format";
import type { AccountOverview, GapReason } from "@/lib/account-schemas";
import { cryptoLabel, everyHolding, isCryptoPair, tickerLabel } from "@/lib/crypto-assets";

type Position = AccountOverview["positions"][number];

/**
 * "AAPL260116C00150000" reads as "AAPL $150 call, Jan 16"; "BTC-USD" reads as
 * "Bitcoin (BTC)". Anything else is its ticker. Used where only a ticker is
 * known (gaps, the parts of a price move).
 */
export function holdingName(ticker: string): string {
  if (isCryptoPair(ticker)) return tickerLabel(ticker);
  const m = /^([A-Z.]{1,6})(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/.exec(ticker);
  if (!m) return ticker;
  const [, symbol, yy, mm, dd, side, strike] = m;
  return `${symbol} $${Number(strike) / 1000} ${side === "C" ? "call" : "put"}, ${day(`20${yy}-${mm}-${dd}`)}`;
}

/** A coin, by what the server says or by its pair. A bare "BTC" is the fund. */
export function isCryptoPosition(p: Pick<Position, "ticker" | "asset_class">): boolean {
  return p.asset_class === "crypto" || isCryptoPair(p.ticker);
}

/** The name a listed holding goes by: the server's coin name when it sends one. */
export function positionName(p: Position): string {
  if (p.display_name && p.display_symbol) {
    return cryptoLabel({ name: p.display_name, coin: p.display_symbol });
  }
  return holdingName(p.ticker);
}

/** What a price move covers: a coin moves with the stocks when it is valued.
 *  An unsupported or unpriced coin is a named gap and is not in the move. */
export function moveSubject(
  positions: readonly Pick<Position, "ticker" | "asset_class" | "gap" | "market_value">[] | undefined,
): {
  /** "stocks" or "stocks and coins" */
  short: string;
  /** "every stock and fund" or "every stock, fund and coin" */
  every: string;
  /** "stocks and funds" or "stocks, funds and coins" */
  plural: string;
} {
  const coin = (positions ?? []).some((p) => isCryptoPosition(p) && !p.gap && p.market_value != null);
  return {
    short: coin ? "stocks and coins" : "stocks",
    every: everyHolding(coin),
    plural: coin ? "stocks, funds and coins" : "stocks and funds",
  };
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
