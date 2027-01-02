import type { ParallelShock } from "@/lib/account-schemas";
import { holdingName } from "./names";

/** Why the result does not stand for the whole account, or null when it does. */
export function shortfall(scenario: ParallelShock): string | null {
  const coverage = scenario.coverage ?? (scenario.covers_whole_account ? "whole" : "partial");
  return {
    whole: null,
    partial: `Leaves out ${scenario.excluded.map(holdingName).join(", ") || "holdings without a price"}, so the full result is not known.`,
    mixed_prices: "An estimate, because prices are from different days.",
    stale_prices: "An estimate, because the prices are old.",
  }[coverage];
}

export type SplitRow = { label: string; usd: number };

/**
 * The scenario result as rows that add up to its total in whole dollars: the
 * two largest parts, everything else, then cash and loan. Null when the parts
 * the server sent do not add up, because then they explain nothing.
 */
export function splitScenario(s: ParallelShock): { rows: SplitRow[]; total: number } | null {
  const sum = (xs: { pnl_usd: number }[]) => xs.reduce((a, c) => a + c.pnl_usd, 0);
  const fixed = s.cash_usd + s.debt_usd;
  if (Math.abs(sum(s.contributions) + s.other_usd + fixed - s.pnl_usd) > 1) return null;

  const total = Math.round(s.pnl_usd);
  const top = s.contributions
    .slice(0, 2)
    .map((c) => ({ label: holdingName(c.ticker), usd: Math.round(c.pnl_usd) }));
  const rest = s.contributions.slice(2);
  const cashAndLoan = { label: "Cash and loan", usd: Math.round(fixed) };
  // Rounding differences land here, so the column always adds up.
  const other = total - cashAndLoan.usd - top.reduce((a, r) => a + r.usd, 0);
  const rows = [...top];
  if (rest.length > 0 || s.other_usd !== 0 || other !== 0) {
    const single = rest.length === 1 && s.other_usd === 0;
    rows.push({ label: single ? holdingName(rest[0].ticker) : "All other holdings", usd: other });
  }
  return { rows: [...rows, cashAndLoan], total };
}
