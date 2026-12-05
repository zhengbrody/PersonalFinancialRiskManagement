/** The dated events an activity import emits: one per row the importer used,
 * built in the same branch that updates the positions and totals — so the
 * events and the summary can never disagree. All data here is synthetic. */

import { describe, expect, it } from "vitest";

import { buy, opt, rhFile, sell, type Act } from "./fixtures";
import { importBrokerFile } from "./index";
import type { LedgerEvent } from "./types";

const TODAY = new Date(2026, 5, 1);
const run = (acts: Act[]) => importBrokerFile(rhFile(acts), { today: TODAY });

const cash = (date: string, code: string, amount: string, instrument = ""): Act => ({
  date,
  code,
  amount,
  instrument,
});
const BLANK = {
  ticker: null,
  quantity: null,
  price: null,
  amount: null,
  option_type: null,
  strike: null,
  expiry: null,
};
const sum = (events: LedgerEvent[], ...kinds: string[]) =>
  Math.round(
    events.filter((e) => kinds.includes(e.kind)).reduce((s, e) => s + (e.amount ?? 0), 0) * 100,
  ) / 100;

describe("activity import — events", () => {
  it("emits one event per used row, oldest first, with signed cash", () => {
    const r = run([
      cash("1/2/2026", "ACH", "$1,000.00"),
      buy("1/5/2026", "ZETA", "10", "1,000.00", "$100.00"),
      cash("2/10/2026", "CDIV", "$1.25", "ZETA"),
      sell("3/2/2026", "ZETA", "4", "480.00", "$120.00"),
      cash("3/5/2026", "ACH", "($200.00)"),
    ]);
    expect(r.events).toEqual([
      { ...BLANK, occurred_on: "2026-01-02", kind: "deposit", amount: 1000 },
      { ...BLANK, occurred_on: "2026-01-05", kind: "buy", ticker: "ZETA", quantity: 10, price: 100, amount: -1000 },
      { ...BLANK, occurred_on: "2026-02-10", kind: "dividend", ticker: "ZETA", amount: 1.25 },
      { ...BLANK, occurred_on: "2026-03-02", kind: "sell", ticker: "ZETA", quantity: 4, price: 120, amount: 480 },
      { ...BLANK, occurred_on: "2026-03-05", kind: "withdrawal", amount: -200 },
    ]);
    expect(r.events).toHaveLength(r.summary!.rows_used);
  });

  it("the events add up to the summary the user is shown", () => {
    const r = run([
      cash("1/2/2026", "ACH", "$5,000.00"),
      cash("1/20/2026", "ACH", "($750.50)"),
      cash("2/1/2026", "CDIV", "$3.10", "ZETA"),
      cash("2/2/2026", "CDIV", "$0.45", "ALFA"),
      cash("2/3/2026", "INT", "$0.07"),
      cash("2/4/2026", "MINT", "($4.20)"),
      cash("2/5/2026", "GOLD", "($5.00)"),
      buy("2/6/2026", "ZETA", "1.234567", "123.46"),
    ]);
    const s = r.summary!;
    expect(sum(r.events, "deposit", "withdrawal")).toBe(s.net_deposits);
    expect(sum(r.events, "dividend")).toBe(s.dividends);
    expect(sum(r.events, "interest")).toBe(s.interest);
    // The summary reports these two as positive costs; the ledger keeps the sign of the cash.
    expect(sum(r.events, "margin_interest")).toBe(-s.margin_interest);
    expect(sum(r.events, "fee")).toBe(-s.fees);
  });

  it("records an option's whole contract and the direction of its cash", () => {
    const contract = "ZETA 1/15/2027 Call $150.00";
    const r = run([
      opt("1/5/2026", "BTO", contract, "2", "($620.00)"),
      opt("2/5/2026", "STC", contract, "1", "$400.00"),
      opt("3/5/2026", "OEXP", contract, "1", ""),
    ]);
    const named = { ticker: "ZETA", option_type: "call", strike: 150, expiry: "2027-01-15" };
    expect(r.events).toEqual([
      { ...BLANK, ...named, occurred_on: "2026-01-05", kind: "option_buy_to_open", quantity: 2, amount: -620 },
      { ...BLANK, ...named, occurred_on: "2026-02-05", kind: "option_sell_to_close", quantity: 1, amount: 400 },
      { ...BLANK, ...named, occurred_on: "2026-03-05", kind: "option_expired", quantity: 1 },
    ]);
  });

  it("does not record an estimated cash amount as if the file had stated it", () => {
    const r = run([{ date: "1/5/2026", instrument: "ZETA", code: "Buy", quantity: "10", price: "$100.00" }]);
    // The position still uses price × quantity (and says so)…
    expect(r.positions[0]).toMatchObject({ ticker: "ZETA", shares: 10 });
    expect(r.warnings.map((w) => w.code)).toContain("amount_missing");
    // …but the event carries only what the file states.
    expect(r.events).toEqual([
      { ...BLANK, occurred_on: "2026-01-05", kind: "buy", ticker: "ZETA", quantity: 10, price: 100 },
    ]);
  });

  it("emits nothing for a row the importer skipped", () => {
    const r = run([
      buy("1/5/2026", "ZETA", "10", "1,000.00"),
      { date: "1/6/2026", instrument: "ZETA", code: "Buy", quantity: "", amount: "($5.00)" }, // unparsed
      cash("1/7/2026", "MISC", "$9.99"), // not assigned to any total
      cash("1/8/2026", "WXYZ", "$1.00"), // unknown code
      opt("1/9/2026", "OEXP", "ALFA 1/15/2027 Put $20.00", "1", ""), // no open contract in the file
    ]);
    expect(r.events.map((e) => e.kind)).toEqual(["buy"]);
    expect(r.events).toHaveLength(r.summary!.rows_used);
  });

  it("signs a split by direction and counts a zero-dollar transfer without recording it", () => {
    const r = run([
      buy("1/5/2026", "ZETA", "10", "1,000.00"),
      { date: "2/2/2026", instrument: "ZETA", code: "SPL", quantity: "10" },
      { date: "3/2/2026", instrument: "ZETA", code: "SPR", quantity: "15S" },
      cash("3/3/2026", "ACH", "$0.00"),
      { date: "3/4/2026", instrument: "ALFA", code: "ACATI", quantity: "5" },
      { date: "3/5/2026", instrument: "ALFA", code: "ACATO", quantity: "2" },
      { date: "3/6/2026", instrument: "MIDL", code: "REC", quantity: "1" },
    ]);
    expect(r.events.slice(1).map((e) => [e.kind, e.ticker, e.quantity, e.amount])).toEqual([
      ["split", "ZETA", 10, null],
      ["split", "ZETA", -15, null],
      ["shares_transferred_in", "ALFA", 5, null],
      ["shares_transferred_out", "ALFA", 2, null],
      ["share_grant", "MIDL", 1, null],
    ]);
    expect(r.summary!.rows_used).toBe(r.events.length + 1); // the $0 transfer
  });

  it("rounds to what a ledger keeps, so the same row always yields the same event", () => {
    const r = run([buy("1/5/2026", "ZETA", "0.1234567891234", "12.3461", "$100.0000004")]);
    expect(r.events[0]).toMatchObject({ quantity: 0.12345679, price: 100, amount: -12.35 });
  });

  it("keeps a price only on a security event", () => {
    const r = run([{ date: "2/1/2026", instrument: "ZETA", code: "CDIV", price: "$0.31", amount: "$3.10" }]);
    expect(r.events[0]).toMatchObject({ kind: "dividend", amount: 3.1, price: null });
  });

  it("records only the count an option event states, never one inferred from this file", () => {
    const contract = "ZETA 1/15/2027 Call $150.00";
    const r = run([
      opt("1/5/2026", "BTO", contract, "3", "($900.00)"),
      opt("3/5/2026", "OEXP", contract, "", ""), // the row gives no quantity
    ]);
    // Positions still close all three; the event does not claim "3".
    expect(r.options).toEqual([]);
    expect(r.events[1]).toMatchObject({ kind: "option_expired", quantity: null });
  });

  it("omits, and says so, what a ledger cannot hold: a future date or a size that rounds to nothing", () => {
    const r = run([
      buy("1/5/2026", "ZETA", "10", "1,000.00"),
      buy("1/6/2026", "ZETA", "0.000000001", "0.01"),
      cash("6/2/2026", "CDIV", "$1.00", "ZETA"), // tomorrow relative to TODAY: allowed
      cash("7/1/2026", "CDIV", "$2.00", "ZETA"), // a month ahead
    ]);
    expect(r.events.map((e) => [e.occurred_on, e.kind])).toEqual([
      ["2026-01-05", "buy"],
      ["2026-06-02", "dividend"],
    ]);
    expect(r.summary!.rows_used).toBe(4); // still used for positions and totals
    const w = r.warnings.find((x) => x.code === "history_event_omitted");
    expect(w).toMatchObject({ count: 2, tickers: ["ZETA"] });
  });

  it("does not read an impossible calendar day as a date", () => {
    const r = run([buy("2/31/2026", "ZETA", "10", "1,000.00"), buy("2/28/2026", "ZETA", "1", "100.00")]);
    expect(r.events.map((e) => e.occurred_on)).toEqual(["2026-02-28"]);
    expect(r.warnings.map((x) => x.code)).toContain("row_unparsed");
  });

  it("a holdings snapshot or an unreadable file has no events", () => {
    expect(importBrokerFile("Symbol,Quantity\nZETA,10\n").events).toEqual([]);
    expect(importBrokerFile("hello").events).toEqual([]);
  });
});

/**
 * Cross-layer contract. The golden file is what the importer emits for the
 * synthetic e2e fixture, in wire form (unstated fields dropped). The backend's
 * real-database test loads the SAME file and stores every event, so a change
 * on either side that the other cannot accept fails a test.
 * Regenerate with: UPDATE_LEDGER_GOLDEN=1 npx vitest run src/lib/broker-import/events.test.ts
 */
describe("activity import — golden events for the synthetic fixture", () => {
  it("match the file the database test stores", async () => {
    const { readFileSync, writeFileSync } = await import("node:fs");
    const { join } = await import("node:path");
    const dir = join(process.cwd(), "e2e", "fixtures");
    const csv = readFileSync(join(dir, "broker-activity-synthetic.csv"), "utf8");
    const wire = importBrokerFile(csv, { today: TODAY }).events.map((e) =>
      Object.fromEntries(Object.entries(e).filter(([, v]) => v !== null)),
    );
    const golden = join(dir, "broker-activity-synthetic.events.json");
    if (process.env.UPDATE_LEDGER_GOLDEN) {
      writeFileSync(golden, JSON.stringify(wire, null, 2) + "\n");
    }
    expect(wire).toEqual(JSON.parse(readFileSync(golden, "utf8")));
    expect(wire).toHaveLength(12);
  });
});
