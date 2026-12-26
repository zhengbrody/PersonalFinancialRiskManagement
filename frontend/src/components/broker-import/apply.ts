/**
 * Pure mapping from a parsed broker file to PortfolioForm rows.
 *
 * Kept free of React so the rules that matter are unit-testable on their own:
 *   • an unknown cost stays BLANK — the product reads blank as "unknown,
 *     excluded from P&L"; a written 0 would book the whole position as profit;
 *   • an option leg keeps its side (bought vs sold) and positive contract count;
 *   • nothing here ever produces a cash balance or a margin loan — an activity
 *     file cannot know either.
 */

import type { ImportedOption, ImportedPosition, ImportResult } from "@/lib/broker-import";
import { isCryptoPair } from "@/lib/crypto-assets";

/** Structurally the same as PortfolioForm's row (declared here to avoid a cycle). */
export type ImportRow = {
  ticker: string;
  shares: string;
  avg_cost: string;
  kind?: "equity" | "option" | "crypto";
  option_type?: "call" | "put";
  option_side?: "long" | "short";
  strike?: string;
  expiry?: string;
  liquidity_class?: "auto" | "risk_asset" | "cash_equivalent";
};

export type MergeMode = "replace" | "merge";

/** Trim float noise without inventing precision (max 6 decimals). */
function numText(n: number): string {
  return String(Number(n.toFixed(6)));
}

/** A coin count keeps up to 8 decimals, written out in full (never "1.2e-7"). */
function coinText(n: number): string {
  return n.toLocaleString("en-US", { useGrouping: false, maximumFractionDigits: 8 });
}

/**
 * A per-share cost the form can hold. Null, non-finite and non-positive values
 * all become blank: a diluted cost can go to zero or below once realized gains
 * exceed what was paid, and that is not a usable per-share basis.
 */
export function costText(cost: number | null | undefined, opts: { coin?: boolean } = {}): string {
  if (cost == null || !Number.isFinite(cost) || cost <= 0) return "";
  // A coin can cost a fraction of a cent (SHIB is about $0.00001).
  const text = opts.coin
    ? cost.toLocaleString("en-US", { useGrouping: false, maximumFractionDigits: 12 })
    : numText(cost);
  // A cost that rounds to zero is not a cost the form can hold either.
  return Number(text) > 0 ? text : "";
}

export function positionToRow(p: ImportedPosition): ImportRow {
  const ticker = p.ticker.trim().toUpperCase();
  // A file that names a coin by its pair ("BTC-USD") means the coin; a bare
  // "BTC" stays the fund. Coins keep up to 8 decimals (0.00012345 BTC).
  const coin = isCryptoPair(ticker);
  return {
    kind: coin ? "crypto" : "equity",
    ticker,
    shares: coin ? coinText(p.shares) : numText(p.shares),
    avg_cost: costText(p.avg_cost, { coin }),
  };
}

export function optionToRow(o: ImportedOption): ImportRow {
  return {
    kind: "option",
    ticker: o.underlying.trim().toUpperCase(),
    shares: numText(Math.abs(o.contracts)),
    avg_cost: costText(o.avg_premium),
    option_type: o.option_type,
    option_side: o.side,
    strike: numText(o.strike),
    expiry: o.expiry,
  };
}

export const positionKey = (p: ImportedPosition): string => `eq:${p.ticker.trim().toUpperCase()}`;
export const optionKey = (o: ImportedOption): string =>
  `opt:${o.underlying.trim().toUpperCase()}:${o.expiry}:${o.option_type}:${o.strike}:${o.side}`;

/** Rows for every position / option leg whose key is not in `excluded`. */
export function importToRows(result: ImportResult, excluded: ReadonlySet<string>): ImportRow[] {
  return [
    ...result.positions.filter((p) => !excluded.has(positionKey(p))).map(positionToRow),
    ...result.options.filter((o) => !excluded.has(optionKey(o))).map(optionToRow),
  ];
}

function rowIdentity(r: ImportRow): string {
  const tk = r.ticker.trim().toUpperCase();
  if ((r.kind ?? "equity") === "option") {
    return `opt:${tk}:${r.expiry ?? ""}:${r.option_type ?? "call"}:${Number(r.strike)}:${r.option_side ?? "long"}`;
  }
  return `eq:${tk}`;
}

/**
 * A form row that would survive Save: a ticker AND a positive quantity. The
 * blank starter row — and the new-portfolio page's placeholder tickers with no
 * shares — are not holdings, so they neither trigger the merge question nor
 * survive a merge.
 */
export function isFilledRow(r: ImportRow): boolean {
  return r.ticker.trim() !== "" && Number(r.shares) > 0;
}

/**
 * Rows a merge keeps although the file does not show them as open: sold or
 * expired since, or held somewhere else. The file cannot tell which. Coins are
 * left out, because an activity file never shows them.
 */
export function rowsNotInFile(existing: ImportRow[], result: ImportResult): string[] {
  const inFile = new Set(importToRows(result, new Set()).map(rowIdentity));
  return existing
    .filter((r) => isFilledRow(r) && r.kind !== "crypto" && !inFile.has(rowIdentity(r)))
    .map((r) => {
      const ticker = r.ticker.trim().toUpperCase();
      return r.kind === "option" ? `${ticker} ${r.strike} ${r.option_type ?? "call"} ${r.expiry}` : ticker;
    });
}

/**
 * replace → the imported rows become the holdings.
 * merge   → an imported row overwrites the existing row for the same ticker /
 *           same option contract (keeping that row's place and its financing
 *           role); everything else already in the form is kept; new ones append.
 */
export function mergeRows(existing: ImportRow[], incoming: ImportRow[], mode: MergeMode): ImportRow[] {
  if (mode === "replace") return incoming;
  const byId = new Map(incoming.map((r) => [rowIdentity(r), r]));
  const used = new Set<string>();
  const out: ImportRow[] = [];
  for (const row of existing) {
    if (!isFilledRow(row)) continue;
    const id = rowIdentity(row);
    const replacement = byId.get(id);
    if (replacement && !used.has(id)) {
      used.add(id);
      // The file not knowing a cost is no reason to erase one the user typed.
      const kept =
        replacement.avg_cost === "" && row.avg_cost.trim() !== ""
          ? { ...replacement, avg_cost: row.avg_cost }
          : replacement;
      out.push(
        row.liquidity_class && (replacement.kind ?? "equity") === "equity"
          ? { ...kept, liquidity_class: row.liquidity_class }
          : kept,
      );
    } else if (!replacement) {
      out.push(row);
    }
  }
  for (const r of incoming) if (!used.has(rowIdentity(r))) out.push(r);
  return out;
}
