import { describe, expect, it } from "vitest";
import { importBrokerFile } from "./index";
import { mergeRows, costText } from "@/components/broker-import/apply";

const HEAD =
  '"Activity Date","Process Date","Settle Date","Instrument","Description","Trans Code","Quantity","Price","Amount"';
const row = (d: string, t: string, code: string, q: string, p: string, a: string, desc = "x") =>
  `"${d}","${d}","${d}","${t}","${desc}","${code}","${q}","${p}","${a}"`;
const file = (...rows: string[]) => [HEAD, ...rows].join("\n");
const TODAY = { today: new Date("2026-01-01T12:00:00") };

describe("findings from the independent review", () => {
  it("refuses another broker's transaction history instead of summing it as holdings", () => {
    const schwab = [
      "Date,Action,Symbol,Description,Quantity,Price,Fees & Comm,Amount",
      "01/02/2025,Buy,ZZTA,Zeta,100,10,0,-1000",
      "01/05/2025,Sell,ZZTA,Zeta,50,12,0,600",
    ].join("\n");
    const r = importBrokerFile(schwab);
    expect(r.format).toBe("unknown");
    expect(r.positions).toEqual([]);
    expect(r.warnings[0].code).toBe("transaction_history_unsupported");

    const fidelity = [
      "Run Date,Action,Symbol,Description,Type,Quantity,Price ($),Amount ($)",
      "01/02/2025,YOU BOUGHT,ZZTA,Zeta,Cash,100,10,-1000",
      "01/05/2025,YOU SOLD,ZZTA,Zeta,Cash,-50,12,600",
    ].join("\n");
    expect(importBrokerFile(fidelity).positions).toEqual([]);
  });

  it("closes a position left with a millionth-of-a-share residue instead of pricing the dust", () => {
    const r = importBrokerFile(
      file(
        row("1/5/2025", "ZZTA", "Sell", "9.999998", "$90.00", "$900.00"),
        row("1/2/2025", "ZZTA", "Buy", "10", "$100.00", "($1,000.00)"),
      ),
      TODAY,
    );
    expect(r.positions).toEqual([]);
    expect(r.summary?.closed_tickers).toEqual(["ZZTA"]);
    expect(r.summary?.realized_pnl_stocks).toBeCloseTo(-100, 9);
  });

  it("warns and counts rows whose date cannot be read", () => {
    const r = importBrokerFile(
      file(
        row("1/4/2025", "ZZTA", "Buy", "10", "$10.00", "($100.00)"),
        row("Jan 3, 2025", "ZZTA", "Buy", "10", "$10.00", "($100.00)"),
      ),
      TODAY,
    );
    const w = r.warnings.find((x) => x.code === "row_unparsed");
    expect(w?.count).toBe(1);
    expect(w?.tickers).toEqual(["ZZTA"]);
    expect(r.summary?.rows_total).toBe(2);
    expect(r.summary?.rows_skipped).toBe(1);
  });

  it("withholds the premium when one trade flips an option from bought to sold", () => {
    const d = "ZZTA 1/21/2028 Call $50.00";
    const r = importBrokerFile(
      file(
        row("1/3/2025", "ZZTA", "STO", "2", "$2.00", "$400.00", d),
        row("1/2/2025", "ZZTA", "BTO", "1", "$1.00", "($100.00)", d),
      ),
      TODAY,
    );
    expect(r.options).toHaveLength(1);
    expect(r.options[0]).toMatchObject({ side: "short", contracts: 1, avg_premium: null, opened: "2025-01-03" });
    expect(r.warnings.some((w) => w.code === "option_flip_review")).toBe(true);
  });

  it("reads 'Cost Basis Per Share' as per-share, not as a total", () => {
    const r = importBrokerFile("Symbol,Quantity,Cost Basis Per Share\nZZTA,10,40\n");
    expect(r.positions[0].avg_cost).toBe(40);
  });

  it("does not import an arbitrary two-column CSV as holdings", () => {
    expect(importBrokerFile("name,age\nBOB,42\nALICE,30\n").positions).toEqual([]);
    expect(importBrokerFile("ZZTA,10,40\nQQXB,5,20\n").positions).toHaveLength(2);
  });

  it("keeps a typed cost when the file does not know one, and never writes a cost that rounds to zero", () => {
    const out = mergeRows(
      [{ ticker: "ZZTA", shares: "10", avg_cost: "150" }],
      [{ ticker: "ZZTA", shares: "15", avg_cost: "", kind: "equity" }],
      "merge",
    );
    expect(out).toEqual([{ ticker: "ZZTA", shares: "15", avg_cost: "150", kind: "equity" }]);
    expect(costText(2e-7)).toBe("");
    expect(costText(0.01)).toBe("0.01");
  });
});
