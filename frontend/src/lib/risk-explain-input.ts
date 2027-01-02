/**
 * Build the `RiskExplainInput` from numbers the page already fetched. Pure
 * mapping, no new metrics. Both builders also send the confidence block they
 * were given (price date, coverage, gaps), so the server can say what is
 * missing instead of guessing.
 */

import type { RiskExplainInput } from "@/lib/queries";
import type { RiskReport, LastSnapshot } from "@/lib/queries";
import type { DataConfidence, ScoreResponse } from "@/lib/schemas";
import { portfolioBeta } from "@/lib/portfolio-beta";
import { concentrationInput } from "@/lib/risk-alerts-input";

const _TOP_VAR = 6; // how many VaR contributors to ship
const _ILLIQUID_DAYS = 3; // surface holdings slower than this to exit

/** `fetched_at` changes on every load and says nothing about the numbers. */
function confidenceInput(dc: DataConfidence | null | undefined): DataConfidence | null {
  return dc ? { ...dc, fetched_at: undefined } : null;
}

/** A 1-day loss size from the report as the signed return the server expects
 * from this source. The report also holds 21-day figures: never those. */
function oneDayReturn(
  figure: { pct?: number | null; horizon?: string | null } | null | undefined,
): number | null {
  return figure?.horizon === "1d" && figure.pct != null ? -Math.max(0, figure.pct) : null;
}

/** Health Score page / dashboard → explain input. */
export function explainInputFromScore(
  score: ScoreResponse,
  snapshot?: LastSnapshot["snapshot"] | null,
): RiskExplainInput {
  const m = score.metrics;
  const input: RiskExplainInput = {
    source: "score",
    overall_score: Math.round(score.overall_score),
    dimensions: Object.fromEntries(
      Object.entries(score.dimensions).map(([k, d]) => [
        k,
        { name: d.name, score: d.score, status: d.status },
      ]),
    ),
    metrics: {
      annual_return: m.annual_return,
      annual_volatility: m.annual_volatility,
      sharpe_ratio: m.sharpe_ratio,
      max_drawdown: m.max_drawdown,
      var_95_daily: m.var_95_daily,
      cvar_95_daily: m.cvar_95_daily,
      var_horizon_days: 1,
      beta_to_benchmark: m.beta_to_benchmark,
      total_value: m.total_value,
      cash_weight: m.cash_weight,
      leverage: m.leverage,
    },
    concentration: concentrationInput(score.concentration),
    data_confidence: confidenceInput(score.data_confidence),
  };
  if (snapshot && snapshot.overall_score != null) {
    input.snapshot_delta = {
      as_of: snapshot.as_of ?? null,
      prev_overall_score: Math.round(snapshot.overall_score),
      prev_annual_volatility: snapshot.annual_volatility ?? null,
      prev_sharpe_ratio: snapshot.sharpe_ratio ?? null,
    };
  }
  return input;
}

/** Risk Report page → explain input (folds in the report-only context). The
 *  score, where the page has one, keeps the risk label the same as Overview's. */
export function explainInputFromReport(report: RiskReport, overallScore?: number): RiskExplainInput {
  return {
    source: "risk",
    overall_score: overallScore == null ? undefined : Math.round(overallScore),
    metrics: {
      annual_return: report.annual_return,
      annual_volatility: report.annual_volatility,
      sharpe_ratio: report.sharpe_ratio,
      max_drawdown: report.max_drawdown,
      // report.var_95 / cvar_95 are 21-day figures. Only the 1-day ones in the
      // losses block may fill the daily fields.
      var_95_daily: oneDayReturn(report.losses?.var_1d_95),
      cvar_95_daily: oneDayReturn(report.losses?.cvar_1d_95),
      var_horizon_days: 1,
      // Portfolio beta = the SPY factor-regression row; report.betas is the
      // PER-HOLDING beta map, whose "first entry" is an arbitrary holding.
      beta_to_benchmark: portfolioBeta(report),
    },
    top_component_var: [...report.component_var_pct]
      .sort((a, b) => b.pct - a.pct)
      .slice(0, _TOP_VAR)
      .map((c) => ({ ticker: c.ticker, pct: c.pct })),
    factor_betas: Object.fromEntries(
      report.factor_betas
        .filter((f) => f.beta != null)
        .map((f) => [f.factor, f.beta as number]),
    ),
    concentration: concentrationInput(report.concentration),
    stress_loss: report.stress_loss,
    stress_market_shock: report.stress_market_shock,
    liquidity_outliers: report.liquidity
      .filter((l) => l.days_to_liquidate != null && l.days_to_liquidate >= _ILLIQUID_DAYS)
      .map((l) => ({ ticker: l.ticker, days_to_liquidate: l.days_to_liquidate })),
    data_confidence: confidenceInput(report.data_confidence),
    low_readings_withheld: report.approximations?.low_readings_withheld ?? false,
  };
}
