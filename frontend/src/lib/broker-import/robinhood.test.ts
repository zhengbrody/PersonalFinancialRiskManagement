import { describe, expect, it } from "vitest";

import { buy, opt, rhFile, rhRow, sell, RH_HEADER, type Act } from "./fixtures";
import { importBrokerFile } from "./index";

const TODAY = new Date(2026, 5, 1); // 2026-06-01, local

const run = (acts: Act[], opts?: Parameters<typeof rhFile>[1]) =>
  importBrokerFile(rhFile(acts, opts), { today: TODAY });

const pos = (r: ReturnType<typeof run>, t: string) => r.positions.find((p) => p.ticker === t);
const warning = (r: ReturnType<typeof run>, code: string) =>
  r.warnings.find((w) => w.code === code);

describe("robinhood activity — format", () => {
  it("is detected, with multiline quoted descriptions and the disclaimer row ignored", () => {
    const r = run([buy("1/5/2026", "ZETA", "10", "1,000.00", "$100.00")]);
    expect(r.format).toBe("robinhood_activity");
    expect(r.broker).toBe("Robinhood");
    // One dated transaction: the embedded newline did not split the row and
    // neither the blank line nor the disclaimer was counted.
    expect(r.summary).toMatchObject({ rows_total: 1, rows_used: 1, rows_skipped: 0 });
    expect(r.positions).toHaveLength(1);
    expect(r.warnings).toEqual([]);
  });

  it("never derives a cash balance or margin loan", () => {
    const r = run([buy("1/5/2026", "ZETA", "10", "1,000.00")]);
    expect(Object.keys(r)).not.toContain("cash_balance");
    expect(Object.keys(r)).not.toContain("margin_loan");
    expect(Object.keys(r.summary!)).not.toContain("cash_balance");
    expect(Object.keys(r.summary!)).not.toContain("margin_loan");
  });

  it("reports the date range and sorts positions by ticker", () => {
    const r = run([
      buy("1/5/2026", "ZETA", "1", "10.00"),
      buy("2/9/2026", "ALFA", "1", "10.00"),
      buy("3/2/2026", "MIDL", "1", "10.00"),
    ]);
    expect(r.summary).toMatchObject({ date_from: "2026-01-05", date_to: "2026-03-02" });
    expect(r.positions.map((p) => p.ticker)).toEqual(["ALFA", "MIDL", "ZETA"]);
  });
});

describe("robinhood activity — diluted cost", () => {
  it("matches a hand-computed example to 1e-9", () => {
    // invested = 1000 + 600 − 390 = 1210 ; shares = 10 + 5 − 3 = 12
    const r = run([
      buy("1/5/2026", "ZETA", "10", "1,000.00", "$100.00"),
      buy("1/20/2026", "ZETA", "5", "600.00", "$120.00"),
      sell("2/3/2026", "ZETA", "3", "390.00", "$130.00"),
    ]);
    const p = pos(r, "ZETA")!;
    expect(p.shares).toBe(12);
    expect(p.invested).toBe(1210);
    expect(Math.abs(p.avg_cost! - 1210 / 12)).toBeLessThan(1e-9);
    expect(Math.abs(p.avg_cost! - 100.833333333)).toBeLessThan(1e-9);
    expect(p).toMatchObject({
      cost_method: "diluted",
      trades: 3,
      first_trade: "2026-01-05",
      last_trade: "2026-02-03",
      realized_pnl: 0,
    });
  });

  it("uses the cash Amount, not price × quantity, for dollar-based fractional buys", () => {
    // 0.123457 × 81.00 = 10.000017 and 0.246914 × 40.50 = 10.000017, but the
    // account was debited exactly $10.00 each time.
    const r = run([
      buy("1/5/2026", "FRAC", "0.123457", "10.00", "$81.00"),
      buy("1/6/2026", "FRAC", "0.246914", "10.00", "$40.50"),
    ]);
    const p = pos(r, "FRAC")!;
    expect(p.invested).toBe(20);
    expect(p.shares).toBe(0.370371);
    expect(Math.abs(p.avg_cost! - 20 / 0.370371)).toBeLessThan(1e-9);
  });

  it("processes a newest-first file chronologically (same result as oldest-first)", () => {
    const acts = [
      // An earlier day makes the file's direction detectable; a single-day
      // file is assumed newest-first, as Robinhood writes it.
      buy("1/2/2026", "ANCH", "1", "10.00"),
      buy("1/5/2026", "ORDR", "10", "1,000.00"),
      sell("1/5/2026", "ORDR", "10", "1,100.00"), // same day: closes the round-trip
      buy("1/5/2026", "ORDR", "4", "480.00"), // same day: fresh cost
    ];
    // Read in file order instead, the last buy would come first and the cost
    // would never reset: (480 − 1100 + 1000) / 4 = 95.
    const newest = run(acts);
    const oldest = run(acts, { oldestFirst: true });
    expect(newest.positions).toEqual(oldest.positions);
    expect(pos(newest, "ORDR")).toMatchObject({ shares: 4, avg_cost: 120, realized_pnl: 100 });
    expect(warning(newest, "history_incomplete")).toBeUndefined();
  });

  it("books realized P&L on sell-to-zero and starts a fresh cost on re-entry", () => {
    const r = run([
      buy("1/5/2026", "QRX", "10", "500.00"),
      sell("2/5/2026", "QRX", "10", "650.00"),
      buy("3/5/2026", "QRX", "4", "400.00"),
    ]);
    // Not (−150 + 400) / 4 = 62.5: the closed round-trip does not dilute.
    expect(pos(r, "QRX")).toMatchObject({
      shares: 4,
      invested: 400,
      avg_cost: 100,
      realized_pnl: 150,
    });
    expect(r.summary!.realized_pnl_stocks).toBe(150);
    expect(r.summary!.closed_tickers).toEqual([]);
  });

  it("lists a fully closed ticker and its loss", () => {
    const r = run([
      buy("1/5/2026", "GONE", "2.5", "250.00"),
      sell("1/9/2026", "GONE", "1.5", "120.00"),
      sell("1/12/2026", "GONE", "1", "90.00"),
    ]);
    expect(r.positions).toEqual([]);
    expect(r.summary!.closed_tickers).toEqual(["GONE"]);
    expect(r.summary!.realized_pnl_stocks).toBe(-40);
  });

  it("adds split shares at zero cost (total cost unchanged)", () => {
    const r = run([
      buy("1/5/2026", "SPLT", "10", "1,000.00"),
      { date: "2/2/2026", instrument: "SPLT", description: "SPLT 2:1 split", code: "SPL", quantity: "10" },
    ]);
    expect(pos(r, "SPLT")).toMatchObject({ shares: 20, invested: 1000, avg_cost: 50, trades: 1 });
  });

  it("applies a reverse split without closing the position, and asks for review", () => {
    const r = run([
      buy("1/5/2026", "RSPL", "100", "1,000.00"),
      { date: "2/2/2026", instrument: "RSPL", description: "Reverse split", code: "SPR", quantity: "100S" },
      { date: "2/2/2026", instrument: "RSPL", description: "Reverse split", code: "SPR", quantity: "10" },
    ]);
    expect(pos(r, "RSPL")).toMatchObject({ shares: 10, invested: 1000, avg_cost: 100, realized_pnl: 0 });
    expect(warning(r, "reverse_split_review")).toMatchObject({ tickers: ["RSPL"] });
  });

  it("adds free-share grants at zero cost", () => {
    const r = run([
      { date: "1/5/2026", instrument: "FREE", description: "Reward share", code: "REC", quantity: "1" },
      buy("1/6/2026", "FREE", "1", "30.00"),
    ]);
    expect(pos(r, "FREE")).toMatchObject({ shares: 2, invested: 30, avg_cost: 15 });
  });

  it("treats a dividend reinvestment as a buy", () => {
    const r = run([
      buy("1/5/2026", "DRIP", "1", "50.00"),
      {
        date: "2/5/2026",
        instrument: "DRIP",
        description: "Dividend Reinvestment\nCUSIP: 000000000",
        code: "Buy",
        quantity: "0.05",
        price: "$50.00",
        amount: "($2.50)",
      },
    ]);
    expect(pos(r, "DRIP")).toMatchObject({ shares: 1.05, invested: 52.5, avg_cost: 50, trades: 2 });
  });

  it("leaves avg_cost null (never negative) when sales exceeded cost", () => {
    const r = run([
      buy("1/5/2026", "MOON", "10", "100.00"),
      sell("2/5/2026", "MOON", "9", "900.00"),
    ]);
    expect(pos(r, "MOON")).toMatchObject({ shares: 1, avg_cost: null, invested: -800 });
    expect(warning(r, "nonpositive_cost")).toMatchObject({ tickers: ["MOON"] });
  });

  it("flags truncated history and withholds the cost of that ticker", () => {
    const r = run([
      sell("1/5/2026", "TRNC", "5", "500.00"), // earliest row: no prior buy
      buy("2/5/2026", "TRNC", "20", "1,800.00"),
      buy("2/5/2026", "FINE", "1", "10.00"),
    ]);
    expect(warning(r, "history_incomplete")).toMatchObject({ tickers: ["TRNC"] });
    expect(pos(r, "TRNC")).toMatchObject({
      shares: 15,
      avg_cost: null,
      invested: null,
      realized_pnl: null,
      cost_method: "unknown",
    });
    expect(pos(r, "FINE")!.avg_cost).toBe(10);
  });

  it("does not import a net short share balance", () => {
    const r = run([sell("1/5/2026", "SHRT", "5", "500.00")]);
    expect(r.positions).toEqual([]);
    expect(warning(r, "short_position")).toMatchObject({ tickers: ["SHRT"] });
    expect(r.summary!.realized_pnl_stocks).toBe(0);
  });

  it("leaves cost blank for shares that arrived by transfer", () => {
    const r = run([
      { date: "1/5/2026", instrument: "XFER", description: "ACATS in", code: "ACATI", quantity: "7" },
    ]);
    expect(pos(r, "XFER")).toMatchObject({ shares: 7, avg_cost: null, cost_method: "unknown" });
    expect(warning(r, "transfer_cost_unknown")).toMatchObject({ tickers: ["XFER"] });
    expect(r.summary!.net_deposits).toBeNull();
  });
});

describe("robinhood activity — options", () => {
  const acts: Act[] = [
    // long call, still open
    opt("1/6/2026", "BTO", "MOCK 1/15/2027 Call $380.00", "2", "($1,250.00)"),
    // vertical spread, short leg bought back
    opt("1/7/2026", "BTO", "VERT 9/18/2026 Call $100.00", "1", "($500.00)"),
    opt("1/7/2026", "STO", "VERT 9/18/2026 Call $110.00", "1", "$200.00"),
    opt("2/10/2026", "BTC", "VERT 9/18/2026 Call $110.00", "1", "($50.00)"),
    // short put, still open
    opt("1/8/2026", "STO", "SHRT 12/18/2026 Put $50.00", "1", "$300.00"),
    // long call past expiry with no expiry row
    opt("1/2/2026", "BTO", "OLDX 1/16/2026 Call $20.00", "1", "($100.00)"),
    // long put that expired worthless
    opt("2/2/2026", "BTO", "EXPD 3/20/2026 Put $10.00", "1", "($80.00)"),
    {
      date: "3/20/2026",
      instrument: "EXPD",
      description: "Option Expiration for EXPD 3/20/2026 Put $10.00",
      code: "OEXP",
      quantity: "1",
    },
    // short put assigned: shares arrive as an ordinary Buy at the strike
    opt("3/2/2026", "STO", "ASGN 4/17/2026 Put $40.00", "1", "$120.00"),
    {
      date: "4/17/2026",
      instrument: "ASGN",
      description: "ASGN 4/17/2026 Put $40.00",
      code: "OASGN",
      quantity: "1S",
    },
    buy("4/17/2026", "ASGN", "100", "4,000.00", "$40.00"),
  ];

  it("reports open legs with side, contracts and net premium per share", () => {
    const r = run(acts);
    expect(r.options).toEqual([
      {
        underlying: "MOCK",
        option_type: "call",
        strike: 380,
        expiry: "2027-01-15",
        side: "long",
        contracts: 2,
        avg_premium: 6.25,
        opened: "2026-01-06",
      },
      {
        underlying: "SHRT",
        option_type: "put",
        strike: 50,
        expiry: "2026-12-18",
        side: "short",
        contracts: 1,
        avg_premium: 3,
        opened: "2026-01-08",
      },
      {
        underlying: "VERT",
        option_type: "call",
        strike: 100,
        expiry: "2026-09-18",
        side: "long",
        contracts: 1,
        avg_premium: 5,
        opened: "2026-01-07",
      },
    ]);
  });

  it("books closed, expired and assigned contracts as realized options P&L", () => {
    const r = run(acts);
    // +150 (VERT 110 short: 200 − 50) − 80 (EXPD) + 120 (ASGN premium kept)
    expect(r.summary!.realized_pnl_options).toBe(190);
    expect(r.summary!.realized_pnl_stocks).toBe(0);
  });

  it("excludes a contract past expiry that still looks open, with a warning", () => {
    const r = run(acts);
    expect(r.options.some((o) => o.underlying === "OLDX")).toBe(false);
    expect(warning(r, "option_expired_open")).toMatchObject({ tickers: ["OLDX"], count: 1 });
    // The same contract is kept when the file is read before its expiry.
    const earlier = importBrokerFile(rhFile(acts), { today: new Date(2026, 0, 10) });
    expect(earlier.options.some((o) => o.underlying === "OLDX")).toBe(true);
  });

  it("books the shares from an assignment as a normal buy at the strike", () => {
    const r = run(acts);
    expect(pos(r, "ASGN")).toMatchObject({ shares: 100, avg_cost: 40 });
  });

  it("nets partial closes of the same contract", () => {
    const r = run([
      opt("1/6/2026", "BTO", "PART 1/15/2027 Call $50.00", "3", "($900.00)"),
      opt("2/6/2026", "STC", "PART 1/15/2027 Call $50.00", "1", "$400.00"),
    ]);
    // diluted: (900 − 400) / (2 × 100)
    expect(r.options).toHaveLength(1);
    expect(r.options[0]).toMatchObject({ side: "long", contracts: 2, avg_premium: 2.5 });
    expect(r.summary!.realized_pnl_options).toBe(0);
  });

  it("does not present a close-without-open as a short leg", () => {
    const r = run([opt("1/6/2026", "STC", "LATE 1/15/2027 Call $50.00", "1", "$400.00")]);
    expect(r.options).toEqual([]);
    expect(warning(r, "option_history_incomplete")).toMatchObject({ tickers: ["LATE"] });
    expect(r.summary!.realized_pnl_options).toBe(0);
  });

  it("warns when an expiry has no open contract to remove", () => {
    const r = run([
      {
        date: "3/20/2026",
        instrument: "NOPE",
        description: "Option Expiration for NOPE 3/20/2026 Put $10.00",
        code: "OEXP",
        quantity: "1S",
      },
    ]);
    expect(warning(r, "option_event_unmatched")).toMatchObject({ tickers: ["NOPE"] });
    expect(r.summary!.rows_skipped).toBe(1);
  });
});

describe("robinhood activity — cash rows", () => {
  const cash = (date: string, code: string, description: string, amount: string): Act => ({
    date,
    code,
    description,
    amount,
  });
  const acts: Act[] = [
    cash("1/2/2026", "ACH", "ACH Deposit", "$5,000.00"),
    cash("2/2/2026", "ACH", "ACH Withdrawal", "($1,200.00)"),
    cash("2/3/2026", "RTP", "Instant deposit", "$100.00"),
    { ...cash("2/4/2026", "CDIV", "Cash Div: R/D 2026-02-01", "$3.21"), instrument: "DIVY" },
    { ...cash("3/4/2026", "CDIV", "Cash Div: R/D 2026-03-01", "$1.00"), instrument: "DIVY" },
    cash("2/5/2026", "INT", "Interest Payment", "$0.50"),
    { ...cash("2/6/2026", "SLIP", "Stock Lending", "$0.25"), instrument: "DIVY" },
    cash("2/7/2026", "MINT", "Margin Interest", "($12.34)"),
    cash("3/7/2026", "INT", "Margin Interest Charge", "($1.00)"),
    cash("2/8/2026", "GOLD", "Gold Subscription Fee", "($5.00)"),
    { ...cash("2/9/2026", "DTAX", "Foreign Tax Withheld", "($0.40)"), instrument: "DIVY" },
    cash("2/10/2026", "ZZZ", "Something new", "$9.99"),
    cash("2/11/2026", "ZZZ", "Something new", "$9.99"),
    cash("2/12/2026", "QQ1", "Something else", "$1.00"),
  ];

  it("totals deposits minus withdrawals as the net_deposits candidate", () => {
    expect(run(acts).summary!.net_deposits).toBe(3900);
  });

  it("is null when the file shows no deposits or transfers at all", () => {
    expect(run([buy("1/5/2026", "ZETA", "1", "10.00")]).summary!.net_deposits).toBeNull();
  });

  it("totals dividends, interest, margin interest and fees", () => {
    expect(run(acts).summary).toMatchObject({
      dividends: 4.21,
      interest: 0.75,
      margin_interest: 13.34,
      fees: 5.4,
    });
  });

  it("skips unknown codes with one warning per code, carrying the count", () => {
    const r = run(acts);
    const unknown = r.warnings.filter((w) => w.code === "unknown_trans_code");
    expect(unknown).toHaveLength(2);
    expect(unknown.find((w) => w.message.includes('"ZZZ"'))).toMatchObject({ count: 2 });
    expect(unknown.find((w) => w.message.includes('"QQ1"'))).toMatchObject({ count: 1 });
    expect(r.summary).toMatchObject({ rows_total: 14, rows_used: 11, rows_skipped: 3 });
    // Skipped money reached no total.
    expect(r.summary!.interest).toBe(0.75);
  });
});

describe("robinhood activity — robustness", () => {
  it("handles a header-only file", () => {
    const r = importBrokerFile(RH_HEADER);
    expect(r.format).toBe("robinhood_activity");
    expect(r.positions).toEqual([]);
    expect(r.warnings.map((w) => w.code)).toEqual(["no_rows"]);
  });

  it("skips rows it cannot parse and says so", () => {
    const r = run([
      { date: "1/5/2026", instrument: "ZETA", code: "Buy", quantity: "", amount: "($10.00)" },
      { date: "1/6/2026", instrument: "", code: "Buy", quantity: "1", amount: "($10.00)" },
      { date: "1/7/2026", instrument: "ZETA", code: "BTO", description: "not a contract", quantity: "1", amount: "($10.00)" },
    ]);
    expect(r.positions).toEqual([]);
    expect(warning(r, "row_unparsed")).toMatchObject({ count: 2 });
    expect(warning(r, "option_unparsed")).toMatchObject({ count: 1 });
  });

  it("falls back to price × quantity only when Amount is absent, and flags it", () => {
    const row: Act = { date: "1/5/2026", instrument: "NOAM", code: "Buy", quantity: "2", price: "$10.00" };
    const r = run([row]);
    expect(pos(r, "NOAM")).toMatchObject({ shares: 2, invested: 20 });
    expect(warning(r, "amount_missing")).toMatchObject({ tickers: ["NOAM"] });
  });

  it("tolerates CRLF line endings and a BOM", () => {
    const text = "﻿" + rhFile([buy("1/5/2026", "ZETA", "10", "1,000.00")]).replace(/\n/g, "\r\n");
    const r = importBrokerFile(text, { today: TODAY });
    expect(r.format).toBe("robinhood_activity");
    expect(pos(r, "ZETA")).toMatchObject({ shares: 10, avg_cost: 100 });
  });

  it("ignores a trailing S on a trade quantity", () => {
    const r = run([{ ...buy("1/5/2026", "ZETA", "10S", "1,000.00") }]);
    expect(pos(r, "ZETA")!.shares).toBe(10);
    expect(rhRow(buy("1/5/2026", "ZETA", "1", "1.00"))).toContain("\n");
  });
});
