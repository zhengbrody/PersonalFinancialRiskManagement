/**
 * Holdings-snapshot CSV (Fidelity / Schwab / IBKR / generic positions export).
 *
 * Wraps the existing `parseHoldingsCsv` column detection and adds what real
 * broker files need before it can work: skip the account-title preamble above
 * the header, drop totals / cash / footer rows, strip a BOM, and survive
 * newlines inside quoted cells.
 */

import { parseHoldingsCsv } from "../parse-holdings-csv";
import { isBlankRow, toCsvLine } from "./csv";
import { Warnings, parseQuantity, parseTicker, tidy } from "./parse";
import type { ImportedPosition, ImportResult } from "./types";

const TICKER_HEADERS = ["ticker", "symbol"];
const SHARES_HEADERS = ["shares", "quantity", "qty", "units"];
/** Ticker-shaped words that are really cash or summary lines. */
const NOT_A_HOLDING = new Set(["CASH", "TOTAL", "TOTALS", "USD", "PENDING", "SUBTOTAL"]);

/**
 * Columns that only a TRANSACTION history has. Such a file also carries
 * Symbol + Quantity, but summing its rows as if they were positions gives a
 * wrong share count, so it must be refused rather than read as a snapshot.
 */
const HISTORY_HEADERS = [
  "action",
  "trans code",
  "transaction type",
  "activity type",
  "activity date",
  "run date",
  "trade date",
  "settlement date",
  "settle date",
  "buy/sell",
];

export function looksLikeTransactionHistory(rows: string[][]): boolean {
  const idx = findHeader(rows);
  if (idx < 0) return false;
  const h = rows[idx].map((c) => c.trim().toLowerCase());
  return h.some((c) => HISTORY_HEADERS.includes(c) || c === "date");
}

function findHeader(rows: string[][]): number {
  const limit = Math.min(rows.length, 40);
  for (let i = 0; i < limit; i++) {
    const h = rows[i].map((c) => c.trim().toLowerCase());
    const hasTicker = h.some((c) => TICKER_HEADERS.includes(c));
    const hasShares = h.some((c) => SHARES_HEADERS.some((s) => c === s || c.startsWith(`${s} `)));
    if (hasTicker && hasShares) return i;
  }
  return -1;
}

function detectBroker(preamble: string[][], header: string[]): string | null {
  const h = header.map((c) => c.trim().toLowerCase());
  const pre = preamble.map((r) => r.join(" ")).join(" ").toLowerCase();
  if (pre.includes("schwab")) return "Schwab";
  if (pre.includes("fidelity")) return "Fidelity";
  if (pre.includes("interactive brokers")) return "Interactive Brokers";
  if (h.includes("average cost basis") && h.includes("account number")) return "Fidelity";
  if (h.includes("price paid") || /^positions for /.test(pre.trim())) return "Schwab";
  return null;
}

export function importHoldingsSnapshot(table: string[][]): ImportResult | null {
  const warn = new Warnings();
  const headerIdx = findHeader(table);

  let lines: string[];
  let broker: string | null = null;
  if (headerIdx >= 0) {
    const header = table[headerIdx];
    const h = header.map((c) => c.trim().toLowerCase());
    const tickerCol = h.findIndex((c) => TICKER_HEADERS.includes(c));
    const sharesCol = h.findIndex((c) =>
      SHARES_HEADERS.some((s) => c === s || c.startsWith(`${s} `)),
    );
    broker = detectBroker(table.slice(0, headerIdx), header);
    lines = [toCsvLine(header)];
    for (let i = headerIdx + 1; i < table.length; i++) {
      const row = table[i];
      if (isBlankRow(row)) continue;
      const rawTicker = (row[tickerCol] ?? "").trim();
      const ticker = parseTicker(rawTicker);
      if (!ticker || NOT_A_HOLDING.has(ticker)) {
        // Totals, cash sweeps (e.g. "SPAXX**"), option symbols, footers.
        if (rawTicker || row.length > 1) {
          warn.add(
            "snapshot_rows_skipped",
            "Rows that are not a stock or ETF position (totals, cash, options, footers) were skipped.",
          );
        }
        continue;
      }
      const qty = parseQuantity(row[sharesCol]);
      if (qty && qty.value > 0 && qty.negative) {
        warn.add("short_position", "Short positions were not imported.", ticker);
        continue;
      }
      lines.push(toCsvLine(row));
    }
  } else {
    // No recognisable header: let the existing parser try its positional
    // (ticker, shares, cost) reading on the flattened rows.
    // Only when EVERY row reads as (ticker, positive number): otherwise an
    // arbitrary two-column CSV would be imported as holdings.
    const body = table.filter((r) => !isBlankRow(r));
    const allHoldings = body.every((r) => {
      const q = parseQuantity(r[1]);
      return parseTicker(r[0]) !== null && q !== null && q.value > 0 && !q.negative;
    });
    if (!allHoldings) return null;
    lines = body.map(toCsvLine);
  }

  const parsed = parseHoldingsCsv(lines.join("\n"));
  if (parsed.rows.length === 0) return headerIdx >= 0 ? emptySnapshot(broker, warn) : null;

  // The same ticker can appear once per account: merge share-weighted.
  const merged = new Map<string, { shares: number; cost: number; costKnown: boolean }>();
  for (const r of parsed.rows) {
    const ticker = parseTicker(r.ticker);
    const shares = Number(r.shares);
    if (!ticker || !Number.isFinite(shares) || shares <= 0) continue;
    const avg = r.avg_cost === "" ? NaN : Number(r.avg_cost);
    const known = Number.isFinite(avg) && avg > 0;
    const m = merged.get(ticker) ?? { shares: 0, cost: 0, costKnown: true };
    m.shares = tidy(m.shares + shares);
    m.cost = tidy(m.cost + (known ? avg * shares : 0));
    m.costKnown = m.costKnown && known;
    merged.set(ticker, m);
  }
  if (merged.size === 0) return headerIdx >= 0 ? emptySnapshot(broker, warn) : null;

  const positions: ImportedPosition[] = [...merged.keys()].sort().map((ticker) => {
    const m = merged.get(ticker)!;
    if (!m.costKnown) {
      warn.add(
        "cost_missing",
        "No per-share cost could be read for some holdings; their average cost is left blank.",
        ticker,
      );
    }
    return {
      ticker,
      shares: m.shares,
      avg_cost: m.costKnown ? tidy(m.cost / m.shares) : null,
      cost_method: m.costKnown ? "reported" : "unknown",
      invested: m.costKnown ? m.cost : null,
      first_trade: null,
      last_trade: null,
      trades: 0,
      realized_pnl: null,
    };
  });

  return {
    format: "holdings_snapshot",
    broker,
    positions,
    options: [],
    summary: null,
    events: [],
    warnings: warn.list(),
  };
}

function emptySnapshot(broker: string | null, warn: Warnings): ImportResult {
  warn.add("no_positions", "A holdings header was found but no positions could be read under it.");
  return {
    format: "holdings_snapshot",
    broker,
    positions: [],
    options: [],
    summary: null,
    events: [],
    warnings: warn.list(),
  };
}
