/** Account money and quantities: a coin worth a fraction of a cent is never $0.00,
 *  and a fraction of a coin is never rounded away. */

import { afterEach, describe, expect, it, vi } from "vitest";
import { day, newYorkTime, quantity, signedUsd, usd } from "./account-format";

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

/** A date carries its year only when that is not the reader's current one. */
describe("a date", () => {
  /** What someone in this time zone reads at this moment. */
  const reading = (timeZone: string, now: string) => {
    vi.stubEnv("TZ", timeZone);
    vi.setSystemTime(new Date(now));
  };
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.useRealTimers();
  });

  it("drops the year within the year and keeps it across years", () => {
    reading("UTC", "2026-12-21T12:00:00Z");
    expect(day("2026-12-17")).toBe("Dec 17");
    expect(day("2027-01-15")).toBe("Jan 15, 2027");
    reading("UTC", "2027-12-21T12:00:00Z");
    expect(day("2026-12-17")).toBe("Dec 17, 2026");
    expect(day("2027-01-15")).toBe("Jan 15");
  });

  it("turns over at midnight, UTC", () => {
    reading("UTC", "2026-12-31T23:59:59Z");
    expect(day("2026-12-31")).toBe("Dec 31");
    expect(day("2026-12-31T23:30:00Z")).toBe("Dec 31");
    reading("UTC", "2027-01-01T00:00:00Z");
    expect(day("2026-12-31")).toBe("Dec 31, 2026");
    expect(day("2026-12-31T23:30:00Z")).toBe("Dec 31, 2026");
    expect(day("2027-01-01T00:00:00Z")).toBe("Jan 1");
  });

  it("follows the reader's own evening in Los Angeles, not UTC", () => {
    reading("America/Los_Angeles", "2027-01-01T03:00:00Z"); // 31 December, 7 p.m.
    expect(day("2026-12-31")).toBe("Dec 31");
    expect(day("2027-01-04")).toBe("Jan 4, 2027");
    expect(day("2027-01-01T02:00:00Z")).toBe("Dec 31"); // written an hour ago
    reading("America/Los_Angeles", "2027-01-02T18:00:00Z");
    expect(day("2027-01-01T02:00:00Z")).toBe("Dec 31, 2026");
  });

  it.each(["America/Los_Angeles", "America/New_York", "Asia/Tokyo"])(
    "keeps a New York trading day as it is in %s",
    (timeZone) => {
      reading(timeZone, "2026-12-21T12:00:00Z");
      expect(day("2026-12-18")).toBe("Dec 18");
    },
  );

  it("on New Year's Day, with the exchange closed, the last close is from last year", () => {
    reading("America/New_York", "2027-01-01T15:00:00Z");
    expect(day("2026-12-31")).toBe("Dec 31, 2026");
    expect(newYorkTime("2026-12-31T20:59:00Z")).toBe("Dec 31, 2026, 3:59 PM ET");
  });

  it("neither clock change moves a date", () => {
    reading("America/Los_Angeles", "2027-06-01T12:00:00Z");
    expect(day("2027-03-14")).toBe("Mar 14");
    expect(day("2027-03-14T09:59:00Z")).toBe("Mar 14"); // 1:59 a.m. standard time
    expect(day("2027-03-15T06:59:00Z")).toBe("Mar 14"); // 11:59 p.m. daylight time
    expect(day("2027-03-15T07:00:00Z")).toBe("Mar 15");
    expect(day("2027-11-08T07:59:00Z")).toBe("Nov 7"); // 11:59 p.m. standard time again
    expect(day("2027-11-08T08:00:00Z")).toBe("Nov 8");
  });

  it("writes a quote's time in New York, whichever side of a clock change it is", () => {
    reading("Asia/Tokyo", "2027-03-20T12:00:00Z");
    expect(newYorkTime("2027-03-12T20:30:00Z")).toBe("Mar 12, 3:30 PM ET");
    expect(newYorkTime("2027-03-15T19:30:00Z")).toBe("Mar 15, 3:30 PM ET");
  });

  it("says so when there is no date", () => {
    expect(day(null)).toBe("—");
    expect(day("not a date")).toBe("—");
    expect(newYorkTime("not a date")).toBeNull();
  });
});
