/** Account money and quantities: a coin worth a fraction of a cent is never $0.00,
 *  and a fraction of a coin is never rounded away. */

import { describe, expect, it } from "vitest";
import { quantity, signedUsd, usd } from "./account-format";

describe("a unit price", () => {
  it.each([
    [0.0000123456, "$0.00001235"], // SHIB
    [0.00001, "$0.00001"],
    [0.0000001, "$0.0000001"], // no exponent notation
    [0.17344, "$0.1734"], // DOGE
    [0.5, "$0.50"],
    [0.1, "$0.10"],
    [0.99999, "$1.00"],
    [1, "$1.00"],
    [100.41, "$100.41"],
    [97123.456, "$97,123.46"], // BTC
    [0, "$0.00"],
  ])("%s reads as %s", (value, text) => {
    expect(usd(value, { price: true })).toBe(text);
  });

  it("keeps the sign and the unknown", () => {
    expect(usd(-0.00002, { price: true })).toBe("−$0.00002");
    expect(signedUsd(0.00002, { price: true })).toBe("+$0.00002");
    expect(usd(null, { price: true })).toBe("—");
    expect(usd(Number.NaN, { price: true })).toBe("—");
  });

  it("leaves amounts as they were", () => {
    expect(usd(0.4)).toBe("$0");
    expect(usd(0.004, { cents: true })).toBe("$0.00");
    expect(usd(1234.5)).toBe("$1,235");
  });
});

describe("a quantity", () => {
  it.each([
    [0.12345678, "0.12345678"],
    [0.00000001, "0.00000001"],
    [0.123456789, "0.12345679"],
    [1.5, "1.5"],
    [15_000_000, "15,000,000"],
  ])("of coins %s reads as %s", (value, text) => {
    expect(quantity(value, { crypto: true })).toBe(text);
  });

  it("of shares keeps 4 decimals", () => {
    expect(quantity(0.12345678)).toBe("0.1235");
    expect(quantity(100)).toBe("100");
    expect(quantity(null)).toBe("—");
  });
});
