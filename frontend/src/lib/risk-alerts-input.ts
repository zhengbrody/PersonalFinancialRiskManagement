/**
 * Build the "What to watch" request from numbers a page ALREADY fetched. Pure
 * mapping: one builder per source so the Overview and the Drivers report ask
 * the alert engine the same way.
 */

import type { RiskAlertsInput, RiskReport } from "@/lib/queries";
import type { Concentration, ScoreResponse } from "@/lib/schemas";

/** The same block goes to the alerts and to the diagnosis beside them. */
export function concentrationInput(
  c: Concentration | null | undefined,
): RiskAlertsInput["concentration"] {
  return c
    ? {
        top_holding_ticker: c.top_holding_ticker ?? null,
        top_holding_weight: c.top_holding_weight ?? null,
        top5_weight: c.top5_weight ?? null,
        top_sector: c.top_sector ?? null,
        top_sector_weight: c.top_sector_weight ?? null,
      }
    : null;
}

export function alertsInputFromScore(score: ScoreResponse): RiskAlertsInput {
  const m = score.metrics;
  return {
    annual_volatility: m.annual_volatility,
    var_95_daily: m.var_95_daily,
    max_drawdown: m.max_drawdown,
    sharpe_ratio: m.sharpe_ratio,
    beta_to_benchmark: m.beta_to_benchmark,
    leverage: m.leverage,
    margin_cost_annual: m.margin_cost_annual,
    concentration: concentrationInput(score.concentration),
    option_flags: (score.options?.flags ?? []).map((f) => f.code),
  };
}

export function alertsInputFromReport(report: RiskReport): RiskAlertsInput {
  return {
    annual_volatility: report.annual_volatility,
    max_drawdown: report.max_drawdown,
    component_var_pct: report.component_var_pct,
    concentration: concentrationInput(report.concentration),
    stress_loss: report.stress_loss,
    stress_market_shock: report.stress_market_shock,
    stress_asset_losses: report.stress_asset_losses,
  };
}
