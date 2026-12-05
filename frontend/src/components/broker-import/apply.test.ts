import { describe, expect, it } from "vitest";
import type { ImportedOption, ImportedPosition, ImportResult } from "@/lib/broker-import";
import {
  costText,
  importToRows,
  mergeRows,
  optionKey,
  optionToRow,
  positionKey,
  positionToRow,
  type ImportRow,
} from "./apply";

const pos = (over: Partial<ImportedPosition> = {}): ImportedPosition => ({
  ticker: "ZZTA",
  shares: 12.5,
  avg_cost: 41.2,
  cost_method: "diluted",
  invested: 515,
  first_trade: "2025-01-02",
  last_trade: "2025-06-03",
  trades: 4,
  realized_pnl: null,
  ...over,
});
const opt = (over: Partial<ImportedOption> = {}): ImportedOption => ({
  underlying: "ZZTA",
  option_type: "call",
  strike: 50,
  expiry: "2027-01-15",
  side: "long",
  contracts: 2,
  avg_premium: 3.15,
  opened: "2025-05-01",
  ...over,
});

describe("costText", () => {
  it("leaves an unknown cost blank — never 0", () => {
    expect(costText(null)).toBe("");
    expect(costText(undefined)).toBe("");
    expect(costText(NaN)).toBe("");
  });
  it("leaves a zero or negative diluted cost blank", () => {
    expect(costText(0)).toBe("");
    expect(costText(-3.2)).toBe("");
  });
  it("keeps a real cost without float noise", () => {
    expect(costText(41.2)).toBe("41.2");
    expect(costText(0.1 + 0.2)).toBe("0.3");
  });
});

describe("row mapping", () => {
  it("maps a position; null cost stays blank", () => {
    expect(positionToRow(pos())).toEqual({ kind: "equity", ticker: "ZZTA", shares: "12.5", avg_cost: "41.2" });
    expect(positionToRow(pos({ avg_cost: null })).avg_cost).toBe("");
  });

  it("maps an option leg with its side, positive contracts and premium", () => {
    expect(optionToRow(opt({ side: "short", contracts: 3, option_type: "put", avg_premium: 1.05 }))).toEqual({
      kind: "option",
      ticker: "ZZTA",
      shares: "3",
      avg_cost: "1.05",
      option_type: "put",
      option_side: "short",
      strike: "50",
      expiry: "2027-01-15",
    });
    expect(optionToRow(opt()).option_side).toBe("long");
    expect(optionToRow(opt({ avg_premium: null })).avg_cost).toBe("");
  });

  it("importToRows honours exclusions", () => {
    const result: ImportResult = {
      format: "robinhood_activity",
      broker: "Robinhood",
      positions: [pos(), pos({ ticker: "QQXB" })],
      options: [opt()],
      summary: null,
      events: [],
      warnings: [],
    };
    const rows = importToRows(result, new Set([positionKey(result.positions[1]), optionKey(result.options[0])]));
    expect(rows.map((r) => r.ticker)).toEqual(["ZZTA"]);
    expect(importToRows(result, new Set())).toHaveLength(3);
  });
});

describe("mergeRows", () => {
  const existing: ImportRow[] = [
    { ticker: "ZZTA", shares: "1", avg_cost: "10", kind: "equity", liquidity_class: "cash_equivalent" },
    { ticker: "KEEP", shares: "5", avg_cost: "", kind: "equity" },
    { ticker: "", shares: "", avg_cost: "", kind: "equity" },
  ];
  const incoming: ImportRow[] = [positionToRow(pos()), positionToRow(pos({ ticker: "NEWW" }))];

  it("replace uses only the import", () => {
    expect(mergeRows(existing, incoming, "replace").map((r) => r.ticker)).toEqual(["ZZTA", "NEWW"]);
  });

  it("merge updates the matching ticker in place, keeps the rest, appends new", () => {
    const out = mergeRows(existing, incoming, "merge");
    expect(out.map((r) => r.ticker)).toEqual(["ZZTA", "KEEP", "NEWW"]);
    expect(out[0].shares).toBe("12.5");
    expect(out[0].liquidity_class).toBe("cash_equivalent"); // user's choice survives
    expect(out[1].shares).toBe("5");
  });

  it("merge treats a stock and an option on the same underlying as different rows", () => {
    const out = mergeRows(existing, [optionToRow(opt())], "merge");
    expect(out.map((r) => r.kind)).toEqual(["equity", "equity", "option"]);
  });

  it("merge replaces the same option contract, not a different strike", () => {
    const have = [optionToRow(opt({ contracts: 1 })), optionToRow(opt({ strike: 60 }))];
    const out = mergeRows(have, [optionToRow(opt({ contracts: 4 }))], "merge");
    expect(out).toHaveLength(2);
    expect(out[0].shares).toBe("4");
    expect(out[1].strike).toBe("60");
  });
});
