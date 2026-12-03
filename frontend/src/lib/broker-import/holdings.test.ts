import { describe, expect, it } from "vitest";

import { importBrokerFile, parseCsv } from "./index";

describe("parseCsv", () => {
  it("keeps newlines, commas and escaped quotes inside quoted fields", () => {
    expect(parseCsv('a,"b\nc","d,e","f ""g"""\r\n1,2,3,4\n')).toEqual([
      ["a", "b\nc", "d,e", 'f "g"'],
      ["1", "2", "3", "4"],
    ]);
  });

  it("does not throw on an unterminated quote", () => {
    expect(parseCsv('a,"b\nc,d')).toEqual([["a", "b\nc,d"]]);
  });
});

describe("holdings snapshot", () => {
  const snapshot = [
    "﻿\"Positions for account Synthetic ...123 as of 09:30 AM ET, 2026/06/01\"",
    "",
    '"Symbol","Description","Quantity","Price","Market Value","Cost Basis"',
    '"ALFA","Alfa Synthetic Inc","10","$12.00","$120.00","$100.00"',
    '"BETA","Beta Synthetic\nClass A","2.5","$40.00","$100.00","$75.00"',
    '"NOCO","No Cost Corp","4","$5.00","$20.00","--"',
    '"Cash & Cash Investments","--","--","--","$1,234.56","--"',
    '"Account Total","--","--","--","$1,474.56","$175.00"',
    "",
    '"Synthetic footer: values are delayed, not advice."',
  ].join("\n");

  it("skips the preamble, totals, cash and footer rows, and strips the BOM", () => {
    const r = importBrokerFile(snapshot);
    expect(r.format).toBe("holdings_snapshot");
    expect(r.summary).toBeNull();
    expect(r.options).toEqual([]);
    expect(r.positions.map((p) => p.ticker)).toEqual(["ALFA", "BETA", "NOCO"]);
    expect(r.positions[0]).toEqual({
      ticker: "ALFA",
      shares: 10,
      avg_cost: 10,
      cost_method: "reported",
      invested: 100,
      first_trade: null,
      last_trade: null,
      trades: 0,
      realized_pnl: null,
    });
    expect(r.positions[1]).toMatchObject({ shares: 2.5, avg_cost: 30 });
    expect(r.warnings.find((w) => w.code === "snapshot_rows_skipped")).toMatchObject({ count: 3 });
  });

  it("leaves a missing cost blank instead of inventing one", () => {
    const r = importBrokerFile(snapshot);
    expect(r.positions[2]).toMatchObject({
      ticker: "NOCO",
      avg_cost: null,
      invested: null,
      cost_method: "unknown",
    });
    expect(r.warnings.find((w) => w.code === "cost_missing")).toMatchObject({ tickers: ["NOCO"] });
  });

  it("reads a Fidelity-style layout, merging accounts and dropping the cash sweep", () => {
    const text = [
      "Account Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value,Cost Basis Total,Average Cost Basis,Type",
      "X0000001,Synthetic A,ALFA,ALFA INC,10,$12.00,$120.00,$100.00,$10.00,Cash",
      "X0000002,Synthetic B,ALFA,ALFA INC,30,$12.00,$360.00,$600.00,$20.00,Cash",
      "X0000001,Synthetic A,SWEEP**,HELD IN MONEY MARKET,,,$50.00,,,Cash",
      "X0000001,Synthetic A,Pending Activity,,,,$5.00,,,",
      "",
      '"Date downloaded 06/01/2026 synthetic"',
    ].join("\n");
    const r = importBrokerFile(text);
    expect(r.broker).toBe("Fidelity");
    // (10 × 10 + 30 × 20) / 40
    expect(r.positions).toHaveLength(1);
    expect(r.positions[0]).toMatchObject({ ticker: "ALFA", shares: 40, avg_cost: 17.5, invested: 700 });
  });

  it("still reads a plain headerless ticker,shares,cost list", () => {
    const r = importBrokerFile("ALFA,10,150\nBETA,5,70");
    expect(r.format).toBe("holdings_snapshot");
    expect(r.positions.map((p) => [p.ticker, p.shares, p.avg_cost])).toEqual([
      ["ALFA", 10, 150],
      ["BETA", 5, 70],
    ]);
  });

  it("does not import short positions", () => {
    const r = importBrokerFile("Symbol,Quantity,Average Cost\nALFA,-5,10\nBETA,5,10");
    expect(r.positions.map((p) => p.ticker)).toEqual(["BETA"]);
    expect(r.warnings.find((w) => w.code === "short_position")).toMatchObject({ tickers: ["ALFA"] });
  });
});

describe("garbage input", () => {
  const inputs: unknown[] = [
    "",
    "   \n\n",
    "hello world\nthis is not a csv",
    '"""""',
    '"unterminated,quote\nstill going',
    ",,,,\n,,,,",
    "\u0000\u0001\u0002��",
    "Symbol,Quantity\n",
    "Activity Date,Trans Code,Amount\nnot-a-date,Buy,($1)",
    "<html><body>Login required</body></html>",
    "{\"json\": true}",
    "x".repeat(50_000),
    null,
    undefined,
    42,
    {},
  ];

  it("never throws and returns a well-formed result", () => {
    for (const input of inputs) {
      const r = importBrokerFile(input as string);
      expect(Array.isArray(r.positions)).toBe(true);
      expect(Array.isArray(r.options)).toBe(true);
      expect(Array.isArray(r.warnings)).toBe(true);
      expect(r.positions).toEqual([]);
    }
  });

  it("reports unreadable text as unknown with a warning", () => {
    const r = importBrokerFile("hello world\nthis is not a csv");
    expect(r).toMatchObject({ format: "unknown", broker: null, summary: null });
    expect(r.warnings).toHaveLength(1);
    expect(r.warnings[0].code).toBe("unrecognized_format");
    expect(importBrokerFile("").warnings[0].code).toBe("empty_file");
  });

  it("ignores an invalid `today`", () => {
    expect(() => importBrokerFile("ALFA,1,1", { today: new Date("nope") })).not.toThrow();
  });
});
