import { describe, expect, it } from "vitest";
import { BOOK, compare } from "../../e2e/support/simulate-fixtures";
import type { AccountComparison } from "@/lib/account-schemas";
import {
  describePlan,
  emptyOption,
  everyHoldingIn,
  equityTickersFromHoldings,
  isComparable,
  nonEquitySummary,
  parseCents,
  planFromMix,
  planFromOption,
  scaleValue,
  seedFromRecord,
  toAmountText,
} from "./whatif";

const HOLDINGS = {
  AAPL: { shares: 10, asset_type: "public_security" },
  bnd: { shares: 50 },
  AAPL260116C00150000: { shares: 2, asset_type: "option", underlying: "AAPL" },
  CASH: { shares: 1, asset_type: "cash" },
  ZERO: { shares: 0 },
};

describe("what can be changed here", () => {
  it("lists stocks and funds, and counts the rest by kind", () => {
    expect(equityTickersFromHoldings(HOLDINGS)).toEqual(["AAPL", "BND"]);
    expect(nonEquitySummary(HOLDINGS)).toEqual({ optionCount: 1, cashCount: 1, hasNonEquity: true });
    expect(equityTickersFromHoldings(undefined)).toEqual([]);
  });
});

describe("parseCents", () => {
  it.each([
    ["2000", 200000],
    ["$1,234.56", 123456],
    ["0.1", 10],
    [".5", 50],
    ["1999.99", 199999],
  ])("reads %s to the cent", (text, cents) => {
    expect(parseCents(text, { allowZero: false })).toEqual({ ok: true, cents });
  });

  it.each(["", "  ", "0", "0.00", "-5", "1e3", "1,23", "12.345", "abc", "NaN", "Infinity", "999999999999"])(
    "refuses %j instead of reading it as some number",
    (text) => {
      expect(parseCents(text, { allowZero: false }).ok).toBe(false);
    },
  );

  it("keeps an empty field apart from zero", () => {
    expect(parseCents("0", { allowZero: true })).toEqual({ ok: true, cents: 0 });
    expect(parseCents("", { allowZero: true }).ok).toBe(false);
  });
});

describe("scaleValue", () => {
  it("adjusts to the cent and leaves text that is not an amount", () => {
    expect(scaleValue("1000.55", 0.9)).toBe("900.5"); // 900.495
    expect(scaleValue("", 1.1)).toBe("");
    expect(scaleValue("abc", 1.1)).toBe("abc");
  });
});

describe("planFromOption", () => {
  const row = { side: "sell" as const, ticker: "AAA", amount: "2000.50", other: false };

  it("sends a sale as a negative amount, with cents", () => {
    expect(planFromOption({ rows: [row], funding: "cash" })).toEqual({
      ok: true,
      plan: { changes: [{ ticker: "AAA", amount_usd: -2000.5 }], funding: "cash" },
    });
  });

  it("asks for every part the user has not chosen", () => {
    const error = (d: Parameters<typeof planFromOption>[0]) => {
      const r = planFromOption(d);
      return r.ok ? null : r.error;
    };
    expect(error(emptyOption("AAA"))).toMatch(/sell or buy/);
    expect(error({ rows: [{ ...row, ticker: "" }], funding: "cash" })).toMatch(/Choose a holding/);
    expect(error({ rows: [{ ...row, amount: "" }], funding: "cash" })).toMatch(/Enter an amount/);
    expect(error({ rows: [row], funding: null })).toMatch(/where the money goes/);
    expect(error({ rows: [row, row], funding: "cash" })).toMatch(/listed twice/);
  });
});

describe("planFromMix", () => {
  const held = [{ ticker: "AAA", value: "10000.4" }, { ticker: "BBB", value: "6000" }];

  it("sends only what changed, including a removed line", () => {
    expect(planFromMix([{ ticker: "AAA", value: "9000.4" }, { ticker: "new", value: "50" }], held)).toEqual({
      ok: true,
      plan: {
        changes: [
          { ticker: "AAA", amount_usd: -1000 },
          { ticker: "BBB", amount_usd: -6000 },
          { ticker: "NEW", amount_usd: 50 },
        ],
        funding: "external",
      },
    });
  });

  it("does not read an empty amount as selling everything", () => {
    expect(planFromMix([{ ticker: "AAA", value: "" }, held[1]], held)).toEqual({
      ok: false,
      error: "AAA: Enter an amount.",
    });
  });

  it("rounding a server value to cents never shows up as a change", () => {
    expect(toAmountText(10000.399999999998)).toBe("10000.4");
    expect(planFromMix(held, held).ok).toBe(false);
  });
});

describe("isComparable", () => {
  const body = {
    expected_portfolio_id: BOOK.id,
    plans: [{ changes: [{ ticker: "AAA", amount_usd: -2000 }], funding: "cash" as const }],
    shock_pct: -0.1,
    loss_limit_usd: null,
    risk_preference: null,
  };
  const real = compare(BOOK, body) as unknown as AccountComparison;

  it("accepts the same account, also with too little history for past risk", () => {
    expect(isComparable(real, real.plans[0])).toBe(true);
    const short = { ...real, snapshot: { ...real.snapshot, observations: 0 } };
    expect(isComparable(short, short.plans[0])).toBe(true);
  });

  it("never accepts made-up returns, whatever else the answer claims", () => {
    expect(isComparable({ ...real, analysis_mode: "synthetic_demo" }, real.plans[0])).toBe(false);
  });

  it("rejects another mix, another tolerance, and a plan marked not comparable", () => {
    expect(isComparable(real, { ...real.plans[0], kind: "hypothetical_mix" })).toBe(false);
    expect(isComparable(real, { ...real.plans[0], kind: "preference_only" })).toBe(false);
    expect(isComparable(real, { ...real.plans[0], comparable: false })).toBe(false);
  });
});

describe("describePlan", () => {
  it("says who, how much and where the money goes", () => {
    const money = (v: number) => `$${v}`;
    expect(describePlan({ changes: [{ ticker: "AAA", amount_usd: -2000 }], funding: "margin" }, money)).toBe(
      "Sell $2000 of AAA. The money repays your loan.",
    );
    expect(describePlan({ changes: [], funding: "cash" }, money)).toBe("No change to your holdings.");
  });

  it("names a coin by name; the plan itself keeps the pair", () => {
    const money = (v: number) => `$${v}`;
    const plan = { changes: [{ ticker: "BTC-USD", amount_usd: -2000 }], funding: "cash" as const };
    expect(describePlan(plan, money)).toBe("Sell $2000 of Bitcoin (BTC). The money stays in the account as cash.");
    expect(plan.changes[0].ticker).toBe("BTC-USD");
  });
});

describe("everyHoldingIn", () => {
  const side = (...tickers: string[]) => ({ positions: tickers.map((ticker) => ({ ticker })) });
  it("says coin only when a priced symbol or a side's holding is one", () => {
    expect(everyHoldingIn({ AAA: "x", BBB: "x" }, [side("AAA"), side("AAA", "BBB")])).toBe("every stock and fund");
    expect(everyHoldingIn({ AAA: "x", "ETH-USD": "x" }, [side("AAA")])).toBe("every stock, fund and coin");
    expect(everyHoldingIn(null, [side("AAA"), side("AAA", "BTC-USD")])).toBe("every stock, fund and coin");
    expect(everyHoldingIn(undefined, [side("BTC")])).toBe("every stock and fund");
  });
});

describe("seedFromRecord", () => {
  it("reuses only what an older record holds", () => {
    expect(seedFromRecord({ rows: [{ ticker: "spy", market_value: "6000" }, { ticker: "", market_value: "1" }] })).toEqual({
      mode: "mix",
      rows: [{ ticker: "SPY", value: "6000" }],
    });
    expect(seedFromRecord({ op: "replace", ticker: "NVDA", from: "SPY", amount_usd: 500 })).toEqual({
      mode: "account",
      option: {
        rows: [
          { side: "sell", ticker: "SPY", amount: "500", other: false },
          { side: "buy", ticker: "NVDA", amount: "500", other: false },
        ],
        funding: null,
      },
    });
    expect(seedFromRecord({ op: "reduce", ticker: "NVDA" })).toMatchObject({
      option: { rows: [{ amount: "" }], funding: null },
    });
    expect(seedFromRecord({})).toBeNull();
  });
});
