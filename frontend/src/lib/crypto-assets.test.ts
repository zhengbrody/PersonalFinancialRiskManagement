/** The supported coins: one list, keyed by pair, and a bare coin symbol is never a pair. */

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  CRYPTO_ASSETS,
  anyCoin,
  cryptoAsset,
  cryptoLabel,
  everyHolding,
  isCryptoPair,
  pairForCoin,
  tickerLabel,
} from "./crypto-assets";

describe("crypto assets", () => {
  it("keys every coin by <COIN>-USD, once", () => {
    for (const a of CRYPTO_ASSETS) expect(a.pair).toBe(`${a.coin}-USD`);
    expect(new Set(CRYPTO_ASSETS.map((a) => a.pair)).size).toBe(CRYPTO_ASSETS.length);
  });

  it("knows a pair, not the bare coin (BTC is also a fund's ticker)", () => {
    expect(isCryptoPair("BTC-USD")).toBe(true);
    expect(isCryptoPair(" btc-usd ")).toBe(true);
    expect(isCryptoPair("BTC")).toBe(false);
    expect(isCryptoPair("PEPE-USD")).toBe(false);
    expect(isCryptoPair(null)).toBe(false);
    expect(cryptoAsset("ETH-USD")).toEqual({ pair: "ETH-USD", coin: "ETH", name: "Ethereum" });
    expect(cryptoAsset("ETH")).toBeNull();
  });

  it("finds the pair for a coin symbol", () => {
    expect(pairForCoin("btc")).toBe("BTC-USD");
    expect(pairForCoin("SHIB")).toBe("SHIB-USD");
    expect(pairForCoin("AAPL")).toBeNull();
    expect(pairForCoin("")).toBeNull();
  });

  it("names a coin once when its symbol is its name", () => {
    expect(cryptoLabel(cryptoAsset("BTC-USD")!)).toBe("Bitcoin (BTC)");
    expect(cryptoLabel(cryptoAsset("XRP-USD")!)).toBe("XRP");
  });

  it("writes each pair as one `pair: \"…\",` literal per line, which the server's test reads", () => {
    const source = readFileSync(join(__dirname, "crypto-assets.ts"), "utf8");
    const literals = [...source.matchAll(/^\s*\{ pair: "([A-Z]+-USD)",/gm)].map((m) => m[1]);
    expect(literals).toEqual(CRYPTO_ASSETS.map((a) => a.pair));
  });

  it("labels a coin by name and leaves every other ticker as it is", () => {
    expect(tickerLabel("BTC-USD")).toBe("Bitcoin (BTC)");
    expect(tickerLabel("XRP-USD")).toBe("XRP");
    expect(tickerLabel("BTC")).toBe("BTC");
    expect(tickerLabel("PEPE-USD")).toBe("PEPE-USD");
    expect(tickerLabel("AAPL260116C00150000")).toBe("AAPL260116C00150000");
    expect(tickerLabel("")).toBe("");
  });

  it("finds a coin among tickers, and words the move to match", () => {
    expect(anyCoin(["AAA", "BTC-USD"])).toBe(true);
    expect(anyCoin(["AAA", "BTC", null, undefined])).toBe(false);
    expect(anyCoin([])).toBe(false);
    expect(everyHolding(true)).toBe("every stock, fund and coin");
    expect(everyHolding(false)).toBe("every stock and fund");
  });
});
