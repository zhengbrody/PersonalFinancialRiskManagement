/**
 * The coins a portfolio can hold, the same list as the server's registry
 * (libs/mindmarket_core/crypto_assets.py). A backend test reads the `pair: "…"`
 * literals below and checks both lists agree, so keep one coin per line in that
 * exact form.
 *
 * A coin is stored under its pair (`BTC-USD`), never the bare coin: `BTC`, `ETH`
 * and `SOL` are also US-listed tickers, and a user can hold both.
 */

export type CryptoAsset = {
  /** Storage key and price symbol, e.g. "BTC-USD". */
  pair: string;
  /** Coin symbol, e.g. "BTC". */
  coin: string;
  /** Plain name, e.g. "Bitcoin". */
  name: string;
};

// prettier-ignore
export const CRYPTO_ASSETS: readonly CryptoAsset[] = [
  { pair: "BTC-USD", coin: "BTC", name: "Bitcoin" },
  { pair: "ETH-USD", coin: "ETH", name: "Ethereum" },
  { pair: "SOL-USD", coin: "SOL", name: "Solana" },
  { pair: "XRP-USD", coin: "XRP", name: "XRP" },
  { pair: "ADA-USD", coin: "ADA", name: "Cardano" },
  { pair: "DOGE-USD", coin: "DOGE", name: "Dogecoin" },
  { pair: "LTC-USD", coin: "LTC", name: "Litecoin" },
  { pair: "AVAX-USD", coin: "AVAX", name: "Avalanche" },
  { pair: "LINK-USD", coin: "LINK", name: "Chainlink" },
  { pair: "BCH-USD", coin: "BCH", name: "Bitcoin Cash" },
  { pair: "XLM-USD", coin: "XLM", name: "Stellar" },
  { pair: "DOT-USD", coin: "DOT", name: "Polkadot" },
  { pair: "SHIB-USD", coin: "SHIB", name: "Shiba Inu" },
  { pair: "ETC-USD", coin: "ETC", name: "Ethereum Classic" },
];

const BY_PAIR = new Map(CRYPTO_ASSETS.map((a) => [a.pair, a]));
const BY_COIN = new Map(CRYPTO_ASSETS.map((a) => [a.coin, a]));

const norm = (s: string | null | undefined): string => (s ?? "").trim().toUpperCase();

/** True for a supported pair such as "BTC-USD". A bare "BTC" is a stock ticker. */
export function isCryptoPair(ticker: string | null | undefined): boolean {
  return BY_PAIR.has(norm(ticker));
}

/** The coin stored under this pair, or null when it is not a supported pair. */
export function cryptoAsset(ticker: string | null | undefined): CryptoAsset | null {
  return BY_PAIR.get(norm(ticker)) ?? null;
}

/** "btc" → "BTC-USD"; null for a coin that is not supported. */
export function pairForCoin(coin: string | null | undefined): string | null {
  return BY_COIN.get(norm(coin))?.pair ?? null;
}

/** "Bitcoin (BTC)": how a coin is named wherever a holding is listed. */
export function cryptoLabel(asset: Pick<CryptoAsset, "coin" | "name">): string {
  return asset.name === asset.coin ? asset.name : `${asset.name} (${asset.coin})`;
}

/**
 * How a holding's ticker is shown to the user: a coin by its name
 * ("BTC-USD" → "Bitcoin (BTC)"); every other ticker exactly as it is. For
 * display only: anything sent to the API keeps the pair.
 */
export function tickerLabel(ticker: string): string {
  const coin = cryptoAsset(ticker);
  return coin ? cryptoLabel(coin) : ticker;
}

/** True when any of these tickers is a coin pair. */
export function anyCoin(tickers: Iterable<string | null | undefined>): boolean {
  for (const t of tickers) if (isCryptoPair(t)) return true;
  return false;
}

/**
 * What an equal price move covers: "every stock and fund", or "every stock,
 * fund and coin" when coins are in it. The server words its notes the same way.
 */
export function everyHolding(hasCoin: boolean): string {
  return hasCoin ? "every stock, fund and coin" : "every stock and fund";
}
